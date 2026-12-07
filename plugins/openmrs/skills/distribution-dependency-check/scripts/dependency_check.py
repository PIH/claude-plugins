#!/usr/bin/env python3
"""Check an OpenMRS distribution's dependencies against their releases and snapshots, and recommend
what to upgrade, release, or wait on.

The distribution is a local repo whose poms and openmrs-distro.properties pin versions through
${properties}. For every pinned dependency, core included, it looks at:

  - the newest release that runs on the target core
  - the newest SNAPSHOT that runs on the target core, on master/main or an N.x branch: the commits
    on it since the previous release (release, CI and bot commits left out), when it last changed,
    and whether its build passes (advisory OWASP/Dependabot/Sonar checks are listed separately)
  - how long this distribution has pinned that SNAPSHOT, from its git history
  - which other distributions (--compare-with, local clones) pin that SNAPSHOT, since when, and
    whether their default branch is green

and recommends one of: UP TO DATE, UPGRADE to a release, PIN the release a snapshot equals,
RELEASE the snapshot we run then pin it, RELEASE a snapshot others run then move to it,
REVIEW a settled snapshot no distribution of ours runs, or WAIT on a snapshot that is still changing.

The target core stays on the distribution's current maintenance line (e.g. 2.8.x): its newest
release on that line, or the line's SNAPSHOT if the distribution already pins it. Pass --core to
evaluate another line; that is a deliberate decision, never the default.

Read-only: Maven metadata and poms over HTTPS, GitHub through the gh CLI, local git history.

Usage: python3 -I dependency_check.py <distro-dir> [--compare-with DIR[,DIR...]] [--core VERSION]
           [--settle-days 14] [--json] [--maven-repo URL] [--github-orgs openmrs,PIH,Bahmni]
"""
import argparse
import base64
import datetime
import json
import os
import re
import subprocess
import urllib.request
from concurrent.futures import ThreadPoolExecutor

MAVEN_REPO = "https://openmrs.jfrog.io/artifactory/public"
GITHUB_ORGS = ["openmrs", "PIH", "Bahmni"]
CORE = ("org.openmrs.api", "openmrs-api")
CORE_REPO = "openmrs/openmrs-core"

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


def core_target(current, releases, explicit=None):
    """The core version modules are checked against: --core if given, otherwise the newest version
    on the current core's maintenance line (the current SNAPSHOT counts if it is newer)."""
    if explicit:
        return explicit
    line = on_line(releases, line_of(current))
    if not line or vkey(current) > vkey(line[-1]):
        return current
    return line[-1]


def newer_core_lines(releases, current):
    """{line: newest release} for core lines newer than the current one."""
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


def read_properties(repo):
    """All <properties> across the repo's poms; the root pom wins over sub-modules."""
    props = {}
    root_dir = os.path.abspath(repo)
    for root, _, files in os.walk(root_dir):
        if "pom.xml" not in files or any(s in root for s in SKIP_DIRS):
            continue
        with open(os.path.join(root, "pom.xml"), encoding="utf-8") as f:
            m = re.search(r"<properties>(.*?)</properties>", f.read(), re.S)
        if m:
            for k, v in pom_props(m.group(1)).items():
                if root == root_dir or k not in props:
                    props[k] = v
    return props


def find_artifacts(repo):
    """property -> (groupId, artifactId) for each ${property} used as an artifact's version."""
    found = {}
    for root, _, files in os.walk(os.path.abspath(repo)):
        if any(s in root for s in SKIP_DIRS):
            continue
        for name in files:
            path = os.path.join(root, name)
            if name == "openmrs-distro.properties":
                with open(path, encoding="utf-8") as f:
                    lines = dict(l.split("=", 1) for l in f.read().splitlines()
                                 if "=" in l and not l.lstrip().startswith("#"))
                lines = {k.strip(): v.strip() for k, v in lines.items()}
                for k, v in lines.items():
                    m = re.fullmatch(r"\$\{([^}]+)\}", v)
                    if not m:
                        continue
                    if k == "war.openmrs":
                        found[m.group(1)] = CORE
                    elif re.match(r"(omod|owa)\.", k) and not re.search(r"\.(groupId|type|namespace)$", k):
                        kind, mid = k.split(".", 1)
                        g = lines.get(f"{k}.groupId", "org.openmrs.module")
                        found.setdefault(m.group(1), (g, f"{mid}-omod" if kind == "omod" else mid))
            elif name == "pom.xml":
                with open(path, encoding="utf-8") as f:
                    text = f.read()
                for d in re.findall(r"<dependency>(.*?)</dependency>", text, re.S):
                    v = re.search(r"<version>\$\{([^}]+)\}</version>", d)
                    g = re.search(r"<groupId>([^<]+)</groupId>", d)
                    a = re.search(r"<artifactId>([^<]+)</artifactId>", d)
                    if v and g and a and "$" not in g.group(1) + a.group(1):
                        found.setdefault(v.group(1), (g.group(1), a.group(1)))
    return found


def core_property(props, artifacts):
    """The property holding the core version: the one war.openmrs uses, else a conventional name."""
    return next((p for p, ga in artifacts.items() if ga == CORE), None) or \
        next((k for k in CORE_PROPS if k in props), None)


def pinned_versions(repo):
    """(groupId, artifactId) -> (property, version) pinned by a local distribution repo."""
    props, artifacts = read_properties(repo), find_artifacts(repo)
    core = core_property(props, artifacts)
    if core:
        artifacts.setdefault(core, CORE)
    return {ga: (p, props[p]) for p, ga in artifacts.items() if props.get(p)}


def in_use_since(repo, prop, version):
    """Date this repo's git history first pinned <prop>version</prop>, or None."""
    r = subprocess.run(["git", "-C", repo, "log", "--reverse", "--format=%cs", "-S", f"<{prop}>{version}</{prop}>"],
                       capture_output=True, text=True)
    lines = r.stdout.split() if r.returncode == 0 else []
    return lines[0] if lines else None


def github_repo_of(repo):
    """owner/name of a local clone's origin on GitHub, or None."""
    r = subprocess.run(["git", "-C", repo, "remote", "get-url", "origin"], capture_output=True, text=True)
    m = re.search(r"github\.com[/:]([^/]+)/([^/\s]+?)(?:\.git)?\s*$", r.stdout)
    return f"{m.group(1)}/{m.group(2)}" if m else None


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
    """(action, reasons) for one dependency, from the facts gathered in check_dependency."""
    cur, best, snap = d["current"], d["best_release"], d["snapshot"]
    behind = bool(best) and not cur.endswith("SNAPSHOT") and vkey(best) > vkey(cur)
    if snap and d.get("problem"):
        return f"CHECK {snap} BY HAND", [d["problem"]]
    if not snap or d.get("problem"):
        reasons = [d["problem"]] if d.get("problem") else []
        if cur.endswith("SNAPSHOT") and best:
            return f"PIN {best} OR FIND THE SNAPSHOT'S BRANCH", reasons
        return (f"UPGRADE to {best}" if behind else "UP TO DATE"), reasons
    commits = d["commits"]
    running = cur == snap
    if not commits:
        if running or cur.endswith("SNAPSHOT"):
            return f"PIN {d['since_release']}", [f"{snap} has nothing since {d['since_release']}"]
        return (f"UPGRADE to {best}" if behind else "UP TO DATE"), []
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
            return f"KEEP {snap}; WAIT TO RELEASE", blockers
        return f"RELEASE {snap}, THEN PIN THE RELEASE", facts
    proven = [o for o in d["others"] if o["ci"] == "success" and
              (days_between(o["since"], today) is None or days_between(o["since"], today) >= settle_days)]
    prefix = f"UPGRADE to {best} NOW; " if behind else ""
    if blockers:
        return prefix + f"WAIT on {snap}", blockers
    if proven:
        return prefix + f"RELEASE {snap}, THEN MOVE TO IT", facts + [f"running in {', '.join(o['name'] for o in proven)}"]
    return prefix + f"REVIEW {snap}: settled, but no distribution of ours runs it", facts


# ---------- network ----------

class Sources:
    def __init__(self, maven_repo=MAVEN_REPO, github_orgs=GITHUB_ORGS):
        self.maven_repo = maven_repo.rstrip("/")
        self.github_orgs = github_orgs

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
            for name in (f"openmrs-module-{mid}", mid):
                if self.gh_api(f"repos/{org}/{name}"):
                    return f"{org}/{name}"
        return None

    def best_compatible(self, g, a, releases, target, tries=8):
        """Newest of the last `tries` releases whose declared core is no newer than target."""
        for v in reversed(releases[-tries:]):
            core, java, gh, tag = self.requirements(g, a, v)
            if core_ok(core, target) is not False:
                return v, core, java, gh, tag
        return None, "?", "?", None, None

    def branch_pom(self, gh, branch):
        c = self.gh_api(f"repos/{gh}/contents/pom.xml?ref={branch}")
        return base64.b64decode(c["content"]).decode("utf-8", "replace") if c else None

    def snapshot_branches(self, gh):
        """[(branch, snapshot version, core it needs)] for master/main/N.x branches building a SNAPSHOT."""
        branches = [b["name"] for b in (self.gh_api(f"repos/{gh}/branches?per_page=100") or [])]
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

    def build_result(self, gh, ref):
        return ci_summary(self.gh_api(f"repos/{gh}/commits/{ref}/check-runs?per_page=100"),
                          self.gh_api(f"repos/{gh}/commits/{ref}/status"))


def pick_snapshot(branches, target):
    """The newest (branch, version, core) whose branch runs on the target core."""
    ok = [b for b in branches if core_ok(b[2], target) is not False]
    return max(ok, key=lambda b: vkey(b[1])) if ok else None


# ---------- per dependency ----------

def check_dependency(src, prop, g, a, cur, target, repo, others, today, settle_days):
    releases, snaps = src.versions(g, a)
    d = dict(prop=prop, artifact=f"{g}:{a}", current=cur, best_release=None, needs_core=None, java=None,
             repo=None, snapshot=None, snapshot_branch=None, snapshot_core=None, since_release=None,
             commits=[], build=None, advisory_failures=[], in_use_since=None, others=[], problem=None)
    if not releases and not snaps:
        d["problem"] = "not found in the Maven repository"
        d["action"], d["reasons"] = "CHECK BY HAND", [d["problem"]]
        return d

    if (g, a) == CORE:
        line = line_of(target)
        d["best_release"] = (on_line(releases, line) or [None])[-1]
        d["repo"] = CORE_REPO
        line_snaps = on_line(snaps, line)
        if line_snaps:
            d["snapshot"], d["snapshot_branch"] = line_snaps[-1], f"{line}.x"
    else:
        best, core, java, gh, tag = src.best_compatible(g, a, releases, target) if releases else (None, "?", "?", None, None)
        d.update(best_release=best, needs_core=core, java=java, repo=gh or src.guess_repo(a))
        if d["repo"]:
            pick = pick_snapshot(src.snapshot_branches(d["repo"]), target)
            if pick:
                d["snapshot_branch"], d["snapshot"], d["snapshot_core"] = pick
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
        else:
            d["problem"] = f"release tag for {since} not found" if since else "no earlier release to compare with"
        if cur == d["snapshot"]:
            d["in_use_since"] = in_use_since(repo, prop, cur)
        for o in others:
            pin = o["pins"].get((g, a))
            if pin and pin[1] == d["snapshot"]:
                d["others"].append(dict(name=o["name"], since=in_use_since(o["path"], pin[0], pin[1]), ci=o["ci"]))
    d["action"], d["reasons"] = recommend(d, today, settle_days)
    return d


def load_other(src, path):
    gh = github_repo_of(path)
    ci = "unknown"
    if gh:
        default = (src.gh_api(f"repos/{gh}") or {}).get("default_branch", "master")
        ci = src.build_result(gh, default)[0]
    return dict(name=gh or os.path.basename(os.path.abspath(path)), path=path, pins=pinned_versions(path), ci=ci)


# ---------- output ----------

def text_report(core_info, rows, today):
    out = [f"Core: {core_info['current']} (line {core_info['line']}); modules checked against core {core_info['target']}."]
    if core_info["newer_lines"]:
        lines = ", ".join(f"{k}.x (newest {v})" for k, v in core_info["newer_lines"].items())
        out.append(f"Newer core lines exist: {lines}. Moving to one is a separate decision (--core).")
    if core_info["others"]:
        out.append("Compared with: " + ", ".join(f"{o['name']} (build {o['ci']})" for o in core_info["others"]))
    out.append("")
    cols = ("prop", "current", "best", "snap", "commits", "quiet", "action")
    hdr = dict(prop="property", current="current", best="best release", snap="latest snapshot",
               commits="unreleased", quiet="last change", action="recommendation")
    table = []
    for d in rows:
        quiet = days_between(d["commits"][-1][0], today) if d["commits"] else None
        table.append(dict(prop=d["prop"], current=d["current"], best=d["best_release"] or "-",
                          snap=f"{d['snapshot']} ({d['snapshot_branch']})" if d["snapshot"] else "-",
                          commits=str(len(d["commits"])) if d["snapshot"] else "-",
                          quiet=f"{quiet}d ago" if quiet is not None else "-", action=d["action"]))
    width = {c: max(len(r[c]) for r in table + [hdr]) for c in cols}
    for r in [hdr] + table:
        out.append("  ".join(r[c].ljust(width[c]) for c in cols).rstrip())
    for d in rows:
        if not (d["commits"] or d["reasons"] or d["others"]):
            continue
        out += ["", f"### {d['prop']}  {d['current']}  ->  {d['action']}"]
        if d["repo"] and d["needs_core"]:
            out.append(f"  github.com/{d['repo']}  best release {d['best_release'] or '-'} (needs core {d['needs_core']}, java {d['java']})")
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
            out.append(f"  also in {o['name']} since {o['since'] or 'unknown'} (build {o['ci']})")
        if d["reasons"]:
            out.append(f"  why: {'; '.join(d['reasons'])}")
        out += [f"    {dt} {sha} {msg}" for dt, sha, msg in d["commits"]]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo", help="local clone of the distribution (or module) to check")
    ap.add_argument("--compare-with", default="", help="comma-separated local clones of other distributions")
    ap.add_argument("--core", help="evaluate against this core instead of the current line's newest (a new line is a deliberate decision)")
    ap.add_argument("--settle-days", type=int, default=14,
                    help="days a snapshot must go unchanged, and be in use, before it is recommended for release")
    ap.add_argument("--json", action="store_true", help="print one JSON document instead of the text report")
    ap.add_argument("--maven-repo", default=MAVEN_REPO)
    ap.add_argument("--github-orgs", default=",".join(GITHUB_ORGS))
    a = ap.parse_args()

    src = Sources(a.maven_repo, a.github_orgs.split(","))
    props = read_properties(a.repo)
    artifacts = find_artifacts(a.repo)
    core_prop = core_property(props, artifacts)
    if not core_prop or not props.get(core_prop):
        ap.error("no core version found in the repo; pass --core")
    current_core = props[core_prop]
    core_releases, _ = src.versions(*CORE)
    target = core_target(current_core, core_releases, a.core)
    artifacts.setdefault(core_prop, CORE)
    today = datetime.date.today()

    paths = [os.path.expanduser(p.strip()) for p in a.compare_with.split(",") if p.strip()]
    missing = [p for p in paths if not os.path.isdir(p)]
    if missing:
        ap.error(f"--compare-with: not a directory: {', '.join(missing)}")
    others = [load_other(src, p) for p in paths]
    work = [(p, g, art, props[p]) for p, (g, art) in sorted(artifacts.items()) if props.get(p)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(lambda w: check_dependency(src, *w, target, a.repo, others, today, a.settle_days), work))

    core_info = dict(current=current_core, line=line_of(current_core), target=target,
                     newer_lines=newer_core_lines(core_releases, current_core),
                     others=[dict(name=o["name"], ci=o["ci"]) for o in others])
    if a.json:
        print(json.dumps(dict(date=today.isoformat(), core=core_info, dependencies=rows), indent=2))
    else:
        print(text_report(core_info, rows, today))


if __name__ == "__main__":
    main()
