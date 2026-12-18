#!/usr/bin/env python3
"""Check an OpenMRS distribution's dependencies against their releases and snapshots, and recommend
what to upgrade, release, or wait on.

What the distribution contains comes from its openmrs-distro.properties: war.openmrs, omod.* and owa.*.
Their ${properties} are resolved through the distribution's pom and its parents, locally or from Maven
(pihemr's come from pihcore), and the report says which pom sets each version: that is where to change it.
For every entry, core included, it looks at:

  - the newest release (for a module: that runs on the core recommended for the distribution; both
    the pom's core and config.xml's <require_version> must allow it)
  - the newest SNAPSHOT (for a module: on master/main or an N.x branch, running on that core; for
    core: on the maintenance branch, e.g. 2.8.x): the commits
    on it since the previous release (release, CI and bot commits left out), when it last changed,
    and whether its build passes (advisory OWASP/Dependabot/Sonar checks are listed separately)
  - how long the distribution has pinned that SNAPSHOT, from the history of the pom that sets it
  - which other published distributions (--compare-with) contain that SNAPSHOT, and whether their
    default branch is green

and recommends one of: UP TO DATE, UPGRADE to a release, PIN the release a snapshot equals,
RELEASE the snapshot we run then pin it, RELEASE a snapshot others run then move to it,
REVIEW a settled snapshot no distribution of ours runs, or WAIT on a snapshot that is still changing.
It then checks each omod's config.xml (require_version, require_modules) against the current and the
recommended versions, and lists entries no pom declares as a dependency (so Maven vulnerability checks
and the versions plugin miss them).

Core is evaluated like any other entry, within its current maintenance line (releases and the SNAPSHOT
of e.g. 2.8.x). Its recommended version is the core the modules are checked against.

--want ID=VERSION (repeatable) takes a version the user needs, for core (openmrs-core) or any entry: it
replaces that entry's recommendation, the row keeps what would have been recommended without it, and
the rest is fitted around it (modules are checked against a wanted core; a wanted core on another line
moves core to that line, which is never done otherwise).

Read-only: Maven metadata, poms and jars over HTTPS, GitHub through the gh CLI, local git history.

Usage: python3 -I dependency_check.py <distro-repo> [--compare-with G:A[:V][,G:A...]] [--want ID=VERSION ...]
           [--settle-days 14] [--json] [--maven-repo URL] [--github-orgs openmrs,PIH,Bahmni]
"""
import argparse
import base64
import datetime
import io
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor

MAVEN_REPO = "https://openmrs.jfrog.io/artifactory/public"
GITHUB_ORGS = ["openmrs", "PIH", "Bahmni"]
CORE = ("org.openmrs.api", "openmrs-api")
CORE_REPO = "openmrs/openmrs-core"
MODULE_ARTIFACT = re.compile(r"-(api|omod|omod-common)$")
CORE_PACKAGE = "openmrs-core"

# First lines of commits that are release, CI or automated maintenance, not unreleased work.
NOISE = re.compile(
    r"maven-release-plugin|\[maven-release|Setting new SNAPSHOT|^\[skip-ci\]|^Releasing|^Release \d|"
    r"Next development|SECURITY\.md|Bamboo|dependabot|^Bump |GitHub Actions?\b|reusable workflow|"
    r"release version inputs|README.*badge|badge.*README|update of mvn version|update modules versions|"
    r"bot.gh.token|run_owasp_check|OWASP dependency check into its own job|\.travis\.yml|codeql\.yml|"
    r"Update build\.yml|Change default branch",
    re.I)
ADVISORY_CHECK = re.compile(r"owasp|dependency.?check|dependabot|sonar|codeql|vulnerab|dashboard|codecov|coverage", re.I)
FAILED = ("failure", "error", "timed_out", "cancelled", "action_required", "startup_failure")

CORE_PROPS = ("openmrsPlatformVersion", "openMRSVersion", "openmrsVersion", "openmrs.version",
              "openmrsCoreVersion")
JAVA_PROPS = ("maven.compiler.release", "maven.compiler.target", "javaCompilerVersion", "java.version")
SKIP_DIRS = ("/target", "/node_modules", "/.git")


# ---------- versions ----------

def vkey(v):
    """Sort key for Maven versions. Number segments compare numerically; qualifiers sort after numbers."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"[.\-]", v)]


def base_version(v):
    """2.8.11-SNAPSHOT -> [2, 8, 11]; None if v doesn't start with a number."""
    m = re.match(r"(\d+(?:\.\d+)*)", v or "")
    return [int(x) for x in m.group(1).split(".")] if m else None


def line_of(v):
    """Maintenance line: 2.8.11-SNAPSHOT -> '2.8'."""
    b = base_version(v) or []
    return ".".join(str(x) for x in b[:2])


def split_versions(versions):
    """(releases, snapshots), each sorted oldest to newest. Alphas, betas, RCs and milestones are dropped."""
    rel = sorted((v for v in versions if not re.search(r"SNAPSHOT|alpha|beta|RC|-M\d", v, re.I)), key=vkey)
    snap = sorted((v for v in versions if v.endswith("SNAPSHOT")), key=vkey)
    return rel, snap


def core_ok(required, target):
    """True if a module that needs `required` core runs on `target` core; None if unknown."""
    req, tgt = base_version(required), base_version(target)
    if req is None or tgt is None:
        return None
    return req <= tgt


def previous_release(releases, snapshot):
    """The newest release older than a SNAPSHOT: the release its unreleased commits are counted from."""
    b = base_version(snapshot)
    older = [r for r in releases if base_version(r) is not None and base_version(r) < b]
    return older[-1] if older else None


def on_line(versions, line):
    return [v for v in versions if line_of(v) == line]


def _range_key(v):
    b = base_version(v) or [0]
    return (b + [0] * (4 - len(b)))[:max(4, len(b))], 0 if "SNAPSHOT" in v else 1


def in_range(version, spec):
    """True if version is within a Maven version range: [a,b), (a,b], [a,), (,b], [a], or several,
    comma-joined. A bare version is a preference, not a restriction."""
    sets = re.findall(r"([\[(])([^\])]*)([\])])", spec or "")
    if not sets:
        return True
    k = _range_key(version)
    for lo_b, body, hi_b in sets:
        if "," not in body:
            if k[0] == _range_key(body.strip())[0]:
                return True
            continue
        lo, hi = (x.strip() for x in body.split(",", 1))
        lo_ok = not lo or (k >= _range_key(lo) if lo_b == "[" else k > _range_key(lo))
        hi_ok = not hi or (k <= _range_key(hi) if hi_b == "]" else k < _range_key(hi))
        if lo_ok and hi_ok:
            return True
    return False


def versions_plugin_rules(text):
    """(ranges {property: spec}, excluded properties) from a pom's versions-maven-plugin configuration."""
    ranges, excluded = {}, set()
    for block in re.findall(r"<artifactId>\s*versions-maven-plugin\s*</artifactId>(.*?)</plugin>", text or "", re.S):
        for name, spec in re.findall(r"<property>\s*<name>\s*([^<]+?)\s*</name>.*?<version>\s*([^<]+?)\s*</version>",
                                     block, re.S):
            ranges.setdefault(name, spec)
        for m in re.findall(r"<excludeProperties>([^<]*)</excludeProperties>", block):
            excluded |= {p.strip() for p in m.split(",") if p.strip()}
    return ranges, excluded


def newer_core_lines(releases, current):
    """{line: newest release} for core lines newer than `current`'s (a version or a line)."""
    cur = base_version(current)[:2]
    out = {}
    for r in releases:
        b = base_version(r)
        if b and b[:2] > cur:
            out[line_of(r)] = r
    return dict(sorted(out.items(), key=lambda kv: vkey(kv[0])))


def days_between(earlier, today):
    return (today - datetime.date.fromisoformat(earlier)).days if earlier else None


# ---------- poms and repos ----------

def pom_props(text):
    out = {}
    for m in re.finditer(r"<([A-Za-z0-9_.\-]+)>([^<]*)</\1>", text):
        out.setdefault(m.group(1), m.group(2).strip())
    return out


def pom_version(text):
    """A pom's own <version>, not its parent's."""
    own = re.sub(r"<parent>.*?</parent>", "", text or "", flags=re.S)
    own = re.sub(r"<(dependencies|dependencyManagement|build|profiles|properties)>.*?</\1>", "", own, flags=re.S)
    m = re.search(r"<version>([^<]+)</version>", own)
    return m.group(1).strip() if m else None


def pom_requirements(text):
    """(core, java, github repo, scm tag) declared in a pom's text (module pom plus parent pom)."""
    props = pom_props(text)
    core = next((props[k] for k in CORE_PROPS if k in props), "?")
    if "${" in core:
        core = "?"
    java = next((props[k] for k in JAVA_PROPS if k in props and "${" not in props[k]), None)
    if not java:
        m = re.search(r"<target>([^<$]+)</target>", text)
        java = m.group(1) if m else "?"
    scm = re.search(r"<scm>(.*?)</scm>", text, re.S)
    gh = tag = None
    if scm:
        u = re.search(r"github\.com[/:]([^/<\s]+)/([^/<\s]+?)(?:\.git)?/?\s*<", scm.group(1))
        if u:
            gh = f"{u.group(1)}/{u.group(2)}"
        t = re.search(r"<tag>([^<]+)</tag>", scm.group(1))
        tag = t.group(1) if t and t.group(1) != "HEAD" else None
    return core, java, gh, tag


DISTRO_FILE = "openmrs-distro.properties"
ENTRY_SUFFIXES = (".groupId", ".type", ".namespace")


def parse_properties_file(text):
    out = {}
    for line in (text or "").splitlines():
        if "=" in line and not line.lstrip().startswith(("#", "!")):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def distro_entries(lines):
    """The war, omods and OWAs an openmrs-distro.properties lists: [dict(key, id, kind, g, a, value)]."""
    out = []
    for k, v in lines.items():
        if k == "war.openmrs":
            out.append(dict(key=k, id="openmrs-core", kind="war", g=CORE[0], a=CORE[1], value=v))
            continue
        m = re.fullmatch(r"(omod|owa)\.(.+)", k)
        if not m or k.endswith(ENTRY_SUFFIXES):
            continue
        kind, mid = m.groups()
        g = lines.get(f"{k}.groupId", "org.openmrs.module" if kind == "omod" else "org.openmrs.owa")
        out.append(dict(key=k, id=mid, kind=kind, g=g, a=f"{mid}-omod" if kind == "omod" else mid, value=v))
    return out


def find_distro_file(repo):
    """The repo's openmrs-distro.properties (the shallowest, outside build output), or None."""
    hits = []
    for root, _, files in os.walk(os.path.abspath(repo)):
        if DISTRO_FILE in files and not any(s in root for s in SKIP_DIRS):
            hits.append(os.path.join(root, DISTRO_FILE))
    return min(hits, key=lambda h: h.count(os.sep)) if hits else None


def pom_parent(text):
    """(groupId, artifactId, version, relativePath or None if not given) of a pom's <parent>, or None."""
    m = re.search(r"<parent>(.*?)</parent>", text or "", re.S)
    if not m:
        return None
    def tag(name):
        t = re.search(rf"<{name}>\s*([^<]*?)\s*</{name}>", m.group(1))
        return t.group(1) if t else None
    rel = re.search(r"<relativePath\s*/>|<relativePath>\s*([^<]*?)\s*</relativePath>", m.group(1))
    return tag("groupId"), tag("artifactId"), tag("version"), (rel.group(1) or "") if rel else None


def properties_block(text):
    m = re.search(r"<properties>(.*?)</properties>", text or "", re.S)
    return pom_props(m.group(1)) if m else {}


def dependency_props(text):
    """Properties used as <version>${x}</version> by the pom's dependencies (managed ones included)."""
    return {v for d in re.findall(r"<dependency>(.*?)</dependency>", text or "", re.S)
            for v in re.findall(r"<version>\s*\$\{([^}]+)\}\s*</version>", d)}


def local_dependency_props(repo):
    """Properties used as dependency versions by any pom in the repo (api, omod, distro, ...)."""
    out = set()
    for root, _, files in os.walk(os.path.abspath(repo)):
        if "pom.xml" in files and not any(s in root for s in SKIP_DIRS):
            with open(os.path.join(root, "pom.xml"), encoding="utf-8") as f:
                out |= dependency_props(f.read())
    return out


def pom_chain(src, pom_path, repo, max_depth=6):
    """The distribution's pom and its parents, nearest first.

    Each level: dict(where, local, path, gh, version, props, deps, rules). A parent is read from the repo when
    its relativePath points at it, otherwise from the Maven repository (e.g. pihcore for pihemr).
    """
    root = os.path.abspath(repo)
    levels, text, path = [], None, os.path.abspath(pom_path)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    where, local, gh = os.path.relpath(path, root), True, None
    while text and len(levels) < max_depth:
        levels.append(dict(where=where, local=local, path=path if local else None, gh=gh,
                           version=pom_version(text), props=properties_block(text), deps=dependency_props(text),
                           rules=versions_plugin_rules(text)))
        parent = pom_parent(text)
        if not parent or not all(parent[:3]):
            break
        g, a, v, rel = parent
        nxt = None
        if local and rel != "":
            cand = os.path.normpath(os.path.join(os.path.dirname(path), rel if rel is not None else ".."))
            cand = os.path.join(cand, "pom.xml") if os.path.isdir(cand) else cand
            if cand.startswith(root) and os.path.isfile(cand):
                with open(cand, encoding="utf-8") as f:
                    body = f.read()
                if re.search(rf"<artifactId>\s*{re.escape(a)}\s*</artifactId>", re.sub(r"<parent>.*?</parent>", "", body, flags=re.S)):
                    nxt = body
                    path, where = cand, os.path.relpath(cand, root)
        if nxt is None:
            nxt = src.fetch(f"{src._path(g, a)}/{v}/{a}-{v}.pom")
            local, path, where = False, None, f"{g}:{a}:{v}"
            gh = pom_requirements(nxt or "")[2] or src.guess_repo(a)
        text = nxt
    if len(levels) > 1 and levels[0]["version"] is None:
        with open(pom_path, encoding="utf-8") as f:
            levels[0]["version"] = (pom_parent(f.read()) or (None, None, None))[2]
    return levels


def resolve_value(value, chain):
    """Resolve a distro file value through the pom chain.

    Returns dict(version, prop, level, built_here): prop is the first property named (where the version is
    set), level the index in chain that defines it (None for a literal), and built_here True when the value
    is this build's own version (${project.version}, or ${project.parent.version} with a parent in the repo).
    """
    prop = level = None
    built_here = False
    for _ in range(8):
        m = re.fullmatch(r"\$\{([^}]+)\}", value or "")
        if not m:
            break
        name = m.group(1)
        if name == "project.version":
            return dict(version=chain[0]["version"], prop=prop, level=level, built_here=True)
        if name == "project.parent.version" and len(chain) > 1:
            return dict(version=chain[1]["version"], prop=prop, level=level if level is not None else 0,
                        built_here=chain[1]["local"], parent=True)
        found = next((i for i, lv in enumerate(chain) if name in lv["props"]), None)
        if found is None:
            return dict(version=None, prop=prop or name, level=level, built_here=False)
        if prop is None:
            prop, level = name, found
        value = chain[found]["props"][name]
    return dict(version=value, prop=prop, level=level, built_here=built_here)


def in_use_since(repo, needle):
    """Date this repo's git history first added `needle`, or None."""
    r = subprocess.run(["git", "-C", repo, "log", "--reverse", "--format=%cs", "-S", needle],
                       capture_output=True, text=True)
    lines = r.stdout.split() if r.returncode == 0 else []
    return lines[0] if lines else None


# ---------- GitHub results ----------

def substantive_commits(compare):
    """Non-merge, non-noise commits from a GitHub compare response, as (date, sha, first line), oldest first."""
    out = []
    for c in (compare or {}).get("commits", []):
        if len(c.get("parents", [])) > 1:
            continue
        msg = c["commit"]["message"].splitlines()[0]
        if NOISE.search(msg):
            continue
        out.append((c["commit"]["committer"]["date"][:10], c["sha"][:8], msg))
    return sorted(out)


def ci_summary(check_runs, status):
    """(build result, failing advisory checks) for a branch head.

    The build result (success/failure/pending/none) counts only build and test checks. Advisory checks
    (OWASP, Dependabot, Sonar, CodeQL, coverage, vulnerability dashboards) never decide it; the ones that
    failed are returned by name, to report beside it.
    """
    entries = [(c.get("name", ""), c.get("conclusion") or c.get("status")) for c in (check_runs or {}).get("check_runs", [])]
    entries += [(x.get("context", ""), x.get("state")) for x in (status or {}).get("statuses", [])]
    entries = [(n, st) for n, st in entries if st not in ("skipped", "neutral", None)]
    advisory = sorted({n for n, st in entries if ADVISORY_CHECK.search(n) and st in FAILED})
    states = [st for n, st in entries if not ADVISORY_CHECK.search(n)]
    if not states:
        build = "none"
    elif any(st in FAILED for st in states):
        build = "failure"
    elif all(st == "success" for st in states):
        build = "success"
    else:
        build = "pending"
    return build, advisory


# ---------- recommendation ----------

def recommend(d, today, settle_days):
    """(action, reasons, proposed version) for one dependency, from the facts gathered in check_dependency.

    The proposed version is what the distribution would pin after following the action. A snapshot
    proposed for release stands in for that release.
    """
    cur, best, snap = d["current"], d["best_release"], d["snapshot"]
    moving = d.get("other_line", False)  # core, evaluated on a line other than the one it is on
    behind = bool(best) and (moving or (not cur.endswith("SNAPSHOT") and vkey(best) > vkey(cur)))
    stay = best if behind else cur
    if snap and d.get("problem"):
        return f"CHECK {snap} BY HAND", [d["problem"]], cur
    if not snap or d.get("problem"):
        reasons = [d["problem"]] if d.get("problem") else []
        if cur.endswith("SNAPSHOT") and not best:
            return "CHECK BY HAND", reasons + ["never released"], cur
        if cur.endswith("SNAPSHOT") and best and not moving:
            return f"PIN {best} OR FIND THE SNAPSHOT'S BRANCH", reasons, best
        return (f"UPGRADE to {best}" if behind else "UP TO DATE"), reasons, stay
    commits = d["commits"]
    running = cur == snap
    if not commits:
        if running or (cur.endswith("SNAPSHOT") and not moving):
            return f"PIN {d['since_release']}", [f"{snap} has nothing since {d['since_release']}"], d["since_release"]
        return (f"UPGRADE to {best}" if behind else "UP TO DATE"), [], stay
    quiet = days_between(commits[-1][0], today)
    facts = [f"{len(commits)} unreleased commit(s)", f"last change {quiet} day(s) ago"]
    blockers = []
    if d["build"] != "success":
        blockers.append(f"snapshot build is {d['build']}")
    if quiet is not None and quiet < settle_days:
        blockers.append(f"last change {quiet} day(s) ago (< {settle_days})")
    if running:
        used = days_between(d["in_use_since"], today)
        facts.append(f"here since {d['in_use_since'] or 'unknown'}")
        if used is not None and used < settle_days:
            blockers.append(f"here for {used} day(s) (< {settle_days})")
        if blockers:
            return f"KEEP {snap}; WAIT TO RELEASE", blockers, cur
        return f"RELEASE {snap}, THEN PIN THE RELEASE", facts, snap
    proven = [o for o in d["others"] if o["ci"] == "success" and
              (days_between(o["since"], today) is None or days_between(o["since"], today) >= settle_days)]
    prefix = f"UPGRADE to {best} NOW; " if behind else ""
    if blockers:
        return prefix + f"WAIT on {snap}", blockers, stay
    if proven:
        return (prefix + f"RELEASE {snap}, THEN MOVE TO IT",
                facts + [f"running in {', '.join(o['name'] for o in proven)}"], snap)
    return prefix + f"REVIEW {snap}: settled, but no distribution of ours runs it", facts, stay


# ---------- module requirements ----------

def parse_module_config(xml):
    """{id, package, requires: {package: version spec or None}} from an omod's config.xml."""
    def tag(name):
        m = re.search(rf"<{name}>\s*([^<]+?)\s*</{name}>", xml)
        return m.group(1) if m else None
    requires = {}
    block = re.search(r"<require_modules>(.*?)</require_modules>", xml, re.S)
    for attrs, pkg in re.findall(r"<require_module\b([^>]*)>\s*([^<]+?)\s*</require_module>", block.group(1) if block else ""):
        v = re.search(r'version\s*=\s*"([^"]*)"', attrs)
        requires[pkg] = v.group(1).strip() if v and v.group(1).strip() else None
    return dict(id=tag("id"), package=tag("package"), require_version=tag("require_version"), requires=requires)


def _bound(v, fill):
    b = base_version(v.replace("*", fill))
    return b + [int(fill)] * (4 - len(b)) if b else None


def version_matches(version, spec):
    """Whether a module version meets a require_module version, as OpenMRS reads it: a single version is
    a minimum, "a - b" is a range, "*" is a wildcard, and commas separate alternatives. None if unknown."""
    if not spec:
        return True
    if "$" in spec or not base_version(version):
        return None
    have = _bound(version, "0")
    for item in spec.split(","):
        rng = re.fullmatch(r"\s*([\d.*]+)(?:-\w+)?\s+-\s+([\d.*]+)(?:-\w+)?\s*", item) or \
            re.fullmatch(r"\s*([\d.*]+)\s*-\s*([\d.*]+)\s*", item)
        if rng:
            lo, hi = _bound(rng.group(1), "0"), _bound(rng.group(2), "999999")
        elif "*" in item:
            lo, hi = _bound(item.strip(), "0"), _bound(item.strip(), "999999")
        else:
            lo, hi = _bound(item.strip(), "0"), None
        if lo is None:
            return None
        if have >= lo and (hi is None or have <= hi):
            return True
    return False


def omod_artifact(a):
    """The omod artifact of a module, from any of its artifacts (x-api, x-omod-common, x-omod)."""
    return MODULE_ARTIFACT.sub("", a) + "-omod"


def requirement_problems(versions, configs, core=None):
    """Unmet require_version and require_modules in one set of versions.

    versions: {package: (property, version)} for every module the distribution pins.
    configs: {(package, version): parsed config.xml} for those that could be read.
    core: the core version the set runs on.
    Returns [dict(prop, version, needs, spec, have, kind)], kind "core", "too old", "missing" or "unknown".
    """
    out = []
    for pkg, (prop, version) in sorted(versions.items(), key=lambda kv: kv[1][0]):
        cfg = configs.get((pkg, version))
        spec = (cfg or {}).get("require_version")
        if core and spec:
            ok = version_matches(core, spec)
            if ok is not True:
                out.append(dict(prop=prop, version=version, needs=CORE_PACKAGE, spec=spec, have=core,
                                kind="core" if ok is False else "unknown"))
        for need, spec in sorted((cfg or {}).get("requires", {}).items()):
            if need not in versions:
                out.append(dict(prop=prop, version=version, needs=need, spec=spec, have=None, kind="missing"))
                continue
            have = versions[need][1]
            ok = version_matches(have, spec)
            if ok is not True:
                out.append(dict(prop=prop, version=version, needs=need, spec=spec, have=have,
                                kind="too old" if ok is False else "unknown"))
    return out


def short_module(package):
    return package.replace("org.openmrs.module.", "")


def reconcile(src, rows, core, rounds=8):
    """Make the proposed versions fit together, in place.

    Recommendations are made one module at a time. Here, each module whose proposed version differs from
    its current one is checked against config.xml (require_version and require_modules) within the whole
    proposed set. A requirement that is newly unmet is fixed by a companion upgrade when the required
    module's best release meets it; otherwise the module steps back to the newest release between its
    current and proposed versions whose requirements are met, or holds at its current version. A version
    the user asked for (--want) is never changed: other modules come up to meet it where a release does,
    and what is still unmet is reported. Repeats until nothing changes, since a step back can unsettle
    modules that needed the newer version.
    Returns the changes made, as text.
    """
    mods = sorted((d for d in rows if d["kind"] == "omod"), key=lambda d: d["id"])
    cfg = lambda d, v: src.module_config(*d["artifact"].split(":"), v) if v else None
    by_pkg = {}
    for d in mods:
        c = cfg(d, d["current"]) or cfg(d, d["proposed"])
        by_pkg[(c or {}).get("package") or f"org.openmrs.module.{d['id']}"] = d

    def unmet(d, v):
        """{(needed, kind): spec} for d at version v against the proposed set; kind core, missing or too old."""
        c = cfg(d, v) or {}
        out = {}
        if c.get("require_version") and version_matches(core, c["require_version"]) is False:
            out[(CORE_PACKAGE, "core")] = c["require_version"]
        for need, spec in c.get("requires", {}).items():
            y = by_pkg.get(need)
            if y is None:
                out[(need, "missing")] = spec
            elif version_matches(y["proposed"], spec) is False:
                out[(need, "too old")] = spec
        return out

    def runs_on_core(d, v):
        pom_core = src.requirements(*d["artifact"].split(":"), v)[0]
        spec = src.config_core(*d["artifact"].split(":"), v)
        return core_ok(pom_core, core) is not False and (not spec or version_matches(core, spec) is not False)

    def describe(d, v, probs):
        parts = []
        for (need, kind), spec in probs.items():
            if kind == "core":
                parts.append(f"{d['id']} {v} requires core {spec}")
            elif kind == "missing":
                parts.append(f"{d['id']} {v} needs {short_module(need)} {spec or ''}".rstrip() + ", which the distribution lacks")
            else:
                parts.append(f"{d['id']} {v} needs {short_module(need)} {spec}, and no release of it on this core meets that")
        return "; ".join(parts)

    ruled_out = {d["id"]: set() for d in mods}  # versions found not to fit, never proposed again
    changes = []
    for _ in range(rounds):
        changed = False
        for d in mods:
            if d["proposed"] == d["current"]:
                continue
            already = unmet(d, d["current"])
            probs = {k: v for k, v in unmet(d, d["proposed"]).items() if k not in already}
            if not probs:
                continue
            blocking = {}
            for (need, kind), spec in probs.items():
                y = by_pkg.get(need)
                best = y and y["best_release"]
                if kind == "too old" and best and version_matches(best, spec) and best != y["proposed"] \
                        and best not in ruled_out[y["id"]] and not y.get("wanted"):
                    note = f"needed by {d['id']} {d['proposed']}"
                    y["proposed"], y["action"] = best, f"UPGRADE to {best} ({note})"
                    y["reasons"] = y["reasons"] + [note]
                    changes.append(f"{y['id']} -> {best}, {note}")
                    changed = True
                else:
                    blocking[(need, kind)] = spec
            if not blocking:
                continue
            if d.get("wanted"):
                why = describe(d, d["proposed"], blocking) + " (requested, so not changed)"
                if why not in changes:
                    changes.append(why)
                    d["reasons"] = d["reasons"] + [why]
                continue
            old, why = d["proposed"], describe(d, d["proposed"], blocking)
            ruled_out[d["id"]].add(old)
            alt = None
            for v in reversed([r for r in d["releases"] if vkey(d["current"]) < vkey(r) < vkey(old)
                               and r not in ruled_out[d["id"]]][-8:]):
                if runs_on_core(d, v) and not {k: s for k, s in unmet(d, v).items() if k not in already}:
                    alt = v
                    break
            was = d["action"]
            if alt:
                d["proposed"], d["action"] = alt, f"UPGRADE to {alt}, NOT {old}"
            else:
                d["proposed"], d["action"] = d["current"], f"HOLD at {d['current']}"
            d["reasons"] = d["reasons"] + [why, f"was: {was}"]
            changes.append(f"{d['id']} {old} -> {d['proposed']}: {why}")
            changed = True
        if not changed:
            break
    return changes


def check_requirements(src, rows, core=None, proposed_core=None):
    """Unmet require_version and require_modules among the current versions (on `core`) and among the
    proposed ones (on `proposed_core`, which defaults to `core`)."""
    mods = [d for d in rows if d["kind"] == "omod"]
    wanted = {(d["artifact"], v) for d in mods for v in (d["current"], d["proposed"]) if v}
    with ThreadPoolExecutor(max_workers=8) as pool:
        found = dict(zip(wanted, pool.map(lambda w: src.module_config(*w[0].split(":"), w[1]), wanted)))
    package = {}
    for d in mods:
        cfg = found.get((d["artifact"], d["current"])) or found.get((d["artifact"], d["proposed"]))
        package[d["artifact"]] = cfg["package"] if cfg and cfg.get("package") else f"org.openmrs.module.{d['id']}"
    configs = {(package[art], v): cfg for (art, v), cfg in found.items() if cfg}
    result = {}
    for which in ("current", "proposed"):
        versions = {package[d["artifact"]]: (d["id"], d[which]) for d in mods}
        best = {package[d["artifact"]]: d["best_release"] for d in mods}
        result[which] = requirement_problems(versions, configs, core if which == "current" else proposed_core or core)
        for prob in result[which]:
            if prob["kind"] == "too old":
                fix = best.get(prob["needs"])
                prob["fix"] = fix if fix and version_matches(fix, prob["spec"]) else None
    result["unread"] = sorted(d["id"] for d in mods if not found.get((d["artifact"], d["current"])))
    return result


class RemoteFile(io.RawIOBase):
    """A read-only, seekable view of a URL through HTTP range requests, so zipfile can read one entry of a jar."""

    def __init__(self, url, size):
        self.url, self.size, self.pos = url, size, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        self.pos = {0: 0, 1: self.pos, 2: self.size}[whence] + offset
        return self.pos

    def readinto(self, b):
        if self.pos >= self.size or not len(b):
            return 0
        end = min(self.pos + len(b), self.size) - 1
        req = urllib.request.Request(self.url, headers={"Range": f"bytes={self.pos}-{end}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
        b[:len(data)] = data
        self.pos += len(data)
        return len(data)


# ---------- network ----------

class Sources:
    def __init__(self, maven_repo=MAVEN_REPO, github_orgs=GITHUB_ORGS):
        self.maven_repo = maven_repo.rstrip("/")
        self.github_orgs = github_orgs
        self._configs = {}

    def fetch(self, url):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:
            return None

    def gh_api(self, path):
        r = subprocess.run(["gh", "api", path], capture_output=True, text=True)
        if r.returncode != 0 or not r.stdout.strip():
            return None
        return json.loads(r.stdout)

    def _path(self, g, a):
        return f"{self.maven_repo}/{g.replace('.', '/')}/{a}"

    def versions(self, g, a):
        md = self.fetch(f"{self._path(g, a)}/maven-metadata.xml") or ""
        return split_versions(re.findall(r"<version>([^<]+)</version>", md))

    def requirements(self, g, a, v):
        pom = self.fetch(f"{self._path(g, a)}/{v}/{a}-{v}.pom") or ""
        parent = re.search(r"<parent>.*?<groupId>([^<]+)</groupId>.*?<artifactId>([^<]+)</artifactId>"
                           r".*?<version>([^<]+)</version>.*?</parent>", pom, re.S)
        text = pom
        if parent and parent.group(2) != a and not parent.group(2).startswith("openmrs-"):
            pg, pa, pv = parent.groups()
            text = pom + (self.fetch(f"{self._path(pg, pa)}/{pv}/{pa}-{pv}.pom") or "")
        core, java, gh, tag = pom_requirements(text)
        return core, java, gh or self.guess_repo(a), tag

    def guess_repo(self, artifact):
        mid = re.sub(r"-(omod|api)$", "", artifact)
        for org in self.github_orgs:
            for name in (f"openmrs-module-{mid}", f"openmrs-owa-{mid}", mid):
                if self.gh_api(f"repos/{org}/{name}"):
                    return f"{org}/{name}"
        return None

    def config_core(self, g, a, v):
        """The core a module version requires in its config.xml (<require_version>), or None if unreadable."""
        if not MODULE_ARTIFACT.search(a):
            return None
        spec = (self.module_config(g, a, v) or {}).get("require_version")
        return spec if spec and "$" not in spec else None

    def best_compatible(self, g, a, releases, target, tries=8):
        """Newest of the last `tries` releases that runs on target core: (version, pom core, config.xml core,
        java, github repo, tag).

        Both must allow the target. The pom's core is what the module was built against; config.xml's
        <require_version> is what OpenMRS enforces at startup, and may be looser or stricter.
        """
        for v in reversed(releases[-tries:]):
            core, java, gh, tag = self.requirements(g, a, v)
            if core_ok(core, target) is False:
                continue
            spec = self.config_core(g, a, v)
            if spec and version_matches(target, spec) is False:
                continue
            return v, core, spec, java, gh, tag
        return None, "?", None, "?", None, None

    def branch_pom(self, gh, branch):
        c = self.gh_api(f"repos/{gh}/contents/pom.xml?ref={branch}")
        return base64.b64decode(c["content"]).decode("utf-8", "replace") if c else None

    def snapshot_branches(self, gh):
        """[(branch, snapshot version, core it needs)] for master/main/N.x branches building a SNAPSHOT."""
        branches, page = [], 1
        while True:
            got = self.gh_api(f"repos/{gh}/branches?per_page=100" + (f"&page={page}" if page > 1 else "")) or []
            branches += [b["name"] for b in got]
            if len(got) < 100:
                break
            page += 1
        out = []
        for b in [b for b in branches if b in ("master", "main") or re.fullmatch(r"\d+(\.\d+)?\.x", b)]:
            pom = self.branch_pom(gh, b)
            v = pom_version(pom)
            if v and v.endswith("SNAPSHOT"):
                out.append((b, v, pom_requirements(pom)[0]))
        return out

    def find_tag(self, gh, version, hint=None):
        short = re.sub(r"^openmrs-(module|contrib)-", "", gh.split("/")[1])
        for t in [hint, version, f"v{version}", f"{short}-{version}"]:
            if t and self.gh_api(f"repos/{gh}/git/ref/tags/{t}"):
                return t
        return None

    def _zip_entry(self, url, name):
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=30) as r:
            size = int(r.headers["Content-Length"])
        with zipfile.ZipFile(io.BufferedReader(RemoteFile(url, size), 65536)) as z:
            return z.read(name).decode("utf-8", "replace")

    def module_config(self, g, a, v):
        key = (g, omod_artifact(a), v)
        if key not in self._configs:
            self._configs[key] = self._read_module_config(g, a, v)
        return self._configs[key]

    def _read_module_config(self, g, a, v):
        """Parsed config.xml of the omod for artifact a at version v, or None.

        Placeholders a module left unfiltered (${x}) are filled from its own pom and parent pom.
        """
        omod = omod_artifact(a)
        base = f"{self._path(g, omod)}/{v}/{omod}-{v}"
        xml = None
        for attempt in range(2):
            for ext in (".jar", ".omod"):
                try:
                    xml = self._zip_entry(base + ext, "config.xml")
                    break
                except urllib.error.HTTPError as e:
                    e.close()
                except Exception:
                    continue
            if xml:
                break
        if xml is None:
            return None
        if "${" in xml:
            pom = self.fetch(base + ".pom") or ""
            parent = re.search(r"<parent>.*?<groupId>([^<]+)</groupId>.*?<artifactId>([^<]+)</artifactId>"
                               r".*?<version>([^<]+)</version>.*?</parent>", pom, re.S)
            if parent:
                pg, pa, pv = parent.groups()
                pom += self.fetch(f"{self._path(pg, pa)}/{pv}/{pa}-{pv}.pom") or ""
            props = pom_props(pom)
            xml = re.sub(r"\$\{([^}]+)\}", lambda m: props.get(m.group(1), m.group(0)), xml)
        return parse_module_config(xml)

    def last_modified(self, url):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=30) as r:
                lm = r.headers.get("Last-Modified")
            return datetime.datetime.strptime(lm, "%a, %d %b %Y %H:%M:%S %Z").date().isoformat() if lm else None
        except Exception:
            return None

    def file_at(self, gh, path, ref):
        c = self.gh_api(f"repos/{gh}/contents/{path}?ref={ref}")
        return base64.b64decode(c["content"]).decode("utf-8", "replace") if c and "content" in c else ""

    def remote_since(self, gh, path, prop, value):
        """Date the default branch of gh started setting <prop>value</prop> in path, from GitHub's history:
        a binary search over the file's last 100 commits, assuming the value hasn't flip-flopped."""
        commits = self.gh_api(f"repos/{gh}/commits?path={path}&per_page=100") or []
        pat = re.compile(rf"<{re.escape(prop)}>\s*{re.escape(value)}\s*</{re.escape(prop)}>")
        has = lambda i: bool(pat.search(self.file_at(gh, path, commits[i]["sha"])))
        if not commits or not has(0):
            return None
        lo, hi = 0, len(commits) - 1
        if has(hi):
            lo = hi
        while hi - lo > 1:
            mid = (lo + hi) // 2
            lo, hi = (mid, hi) if has(mid) else (lo, mid)
        return commits[lo]["commit"]["committer"]["date"][:10]

    def published_distro(self, coord):
        """dict(name, pins, ci, published) for a distribution published to Maven, e.g.
        org.pih.openmrs:pihmalawi-distro[:version]. Pins come from the openmrs-distro.properties inside it,
        keyed (kind, id). Without a version, the newest published one is read."""
        g, a, *v = coord.split(":")
        rel, snaps = self.versions(g, a)
        v = v[0] if v else (max(rel + snaps, key=vkey) if rel + snaps else None)
        if not v:
            return None
        url = f"{self._path(g, a)}/{v}/{a}-{v}.jar"
        try:
            text = self._zip_entry(url, DISTRO_FILE)
        except Exception:
            return None
        pins = {(e["kind"], e["id"]): e["value"] for e in distro_entries(parse_properties_file(text))}
        gh = self.requirements(g, a, v)[2]
        ci = "unknown"
        if gh:
            default = (self.gh_api(f"repos/{gh}") or {}).get("default_branch", "master")
            ci = self.build_result(gh, default)[0]
        return dict(name=f"{a} {v}", pins=pins, ci=ci, published=self.last_modified(url))

    def build_result(self, gh, ref):
        return ci_summary(self.gh_api(f"repos/{gh}/commits/{ref}/check-runs?per_page=100"),
                          self.gh_api(f"repos/{gh}/commits/{ref}/status"))


def pick_snapshot(branches, target):
    """The (branch, version, core) to evaluate: master/main when it runs on the target core, otherwise the
    newest N.x branch that does."""
    ok = [b for b in branches if core_ok(b[2], target) is not False]
    main = [b for b in ok if b[0] in ("master", "main")]
    return main[0] if main else max(ok, key=lambda b: vkey(b[1])) if ok else None


# ---------- per dependency ----------

def apply_want(src, d, want, target=None):
    """Replace d's recommendation with a version the user asked for, keeping the one it replaces as a reason."""
    was, cur = d["action"], d["current"]
    verb = "KEEP" if want == cur else "UPGRADE to" if vkey(want) > vkey(cur) else "MOVE to"
    d["wanted"], d["proposed"], d["action"] = want, want, f"{verb} {want} (requested)"
    reasons = [f"without the request: {was}"] + d["reasons"]
    if target and d["kind"] == "omod":
        g, a = d["artifact"].split(":")
        core, spec = src.requirements(g, a, want)[0], src.config_core(g, a, want)
        if core_ok(core, target) is False or (spec and version_matches(target, spec) is False):
            reasons.append(f"{want} needs core {spec or core}; the core here is {target}")
    d["reasons"] = reasons


def check_dependency(src, e, target, repo, others, today, settle_days, want=None):
    """Facts and a recommendation for one distro entry (from distro_entries, resolved, with `where` and
    `since` lookups filled in by main). target: for a module, the core it must run on; ignored for core,
    which is evaluated on its own line, or on the wanted version's. want: a version the user asked for."""
    g, a, cur = e["g"], e["a"], e["version"]
    releases, snaps = src.versions(g, a)
    d = dict(key=e["key"], id=e["id"], kind=e["kind"], prop=e["prop"], defined_in=e["defined_in"],
             declared=e["declared"], artifact=f"{g}:{a}", current=cur, best_release=None, needs_core=None,
             needs_core_config=None, java=None, repo=None, snapshot=None, snapshot_branch=None, snapshot_core=None,
             since_release=None, commits=[], build=None, advisory_failures=[], in_use_since=None, others=[],
             problem=None, releases=releases, range=e.get("range"))
    if not releases and not snaps:
        d["problem"] = "not found in the Maven repository"
        d["action"], d["reasons"], d["proposed"] = "CHECK BY HAND", [d["problem"]], cur
        if want:
            apply_want(src, d, want)
        return d

    if (g, a) == CORE:
        line = line_of(want or cur)
        d["other_line"] = line != line_of(cur)
        d["best_release"] = (on_line(releases, line) or [None])[-1]
        d["repo"] = CORE_REPO
        line_snaps = on_line(snaps, line)
        if line_snaps:
            d["snapshot"], d["snapshot_branch"] = line_snaps[-1], f"{line}.x"
    else:
        best, core, spec, java, gh, tag = src.best_compatible(g, a, releases, target) if releases else \
            (None, "?", None, "?", None, None)
        d.update(best_release=best, needs_core=core, needs_core_config=spec, java=java, repo=gh or src.guess_repo(a))
        if d["repo"]:
            pick = pick_snapshot(src.snapshot_branches(d["repo"]), target)
            if pick:
                d["snapshot_branch"], d["snapshot"], d["snapshot_core"] = pick
                spec = src.config_core(g, a, d["snapshot"])
                if spec:
                    if spec != d["snapshot_core"]:
                        d["snapshot_core"] = f"{d['snapshot_core']}; config.xml: {spec}"
                    if version_matches(target, spec) is False:
                        d["problem"] = f"{d['snapshot']}'s config.xml requires core {spec}"
            elif cur.endswith("SNAPSHOT"):
                d["problem"] = f"no master/main/N.x branch builds a SNAPSHOT that runs on core {target}"
        else:
            d["problem"] = "GitHub repository not found"

    if d["snapshot"] and d["repo"]:
        since = previous_release(releases, d["snapshot"])
        d["since_release"] = since
        tag = src.find_tag(d["repo"], since) if since else None
        if tag:
            d["commits"] = substantive_commits(src.gh_api(f"repos/{d['repo']}/compare/{tag}...{d['snapshot_branch']}"))
            d["build"], d["advisory_failures"] = src.build_result(d["repo"], d["snapshot_branch"])
        elif not d["problem"]:
            d["problem"] = f"release tag for {since} not found" if since else "no earlier release to compare with"
        if cur == d["snapshot"]:
            d["in_use_since"] = e["since"]() if e.get("since") else None
        for o in others:
            if o["pins"].get((e["kind"], e["id"])) == d["snapshot"]:
                d["others"].append(dict(name=o["name"], since=None, published=o["published"], ci=o["ci"]))
    d["action"], d["reasons"], d["proposed"] = recommend(d, today, settle_days)
    if want:
        apply_want(src, d, want, None if (g, a) == CORE else target)
    d["range_in"], d["excluded_in"] = e.get("range_in"), e.get("excluded")
    return d


def versions_plugin_findings(rows):
    """Where the versions-maven-plugin configuration disagrees with the recommendations. The ranges and
    exclusions are not trusted: the recommendations ignore them, and this lists what to update."""
    out = []
    for d in rows:
        rng = d.get("range")
        if rng:
            outside = sorted({v for v in (d["proposed"], d["best_release"]) if v and not in_range(v, rng)},
                             key=vkey)
            if outside:
                out.append(f"<{d['prop']}> is held to {rng} in {d['range_in']}, which excludes "
                           f"{', '.join(outside)}: widen or remove the range")
        if d.get("excluded_in"):
            out.append(f"<{d['prop']}> is excluded from the versions plugin in {d['excluded_in']}: "
                       f"check that this is still intended")
    return out


def resolve_entries(src, repo, distro_path):
    """The distro file's entries, resolved through the pom chain, with where each version is set, whether a
    pom declares it as a dependency, and how to find since when it has been pinned."""
    chain = pom_chain(src, os.path.join(os.path.dirname(distro_path), "pom.xml"), repo)
    with open(distro_path, encoding="utf-8") as f:
        lines = parse_properties_file(f.read())
    deps = set().union(local_dependency_props(repo), *(lv["deps"] for lv in chain))
    out, unresolved = [], []
    for e in distro_entries(lines):
        r = resolve_value(e["value"], chain)
        if r["built_here"]:
            continue
        if not r["version"] or "${" in r["version"]:
            unresolved.append(e["key"])
            continue
        lv = chain[r["level"]] if r["level"] is not None else None
        e.update(version=r["version"], prop=r["prop"],
                 defined_in=(f"{lv['where']}" + (f" (github.com/{lv['gh']})" if lv["gh"] else "")) if lv
                 else os.path.relpath(distro_path, repo),
                 declared=r["prop"] in deps or e["kind"] == "war" or r.get("parent", False))
        held = next(((lv2["rules"][0][r["prop"]], lv2["where"]) for lv2 in chain if r["prop"] in lv2["rules"][0]), None)
        e["range"], e["range_in"] = held or (None, None)
        e["excluded"] = next((lv2["where"] for lv2 in chain if r["prop"] in lv2["rules"][1]), None)
        version = r["version"]
        if lv is None:
            needle = f"{e['key']}={version}"
            e["since"] = lambda n=needle: in_use_since(repo, n)
        elif lv["local"]:
            needle = f"<{r['prop']}>{version}</{r['prop']}>"
            e["since"] = lambda n=needle: in_use_since(repo, n)
        elif lv["gh"]:
            e["since"] = lambda g=lv["gh"], p=r["prop"], v=version: src.remote_since(g, "pom.xml", p, v)
        out.append(e)
    return out, unresolved, chain


# ---------- output ----------

def requirement_lines(reqs):
    def line(p):
        need = p["needs"].replace("org.openmrs.module.", "")
        if p["needs"] == CORE_PACKAGE:
            return f"  {p['prop']} {p['version']} requires core {p['spec']} in its config.xml; target is {p['have']}" + \
                (" (can't compare)" if p["kind"] == "unknown" else "")
        if p["kind"] == "missing":
            return f"  {p['prop']} {p['version']} needs {need} {p['spec'] or ''}".rstrip() + ", which the distribution does not include"
        text = f"  {p['prop']} {p['version']} needs {need} {p['spec']}; has {p['have']}"
        if p["kind"] == "unknown":
            return text + " (can't compare)"
        if p["kind"] == "too old":
            return text + (f"; its best release {p['fix']} meets it" if p.get("fix")
                           else "; no release that runs on this core meets it")
        return text
    out = ["", "## Module requirements (require_version and require_modules in each omod's config.xml)"]
    for which, title in (("current", "Current versions"), ("proposed", "After the recommendations")):
        probs = reqs[which]
        out.append(f"{title}: " + ("all met" if not probs else f"{len(probs)} problem(s)"))
        out += [line(p) for p in probs]
    if reqs["unread"]:
        out.append(f"Not checked (no omod config.xml found): {', '.join(reqs['unread'])}")
    return out


def text_report(info, rows, today, reqs=None):
    core = info["core"]
    out = [f"Distribution: {info['distro_file']}",
           f"Core: {core['current']}, evaluated on the {core['line']}.x line; modules checked against its "
           f"{'requested' if core.get('wanted') else 'recommended'} version, {core['target']}."]
    if core["newer_lines"]:
        lines = ", ".join(f"{k}.x (newest {v})" for k, v in core["newer_lines"].items())
        out.append(f"Newer core lines exist: {lines}. Moving to one is a separate decision (--want openmrs-core=VERSION).")
    if info["others"]:
        out.append("Compared with: " + ", ".join(f"{o['name']} (build {o['ci']})" for o in info["others"]))
    out.append("Versions are set in: " + ", ".join(info["defined_in"]))
    out.append("")
    cols = ("key", "current", "best", "snap", "commits", "quiet", "action")
    hdr = dict(key="distro entry", current="current", best="best release", snap="latest snapshot",
               commits="unreleased", quiet="last change", action="recommendation")
    table = []
    for d in rows:
        quiet = days_between(d["commits"][-1][0], today) if d["commits"] else None
        table.append(dict(key=d["key"], current=d["current"], best=d["best_release"] or "-",
                          snap=f"{d['snapshot']} ({d['snapshot_branch']})" if d["snapshot"] else "-",
                          commits=str(len(d["commits"])) if d["snapshot"] else "-",
                          quiet=f"{quiet}d ago" if quiet is not None else "-", action=d["action"]))
    width = {c: max(len(r[c]) for r in table + [hdr]) for c in cols}
    for r in [hdr] + table:
        out.append("  ".join(r[c].ljust(width[c]) for c in cols).rstrip())
    if info["unresolved"]:
        out += ["", "Could not resolve: " + ", ".join(info["unresolved"])]
    undeclared = [d["key"] for d in rows if not d["declared"]]
    if undeclared:
        out += ["", "Not declared as a pom dependency (Maven vulnerability checks and the versions plugin won't see "
                    "them): " + ", ".join(undeclared)]
    if info.get("versions_plugin"):
        out += ["", "## versions-maven-plugin configuration to update"] + [f"  {c}" for c in info["versions_plugin"]]
    if info.get("reconciled"):
        out += ["", "## Adjusted so the recommended versions fit together"] + [f"  {c}" for c in info["reconciled"]]
    if reqs:
        out += requirement_lines(reqs)
    for d in rows:
        if not (d["commits"] or d["reasons"] or d["others"]):
            continue
        out += ["", f"### {d['key']}  {d['current']}  ->  {d['action']}"]
        out.append(f"  set by {'<' + d['prop'] + '>' if d['prop'] else 'its value'} in {d['defined_in']}")
        if d["repo"] and d["needs_core"]:
            cfg = d.get("needs_core_config")
            cfg = f"; config.xml: {cfg}" if cfg and cfg != d["needs_core"] else ""
            out.append(f"  github.com/{d['repo']}  best release {d['best_release'] or '-'} "
                       f"(needs core {d['needs_core']}{cfg}, java {d['java']})")
        elif d["repo"]:
            out.append(f"  github.com/{d['repo']}  best release {d['best_release'] or '-'}")
        if d["snapshot"]:
            out.append(f"  {d['snapshot']} on {d['snapshot_branch']}: {len(d['commits'])} commit(s) since {d['since_release']}; "
                       f"build {d['build'] or 'not checked'}" + (f"; needs core {d['snapshot_core']}" if d["snapshot_core"] else ""))
        if d["advisory_failures"]:
            out.append(f"  advisory checks failing: {', '.join(d['advisory_failures'])}")
        if d["current"] == d["snapshot"]:
            out.append(f"  in this distribution since {d['in_use_since'] or 'unknown'}")
        for o in d["others"]:
            out.append(f"  also in {o['name']} (published {o['published'] or 'unknown'}, build {o['ci']})")
        if d["reasons"]:
            out.append(f"  why: {'; '.join(d['reasons'])}")
        out += [f"    {dt} {sha} {msg}" for dt, sha, msg in d["commits"]]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo", help="local clone of the distribution (the repo holding its openmrs-distro.properties)")
    ap.add_argument("--compare-with", default="",
                    help="comma-separated published distributions, groupId:artifactId[:version]")
    ap.add_argument("--want", action="append", default=[], metavar="ID=VERSION",
                    help="a version the user needs, e.g. openmrs-core=2.8.11-SNAPSHOT or emrapi=3.6.0; repeatable. "
                         "ID is the distro entry's id or key (omod.emrapi)")
    ap.add_argument("--settle-days", type=int, default=14,
                    help="days a snapshot must go unchanged, and be in use, before it is recommended for release")
    ap.add_argument("--json", action="store_true", help="print one JSON document instead of the text report")
    ap.add_argument("--maven-repo", default=MAVEN_REPO)
    ap.add_argument("--github-orgs", default=",".join(GITHUB_ORGS))
    a = ap.parse_args()

    src = Sources(a.maven_repo, a.github_orgs.split(","))
    distro_path = find_distro_file(a.repo)
    if not distro_path:
        ap.error(f"no {DISTRO_FILE} in {a.repo}: this checks distributions")
    entries, unresolved, chain = resolve_entries(src, a.repo, distro_path)
    war = next((e for e in entries if e["kind"] == "war"), None)
    if not war:
        ap.error("war.openmrs is missing or unresolved")
    core_releases, core_snaps = src.versions(*CORE)
    wants = {}
    for w in a.want:
        name, _, version = w.partition("=")
        e = next((e for e in entries if name.strip() in (e["id"], e["key"])), None)
        if not e or not version.strip():
            ap.error(f"--want {w}: expected ID=VERSION with ID a distro entry (e.g. openmrs-core, emrapi)")
        if version.strip() not in sum(src.versions(e["g"], e["a"]), []):
            ap.error(f"--want {w}: no such {e['g']}:{e['a']} version in {a.maven_repo}")
        wants[e["key"]] = version.strip()
    today = datetime.date.today()

    coords = [c.strip() for c in a.compare_with.split(",") if c.strip()]
    bad = [c for c in coords if c.count(":") not in (1, 2)]
    if bad:
        ap.error(f"--compare-with takes groupId:artifactId[:version]: {', '.join(bad)}")
    others = []
    for c in coords:
        o = src.published_distro(c)
        if not o:
            ap.error(f"--compare-with: could not read {DISTRO_FILE} from {c}")
        others.append(o)
    core_row = check_dependency(src, war, None, a.repo, others, today, a.settle_days, wants.get(war["key"]))
    target = core_row["proposed"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(lambda e: core_row if e is war else check_dependency(
            src, e, target, a.repo, others, today, a.settle_days, wants.get(e["key"])), entries))

    info = dict(distro_file=os.path.relpath(distro_path, a.repo),
                defined_in=sorted({d["defined_in"] for d in rows}),
                core=dict(current=war["version"], line=line_of(target), target=target, wanted=bool(core_row.get("wanted")),
                          newer_lines=newer_core_lines(core_releases, target)),
                others=[dict(name=o["name"], ci=o["ci"], published=o["published"]) for o in others],
                unresolved=unresolved)
    info["reconciled"] = reconcile(src, rows, target)
    reqs = check_requirements(src, rows, war["version"], target)
    info["versions_plugin"] = versions_plugin_findings(rows)
    for d in rows:
        d.pop("releases", None)
    if a.json:
        print(json.dumps(dict(date=today.isoformat(), **info, dependencies=rows, requirements=reqs), indent=2))
    else:
        print(text_report(info, rows, today, reqs))


if __name__ == "__main__":
    main()
