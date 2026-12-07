#!/usr/bin/env python3
"""Report an OpenMRS distro's or module's dependency versions against what is published and unreleased.

Finds every ${property} that a repo uses as the version of a module, OWA, core or other artifact
(through openmrs-distro.properties and pom <dependency> blocks), and prints one row per property:

  current | best release (newest that declares core <= the target core) | latest snapshot |
  core and Java that release needs | note

Then, for each property on a SNAPSHOT (or every module, with --all-unreleased), it finds the
branch that publishes that SNAPSHOT and lists the commits on it since the previous release,
leaving out release, CI and automated version-update commits. A snapshot whose oldest such commit
is older than --overdue-days is marked OVERDUE.

Read-only: it fetches Maven metadata and poms over HTTPS and reads GitHub through the gh CLI.

Usage: python3 -I dependency_report.py <repo-dir> [--core 2.8.11-SNAPSHOT] [--all-unreleased]
           [--overdue-days 90] [--maven-repo URL] [--github-orgs openmrs,PIH,Bahmni]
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

# First lines of commits that are release, CI or automated maintenance, not unreleased work.
NOISE = re.compile(
    r"maven-release-plugin|\[maven-release|Setting new SNAPSHOT|^\[skip-ci\]|^Releasing|^Release \d|"
    r"Next development|SECURITY\.md|Bamboo|dependabot|^Bump |GitHub Actions?\b|reusable workflow|"
    r"release version inputs|README.*badge|badge.*README|update of mvn version|update modules versions",
    re.I)

CORE_PROPS = ("openmrsPlatformVersion", "openMRSVersion", "openmrsVersion", "openmrs.version",
              "openmrsCoreVersion")
JAVA_PROPS = ("maven.compiler.release", "maven.compiler.target", "javaCompilerVersion", "java.version")
SKIP_DIRS = ("/target", "/node_modules", "/.git")


# ---------- pure helpers ----------

def vkey(v):
    """Sort key for Maven versions. Number segments compare numerically; qualifiers sort after numbers."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"[.\-]", v)]


def base_version(v):
    """2.8.11-SNAPSHOT -> [2, 8, 11]; None if v doesn't start with a number."""
    m = re.match(r"(\d+(?:\.\d+)*)", v or "")
    return [int(x) for x in m.group(1).split(".")] if m else None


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


def core_line_releases(releases, target):
    """Core releases on the target's major.minor line, e.g. 2.8.x for 2.8.11-SNAPSHOT."""
    mm = (base_version(target) or [])[:2]
    return [r for r in releases if (base_version(r) or [])[:2] == mm]


def pom_props(text):
    out = {}
    for m in re.finditer(r"<([A-Za-z0-9_.\-]+)>([^<]*)</\1>", text):
        out.setdefault(m.group(1), m.group(2).strip())
    return out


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


def substantive_commits(compare):
    """Non-merge, non-noise commits from a GitHub compare response, as (date, sha, first line)."""
    out = []
    for c in (compare or {}).get("commits", []):
        if len(c.get("parents", [])) > 1:
            continue
        msg = c["commit"]["message"].splitlines()[0]
        if NOISE.search(msg):
            continue
        out.append((c["commit"]["committer"]["date"][:10], c["sha"][:8], msg))
    return out


def is_overdue(commits, today, days):
    """True if the oldest substantive unreleased commit is more than `days` old."""
    if not commits:
        return False
    oldest = min(datetime.date.fromisoformat(d) for d, _, _ in commits)
    return (today - oldest).days > days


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
                        found[m.group(1)] = ("org.openmrs.api", "openmrs-api")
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

    def snapshot_branch(self, gh, snapshot):
        """(branch, its pom) for the master/main/N.x branch whose pom version is `snapshot`."""
        branches = [b["name"] for b in (self.gh_api(f"repos/{gh}/branches?per_page=100") or [])]
        for b in [b for b in branches if b in ("master", "main") or re.fullmatch(r"\d+(\.\d+)?\.x", b)]:
            pom = self.branch_pom(gh, b)
            if not pom:
                continue
            own = re.sub(r"<parent>.*?</parent>", "", pom, flags=re.S)
            m = re.search(r"<artifactId>[^<]+</artifactId>\s*(?:<[^>]+>[^<]*</[^>]+>\s*)*?<version>([^<]+)</version>", own)
            if m and m.group(1) == snapshot:
                return b, pom
        return None, None

    def find_tag(self, gh, version, hint=None):
        short = gh.split("/")[1].replace("openmrs-module-", "")
        for t in [hint, version, f"v{version}", f"{short}-{version}"]:
            if t and self.gh_api(f"repos/{gh}/git/ref/tags/{t}"):
                return t
        return None


# ---------- report ----------

def analyse(src, prop, g, a, cur, target):
    releases, snaps = src.versions(g, a)
    if not releases and not snaps:
        return dict(prop=prop, cur=cur, best="-", snap="-", core="-", java="-", note=f"not found: {g}:{a}",
                    gh=None, tag=None, releases=[])
    if a == "openmrs-api":
        line = core_line_releases(releases, target)
        best, core, java, gh, tag = (line[-1] if line else None), "-", "-", None, None
    else:
        best, core, java, gh, tag = src.best_compatible(g, a, releases, target) if releases else (None, "?", "?", None, None)
    note = ""
    if cur.endswith("SNAPSHOT"):
        note = "SNAPSHOT"
    elif best and vkey(best) > vkey(cur):
        note = "major upgrade" if best.split(".")[0] != cur.split(".")[0] else "upgrade"
    if a == "openmrs-api":
        gh = None
    return dict(prop=prop, cur=cur, best=best or "-", snap=snaps[-1] if snaps else "-", core=core, java=java,
                note=note, gh=gh, tag=tag, releases=releases)


def unreleased_section(src, row, target, overdue_days, today):
    cur, gh = row["cur"], row["gh"]
    lines = [f"### {row['prop']}  {cur}  (github.com/{gh})"]
    if cur.endswith("SNAPSHOT"):
        branch, pom = src.snapshot_branch(gh, cur)
        if not branch:
            return lines + [f"  no master/main/N.x branch has version {cur}"]
        since = previous_release(row["releases"], cur)
        snap_core = pom_requirements(pom)[0] if pom else "?"
        if core_ok(snap_core, target) is False:
            lines.append(f"  WARNING: {cur} on {branch} needs core {snap_core}, newer than {target}")
    else:
        branch = (src.gh_api(f"repos/{gh}") or {}).get("default_branch", "master")
        since, snap_core = cur, None
    if not since:
        return lines + ["  no earlier release to compare with"]
    tag = src.find_tag(gh, since, row.get("tag") if since == row["best"] else None)
    if not tag:
        return lines + [f"  release tag for {since} not found"]
    commits = substantive_commits(src.gh_api(f"repos/{gh}/compare/{tag}...{branch}"))
    flag = "  OVERDUE" if is_overdue(commits, today, overdue_days) else ""
    core_note = f"; branch needs core {snap_core}" if snap_core else ""
    lines.append(f"  {branch} vs {tag}: {len(commits)} unreleased commit(s){core_note}{flag}")
    lines += [f"    {d} {s} {m}" for d, s, m in commits]
    return lines


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo")
    ap.add_argument("--core", help="target core version; default: the repo's openMRSVersion/openmrsPlatformVersion")
    ap.add_argument("--all-unreleased", action="store_true",
                    help="also list unreleased commits for modules pinned to a release")
    ap.add_argument("--overdue-days", type=int, default=90)
    ap.add_argument("--maven-repo", default=MAVEN_REPO)
    ap.add_argument("--github-orgs", default=",".join(GITHUB_ORGS))
    a = ap.parse_args()

    src = Sources(a.maven_repo, a.github_orgs.split(","))
    props = read_properties(a.repo)
    target = a.core or next((props[k] for k in CORE_PROPS if k in props), None)
    if not target:
        ap.error("no core version property found; pass --core")
    work = [(p, g, art, props[p]) for p, (g, art) in sorted(find_artifacts(a.repo).items()) if props.get(p)]

    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(lambda w: analyse(src, *w, target), work))

    cols = ("prop", "cur", "best", "snap", "core", "java", "note")
    hdr = dict(prop="property", cur="current", best=f"best release (core<={target})", snap="latest snapshot",
               core="needs core", java="java", note="note")
    width = {c: max(len(str(r[c])) for r in rows + [hdr]) for c in cols}
    for r in [hdr] + rows:
        print("  ".join(str(r[c]).ljust(width[c]) for c in cols).rstrip())

    today = datetime.date.today()
    todo = [r for r in rows if r["gh"] and r["releases"] and (r["cur"].endswith("SNAPSHOT") or a.all_unreleased)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        sections = list(pool.map(lambda r: unreleased_section(src, r, target, a.overdue_days, today), todo))
    for s in sections:
        print()
        print("\n".join(s))


if __name__ == "__main__":
    main()
