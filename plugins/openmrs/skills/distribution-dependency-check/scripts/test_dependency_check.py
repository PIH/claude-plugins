import base64
import datetime
import http.server
import io
import threading
import zipfile
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dependency_check as dr  # noqa: E402

REPO = dr.MAVEN_REPO


def pom(core=None, java="8", scm_repo=None, tag=None, version="1.0.0", parent=None):
    parts = ["<project>"]
    if parent:
        g, a, v = parent
        parts.append(f"<parent><groupId>{g}</groupId><artifactId>{a}</artifactId><version>{v}</version></parent>")
    parts.append(f"<artifactId>thing</artifactId><version>{version}</version><properties>")
    if core:
        parts.append(f"<openmrsPlatformVersion>{core}</openmrsPlatformVersion>")
    parts.append(f"<maven.compiler.target>{java}</maven.compiler.target></properties>")
    if scm_repo:
        parts.append(f"<scm><url>https://github.com/{scm_repo}/</url><tag>{tag or 'HEAD'}</tag></scm>")
    parts.append("</project>")
    return "".join(parts)


def metadata(*versions):
    return "<metadata><versioning><versions>" + "".join(f"<version>{v}</version>" for v in versions) + \
        "</versions></versioning></metadata>"


def commit(date, sha, msg, parents=1):
    return {"sha": sha * 8, "parents": [{}] * parents,
            "commit": {"message": msg, "committer": {"date": f"{date}T00:00:00Z"}}}


class FakeSources(dr.Sources):
    def __init__(self, urls=None, gh=None):
        super().__init__()
        self.urls, self.gh = urls or {}, gh or {}

    def fetch(self, url):
        return self.urls.get(url)

    def gh_api(self, path):
        return self.gh.get(path)


class VersionTests(unittest.TestCase):
    def test_split_versions_sorts_numerically_and_drops_prereleases(self):
        rel, snap = dr.split_versions(["2.10.0", "2.9.0", "2.11.0-RC1", "3.0.0-alpha", "2.12.0-SNAPSHOT",
                                       "2.2.0", "3.0.0-SNAPSHOT"])
        self.assertEqual(rel, ["2.2.0", "2.9.0", "2.10.0"])
        self.assertEqual(snap, ["2.12.0-SNAPSHOT", "3.0.0-SNAPSHOT"])

    def test_core_ok(self):
        self.assertTrue(dr.core_ok("2.8.0", "2.8.11-SNAPSHOT"))
        self.assertTrue(dr.core_ok("2.8.11", "2.8.11-SNAPSHOT"))
        self.assertFalse(dr.core_ok("3.0.0", "2.8.11-SNAPSHOT"))
        self.assertFalse(dr.core_ok("2.9.0", "2.8.11"))
        self.assertIsNone(dr.core_ok("?", "2.8.11"))

    def test_previous_release_is_newest_release_below_the_snapshot(self):
        self.assertEqual(dr.previous_release(["1.12.0", "1.13.0", "2.0.0"], "2.0.0-SNAPSHOT"), "1.13.0")
        self.assertEqual(dr.previous_release(["4.2.0", "4.3.0", "5.0.0"], "4.4.0-SNAPSHOT"), "4.3.0")
        self.assertIsNone(dr.previous_release([], "1.0.0-SNAPSHOT"))

    def test_core_target_stays_on_the_current_line(self):
        rel = ["2.7.9", "2.8.9", "2.8.10", "2.9.0", "3.0.0"]
        self.assertEqual(dr.core_target("2.8.7", rel), "2.8.10")
        self.assertEqual(dr.core_target("2.8.11-SNAPSHOT", rel), "2.8.11-SNAPSHOT")
        self.assertEqual(dr.core_target("2.10.0-SNAPSHOT", rel), "2.10.0-SNAPSHOT")
        self.assertEqual(dr.core_target("2.8.7", rel, explicit="2.9.0"), "2.9.0")

    def test_newer_core_lines(self):
        rel = ["2.7.9", "2.8.10", "2.9.0", "2.9.1", "2.10.0", "3.0.0"]
        self.assertEqual(dr.newer_core_lines(rel, "2.8.11-SNAPSHOT"), {"2.9": "2.9.1", "2.10": "2.10.0", "3.0": "3.0.0"})

    def test_pick_snapshot_takes_newest_that_runs_on_target(self):
        branches = [("master", "3.0.0-SNAPSHOT", "2.9.0"), ("2.x", "2.3.0-SNAPSHOT", "2.7.3"), ("1.x", "1.9.0-SNAPSHOT", "?")]
        self.assertEqual(dr.pick_snapshot(branches, "2.8.11-SNAPSHOT"), ("2.x", "2.3.0-SNAPSHOT", "2.7.3"))
        self.assertEqual(dr.pick_snapshot(branches, "2.9.0")[0], "master")
        self.assertIsNone(dr.pick_snapshot([("main", "5.0.0-SNAPSHOT", "3.0.0")], "2.8.11"))


class PomTests(unittest.TestCase):
    def test_pom_requirements_reads_core_java_scm_and_tag(self):
        core, java, gh, tag = dr.pom_requirements(pom("2.8.0", "8", "openmrs/openmrs-module-x", "1.2.0"))
        self.assertEqual((core, java, gh, tag), ("2.8.0", "8", "openmrs/openmrs-module-x", "1.2.0"))

    def test_pom_version_ignores_parent_and_dependency_versions(self):
        text = ("<project><parent><version>9</version></parent><dependencies><dependency><version>1.0</version>"
                "</dependency></dependencies><artifactId>x</artifactId><version>2.3.0-SNAPSHOT</version></project>")
        self.assertEqual(dr.pom_version(text), "2.3.0-SNAPSHOT")
        self.assertIsNone(dr.pom_version(None))

    def test_unresolved_core_and_head_tag_are_unknown(self):
        core, _, _, tag = dr.pom_requirements(pom("${parentCore}", scm_repo="a/b"))
        self.assertEqual(core, "?")
        self.assertIsNone(tag)


class CommitTests(unittest.TestCase):
    def test_substantive_commits_drop_merges_releases_ci_and_version_bots(self):
        cmp = {"commits": [
            commit("2026-01-01", "a", "RA-1: real fix"),
            commit("2026-01-02", "b", "Merge pull request #2", parents=2),
            commit("2026-01-03", "c", "[maven-release-plugin] prepare release 1.0.0"),
            commit("2026-01-04", "d", "automatic update of mvn version dependencies"),
            commit("2026-01-05", "e", "Migrate to Reusable GitHub Action (#3)"),
            commit("2026-01-06", "f", "(chore) created local 'SECURITY.md' from remote"),
            commit("2026-01-07", "g", "MLW-1834: update the stored procedure workflow for the report"),
            commit("2026-01-08", "h", "O3-5519: Add BOT_GH_TOKEN to build workflow secrets (#17)"),
            commit("2026-01-09", "i", "Separate OWASP dependency check into its own job (#18)"),
            commit("2026-01-10", "j", "Drop obsolete run_owasp_check input and unused secrets"),
            commit("2026-01-11", "k", "Remove the leftover .travis.yml"),
            commit("2026-01-11", "m", "Fix/o3 5519 add bot gh token to build workflow secrets (#14)"),
            commit("2026-01-12", "l", "(chore) Upgrade sass to 1.99 to fix OWASP dependency check failures (#78)"),
        ]}
        msgs = [m for _, _, m in dr.substantive_commits(cmp)]
        self.assertEqual(msgs, ["RA-1: real fix", "MLW-1834: update the stored procedure workflow for the report",
                                "(chore) Upgrade sass to 1.99 to fix OWASP dependency check failures (#78)"])

    def test_find_tag_tries_repo_name_without_prefix(self):
        src = FakeSources(gh={"repos/openmrs/openmrs-contrib-testutils/git/ref/tags/testutils-1.8.0": {"ref": "x"}})
        self.assertEqual(src.find_tag("openmrs/openmrs-contrib-testutils", "1.8.0"), "testutils-1.8.0")

    def test_substantive_commits_are_oldest_first(self):
        cmp = {"commits": [commit("2026-03-01", "b", "later"), commit("2026-01-01", "a", "earlier")]}
        self.assertEqual([m for _, _, m in dr.substantive_commits(cmp)], ["earlier", "later"])


class RepoScanTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        root = self.dir.name
        os.makedirs(os.path.join(root, "distro"))
        os.makedirs(os.path.join(root, "api", "target"))
        with open(os.path.join(root, "pom.xml"), "w") as f:
            f.write("<project><properties><openMRSVersion>2.8.11-SNAPSHOT</openMRSVersion>"
                    "<idgenVersion>6.0.0</idgenVersion><eventVersion>4.0.0</eventVersion>"
                    "<testutilsVersion>1.8.0</testutilsVersion></properties>"
                    "<dependencies><dependency><groupId>org.openmrs.contrib</groupId>"
                    "<artifactId>testutils</artifactId><version>${testutilsVersion}</version>"
                    "</dependency></dependencies></project>")
        with open(os.path.join(root, "distro", "pom.xml"), "w") as f:
            f.write("<project><properties><icVersion>2.1.0</icVersion><idgenVersion>1.0</idgenVersion>"
                    "</properties><dependencies><dependency><groupId>org.openmrs.module</groupId>"
                    "<artifactId>idgen-api</artifactId><version>${idgenVersion}</version></dependency>"
                    "</dependencies></project>")
        with open(os.path.join(root, "api", "target", "pom.xml"), "w") as f:
            f.write("<project><properties><ignored>1</ignored></properties></project>")
        with open(os.path.join(root, "distro", "openmrs-distro.properties"), "w") as f:
            f.write("war.openmrs=${openMRSVersion}\nomod.idgen=${idgenVersion}\n"
                    "omod.event=${eventVersion}\nomod.event.groupId=org.openmrs\n"
                    "omod.serialization.xstream.type=omod\n"
                    "owa.pwa-ic3=${icVersion}\nowa.pwa-ic3.groupId=org.pih.openmrs\nowa.pwa-ic3.type=zip\n"
                    "# omod.commented=${x}\nspa.core=next\n")

    def tearDown(self):
        self.dir.cleanup()

    def test_read_properties_prefers_root_and_skips_target(self):
        props = dr.read_properties(self.dir.name)
        self.assertEqual(props["idgenVersion"], "6.0.0")
        self.assertEqual(props["icVersion"], "2.1.0")
        self.assertNotIn("ignored", props)

    def test_pinned_versions(self):
        pins = dr.pinned_versions(self.dir.name)
        self.assertEqual(pins[dr.module_key(*dr.CORE)], ("openMRSVersion", "2.8.11-SNAPSHOT"))
        self.assertEqual(pins[("org.openmrs.module", "idgen")], ("idgenVersion", "6.0.0"))

    def test_find_artifacts_maps_properties_to_coordinates(self):
        found = dr.find_artifacts(self.dir.name)
        self.assertEqual(found["openMRSVersion"], ("org.openmrs.api", "openmrs-api"))
        self.assertEqual(found["idgenVersion"], ("org.openmrs.module", "idgen-omod"))  # distro file beats idgen-api
        self.assertEqual(found["eventVersion"], ("org.openmrs", "event-omod"))
        self.assertEqual(found["icVersion"], ("org.pih.openmrs", "pwa-ic3"))
        self.assertEqual(found["testutilsVersion"], ("org.openmrs.contrib", "testutils"))
        self.assertNotIn("x", found)


def b64pom(text):
    return {"content": base64.b64encode(text.encode()).decode()}


class SourcesTests(unittest.TestCase):
    def test_best_compatible_skips_releases_that_need_a_newer_core(self):
        base = f"{REPO}/org/openmrs/module/x-omod"
        src = FakeSources(urls={
            f"{base}/3.0.0/x-omod-3.0.0.pom": pom("3.0.0"),
            f"{base}/2.5.0/x-omod-2.5.0.pom": pom("2.8.0", scm_repo="openmrs/openmrs-module-x", tag="2.5.0"),
        })
        best, core, _, gh, tag = src.best_compatible("org.openmrs.module", "x-omod", ["2.4.0", "2.5.0", "3.0.0"],
                                                     "2.8.11-SNAPSHOT")
        self.assertEqual((best, core, gh, tag), ("2.5.0", "2.8.0", "openmrs/openmrs-module-x", "2.5.0"))

    def test_requirements_reads_core_from_parent_pom(self):
        g = f"{REPO}/org/openmrs/module"
        src = FakeSources(urls={
            f"{g}/x-omod/1.0.0/x-omod-1.0.0.pom": pom(parent=("org.openmrs.module", "x", "1.0.0")),
            f"{g}/x/1.0.0/x-1.0.0.pom": pom("2.7.0", scm_repo="openmrs/openmrs-module-x", tag="x-1.0.0"),
        })
        core, _, gh, tag = src.requirements("org.openmrs.module", "x-omod", "1.0.0")
        self.assertEqual((core, gh, tag), ("2.7.0", "openmrs/openmrs-module-x", "x-1.0.0"))

    def test_snapshot_branches_only_master_main_and_maintenance(self):
        gh = "o/r"
        src = FakeSources(gh={
            f"repos/{gh}/branches?per_page=100": [{"name": "master"}, {"name": "2.x"}, {"name": "feature"},
                                                  {"name": "1.x"}],
            f"repos/{gh}/contents/pom.xml?ref=master": b64pom(pom("2.9.0", version="3.0.0-SNAPSHOT")),
            f"repos/{gh}/contents/pom.xml?ref=2.x": b64pom(pom("2.7.3", version="2.3.0-SNAPSHOT")),
            f"repos/{gh}/contents/pom.xml?ref=1.x": b64pom(pom("2.0.0", version="1.9.0")),
            f"repos/{gh}/contents/pom.xml?ref=feature": b64pom(pom(version="9.0.0-SNAPSHOT")),
        })
        self.assertEqual(src.snapshot_branches(gh),
                         [("master", "3.0.0-SNAPSHOT", "2.9.0"), ("2.x", "2.3.0-SNAPSHOT", "2.7.3")])


GH = "openmrs/openmrs-module-x"
BASE = f"{REPO}/org/openmrs/module/x-omod"
TODAY = datetime.date(2026, 12, 7)


def module_sources(commits, build="success"):
    """x-omod: releases 2.1.0, 2.2.0 (core 2.7.0); 2.x builds 2.3.0-SNAPSHOT; master needs core 2.9.0."""
    return FakeSources(urls={
        f"{BASE}/maven-metadata.xml": metadata("2.1.0", "2.2.0", "2.3.0-SNAPSHOT", "3.0.0-SNAPSHOT"),
        f"{BASE}/2.2.0/x-omod-2.2.0.pom": pom("2.7.0", scm_repo=GH, tag="2.2.0"),
    }, gh={
        f"repos/{GH}/branches?per_page=100": [{"name": "master"}, {"name": "2.x"}],
        f"repos/{GH}/contents/pom.xml?ref=master": b64pom(pom("2.9.0", version="3.0.0-SNAPSHOT")),
        f"repos/{GH}/contents/pom.xml?ref=2.x": b64pom(pom("2.7.3", version="2.3.0-SNAPSHOT")),
        f"repos/{GH}/git/ref/tags/2.2.0": {"ref": "refs/tags/2.2.0"},
        f"repos/{GH}/compare/2.2.0...2.x": {"commits": commits},
        f"repos/{GH}/commits/2.x/check-runs?per_page=100": {"check_runs": [
            {"name": "build", "status": "completed", "conclusion": build},
            {"name": "OWASP Dependency Check", "status": "completed", "conclusion": "failure"}]},
    })


class CheckDependencyTests(unittest.TestCase):
    def check(self, src, cur, others=(), target="2.8.11-SNAPSHOT"):
        with tempfile.TemporaryDirectory() as not_a_repo:
            return dr.check_dependency(src, "xVersion", "org.openmrs.module", "x-omod", cur, target,
                                       not_a_repo, list(others), TODAY, 14)

    def test_snapshot_on_maintenance_branch_others_run_it(self):
        src = module_sources([commit("2026-09-01", "a", "LUI-214: safeguard"), commit("2026-11-01", "b", "LUI-222")])
        others = [dict(name="PIH/pihcore", path="/nonexistent", ci="success",
                       pins={("org.openmrs.module", "x"): ("xVersion", "2.3.0-SNAPSHOT")})]
        d = self.check(src, "2.1.0", others)
        self.assertEqual((d["best_release"], d["snapshot"], d["snapshot_branch"], d["since_release"]),
                         ("2.2.0", "2.3.0-SNAPSHOT", "2.x", "2.2.0"))
        self.assertEqual(d["advisory_failures"], ["OWASP Dependency Check"])
        self.assertEqual(d["others"], [dict(name="PIH/pihcore", since=None, ci="success")])
        self.assertEqual(d["action"], "UPGRADE to 2.2.0 NOW; RELEASE 2.3.0-SNAPSHOT, THEN MOVE TO IT")

    def test_running_the_snapshot_with_nothing_unreleased_pins_the_release(self):
        d = self.check(module_sources([commit("2026-01-01", "c", "[maven-release-plugin] prepare")]), "2.3.0-SNAPSHOT")
        self.assertEqual(d["action"], "PIN 2.2.0")

    def test_report_shows_table_and_details(self):
        src = module_sources([commit("2026-11-30", "b", "LUI-222: portlets")], build="failure")
        d = self.check(src, "2.3.0-SNAPSHOT")
        self.assertEqual(d["action"], "KEEP 2.3.0-SNAPSHOT; WAIT TO RELEASE")
        core = dict(current="2.8.11-SNAPSHOT", line="2.8", target="2.8.11-SNAPSHOT", newer_lines={"2.9": "2.9.1"},
                    others=[])
        out = dr.text_report(core, [d], TODAY)
        self.assertIn("Newer core lines exist: 2.9.x (newest 2.9.1). Moving to one is a separate decision (--core).", out)
        self.assertIn("2.3.0-SNAPSHOT (2.x)", out)
        self.assertIn("why: snapshot build is failure; last change 7 day(s) ago (< 14)", out)
        self.assertIn("2026-11-30 bbbbbbbb LUI-222: portlets", out)

    def test_core_uses_the_line_snapshot(self):
        api = f"{REPO}/org/openmrs/api/openmrs-api"
        src = FakeSources(urls={f"{api}/maven-metadata.xml": metadata("2.8.9", "2.8.10", "2.8.11-SNAPSHOT", "2.9.0",
                                                                       "2.10.0-SNAPSHOT")},
                          gh={f"repos/{dr.CORE_REPO}/git/ref/tags/2.8.10": {"ref": "x"},
                              f"repos/{dr.CORE_REPO}/compare/2.8.10...2.8.x": {"commits": [
                                  commit("2026-10-01", "a", "TRUNK-6842: fix")]},
                              f"repos/{dr.CORE_REPO}/commits/2.8.x/check-runs?per_page=100": {"check_runs": [
                                  {"name": "build", "status": "completed", "conclusion": "success"}]}})
        with tempfile.TemporaryDirectory() as d:
            row = dr.check_dependency(src, "openMRSVersion", *dr.CORE, "2.8.11-SNAPSHOT", "2.8.11-SNAPSHOT", d, [],
                                      TODAY, 14)
        self.assertEqual((row["best_release"], row["snapshot"], row["snapshot_branch"], row["since_release"]),
                         ("2.8.10", "2.8.11-SNAPSHOT", "2.8.x", "2.8.10"))
        self.assertEqual(row["action"], "RELEASE 2.8.11-SNAPSHOT, THEN PIN THE RELEASE")

    def test_missing_artifact(self):
        d = self.check(FakeSources(), "1.0.0")
        self.assertEqual(d["action"], "CHECK BY HAND")


class RecommendTests(unittest.TestCase):
    def dep(self, **kw):
        d = dict(current="2.2.0", best_release="2.2.0", snapshot="2.3.0-SNAPSHOT", since_release="2.2.0",
                 commits=[("2026-09-01", "a", "fix")], build="success", in_use_since=None, others=[], problem=None)
        d.update(kw)
        return d

    def act(self, **kw):
        return dr.recommend(self.dep(**kw), TODAY, 14)[0]

    def test_no_snapshot(self):
        self.assertEqual(self.act(snapshot=None), "UP TO DATE")
        self.assertEqual(self.act(snapshot=None, current="2.1.0"), "UPGRADE to 2.2.0")
        self.assertEqual(self.act(snapshot=None, current="2.3.0-SNAPSHOT"), "PIN 2.2.0 OR FIND THE SNAPSHOT'S BRANCH")

    def test_problem_with_snapshot(self):
        self.assertEqual(self.act(problem="release tag for 2.2.0 not found"), "CHECK 2.3.0-SNAPSHOT BY HAND")

    def test_nothing_unreleased(self):
        self.assertEqual(self.act(commits=[]), "UP TO DATE")
        self.assertEqual(self.act(commits=[], current="2.1.0"), "UPGRADE to 2.2.0")

    def test_running_snapshot(self):
        run = dict(current="2.3.0-SNAPSHOT")
        self.assertEqual(self.act(in_use_since="2026-10-01", **run), "RELEASE 2.3.0-SNAPSHOT, THEN PIN THE RELEASE")
        self.assertEqual(self.act(in_use_since="2026-12-01", **run), "KEEP 2.3.0-SNAPSHOT; WAIT TO RELEASE")
        self.assertEqual(self.act(build="failure", **run), "KEEP 2.3.0-SNAPSHOT; WAIT TO RELEASE")
        self.assertIn("here for 6 day(s) (< 14)", dr.recommend(self.dep(in_use_since="2026-12-01", **run), TODAY, 14)[1])

    def test_not_running_snapshot(self):
        proven = [dict(name="pihcore", since="2026-10-01", ci="success")]
        self.assertEqual(self.act(others=proven), "RELEASE 2.3.0-SNAPSHOT, THEN MOVE TO IT")
        self.assertEqual(self.act(), "REVIEW 2.3.0-SNAPSHOT: settled, but no distribution of ours runs it")
        self.assertEqual(self.act(others=[dict(proven[0], ci="failure")]),
                         "REVIEW 2.3.0-SNAPSHOT: settled, but no distribution of ours runs it")
        self.assertEqual(self.act(others=[dict(proven[0], since="2026-12-01")]),
                         "REVIEW 2.3.0-SNAPSHOT: settled, but no distribution of ours runs it")
        self.assertEqual(self.act(commits=[("2026-12-01", "a", "fix")], others=proven), "WAIT on 2.3.0-SNAPSHOT")


class GitAndCiTests(unittest.TestCase):

    def test_ci_summary_ignores_advisory_checks_for_the_build_result(self):
        runs = {"check_runs": [
            {"name": "build / Build with Java 8", "status": "completed", "conclusion": "success"},
            {"name": "build / Lint", "status": "completed", "conclusion": "skipped"},
            {"name": "owasp-dependency-check / OWASP Dependency Check", "status": "completed", "conclusion": "failure"},
            {"name": "Dependabot", "status": "completed", "conclusion": "failure"}]}
        self.assertEqual(dr.ci_summary(runs, None),
                         ("success", ["Dependabot", "owasp-dependency-check / OWASP Dependency Check"]))
        self.assertEqual(dr.ci_summary(runs, {"statuses": [{"context": "ci/bamboo", "state": "failure"}]})[0], "failure")
        self.assertEqual(dr.ci_summary({"check_runs": [{"name": "build", "status": "in_progress"}]}, None)[0], "pending")
        self.assertEqual(dr.ci_summary(None, {"statuses": []}), ("none", []))

    def test_in_use_since_reads_the_repo_history(self):
        with tempfile.TemporaryDirectory() as d:
            def git(*args, date):
                env = dict(os.environ, GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
                subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                               check=True, capture_output=True, env=env)
            subprocess.run(["git", "init", "-q", d], check=True)
            path = os.path.join(d, "pom.xml")
            for v, date in (("1.0.0", "2026-01-01T00:00:00"), ("1.1.0-SNAPSHOT", "2026-03-01T00:00:00")):
                with open(path, "w") as f:
                    f.write(f"<xVersion>{v}</xVersion>")
                git("add", "pom.xml", date=date)
                git("commit", "-q", "-m", v, date=date)
            self.assertEqual(dr.in_use_since(d, "xVersion", "1.1.0-SNAPSHOT"), "2026-03-01")
            self.assertIsNone(dr.in_use_since(d, "xVersion", "9.9.9-SNAPSHOT"))


def config_xml(id_, requires, package=None):
    reqs = "".join(f'<require_module version="{v}">\n  {p}\n</require_module>' if v else
                   f"<require_module>{p}</require_module>" for p, v in requires.items())
    return (f"<module><id>{id_}</id><package>{package or 'org.openmrs.module.' + id_}</package>"
            f"<require_modules>{reqs}</require_modules>"
            f'<aware_of_modules><aware_of_module version="1.0">org.openmrs.module.other</aware_of_module></aware_of_modules></module>')


def jar(**entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in entries.items():
            z.writestr(name.replace("_", "."), text)
    return buf.getvalue()


class RequirementTests(unittest.TestCase):
    def test_parse_module_config(self):
        cfg = dr.parse_module_config(config_xml("coreapps", {"org.openmrs.module.appframework": "2.17.0",
                                                             "org.openmrs.module.idgen": None}))
        self.assertEqual(cfg, dict(id="coreapps", package="org.openmrs.module.coreapps",
                                   requires={"org.openmrs.module.appframework": "2.17.0",
                                             "org.openmrs.module.idgen": None}))
        self.assertEqual(dr.parse_module_config("<module/>")["requires"], {})

    def test_version_matches_like_openmrs(self):
        m = dr.version_matches
        self.assertTrue(m("2.20.0", "2.17.0"))
        self.assertTrue(m("2.17.0", "2.17"))
        self.assertFalse(m("2.16.9", "2.17.0"))
        self.assertTrue(m("3.6.0", None))
        self.assertTrue(m("3.0.0-SNAPSHOT", "3.0.0"))
        self.assertTrue(m("1.10.2", "1.9 - 1.10.*"))
        self.assertFalse(m("1.11.0", "1.9 - 1.10.*"))
        self.assertTrue(m("2.4.1", "2.4.*"))
        self.assertFalse(m("2.5.0", "2.4.*"))
        self.assertTrue(m("2.0.1", "1.9.*, 2.0.0"))
        self.assertTrue(m("1.2.3", "1.0.0-SNAPSHOT - 1.9.0"))
        self.assertIsNone(m("3.6.0", "${webservicesRestVersion}"))

    def test_omod_artifact_and_module_key(self):
        self.assertEqual([dr.omod_artifact(a) for a in ("x-omod", "x-api", "webservices.rest-omod-common")],
                         ["x-omod", "x-omod", "webservices.rest-omod"])
        self.assertEqual(dr.module_key("g", "x-api"), dr.module_key("g", "x-omod"))

    def test_requirement_problems(self):
        versions = {"org.openmrs.module.coreapps": ("coreappsVersion", "4.0.0"),
                    "org.openmrs.module.appframework": ("appframeworkVersion", "2.16.0"),
                    "org.openmrs.module.uicommons": ("uicommonsVersion", "3.2.0")}
        configs = {("org.openmrs.module.coreapps", "4.0.0"): dr.parse_module_config(config_xml("coreapps", {
            "org.openmrs.module.appframework": "2.17.0", "org.openmrs.module.uicommons": "${x}",
            "org.openmrs.module.idgen": "4.6.0"}))}
        probs = dr.requirement_problems(versions, configs)
        self.assertEqual([(p["needs"], p["kind"], p["have"]) for p in probs], [
            ("org.openmrs.module.appframework", "too old", "2.16.0"),
            ("org.openmrs.module.idgen", "missing", None),
            ("org.openmrs.module.uicommons", "unknown", "3.2.0")])

    def test_check_requirements_compares_current_and_proposed_sets(self):
        class Src:
            configs = {("x-omod", "1.0.0"): config_xml("x", {"org.openmrs.module.y": "2.0.0"}),
                       ("x-omod", "2.0.0"): config_xml("x", {"org.openmrs.module.y": "3.0.0"}),
                       ("y-omod", "2.0.0"): config_xml("y", {}),
                       ("y-api", "2.0.0"): None}

            def module_config(self, g, a, v):
                text = self.configs.get((a, v))
                return dr.parse_module_config(text) if text else None
        rows = [dict(prop="xVersion", artifact="org.openmrs.module:x-omod", current="1.0.0", proposed="2.0.0",
                     best_release="2.0.0"),
                dict(prop="yVersion", artifact="org.openmrs.module:y-omod", current="2.0.0", proposed="2.0.0",
                     best_release="2.0.0"),
                dict(prop="openMRSVersion", artifact=":".join(dr.CORE), current="2.8.10", proposed="2.8.10",
                     best_release="2.8.10"),
                dict(prop="owaVersion", artifact="org.pih:some-owa", current="1", proposed="1", best_release="1")]
        reqs = dr.check_requirements(Src(), rows)
        self.assertEqual(reqs["current"], [])
        self.assertEqual([(p["prop"], p["spec"], p["have"], p["kind"]) for p in reqs["proposed"]],
                         [("xVersion", "3.0.0", "2.0.0", "too old")])
        self.assertEqual(reqs["unread"], [])
        out = "\n".join(dr.requirement_lines(reqs))
        self.assertIn("Current versions: all met", out)
        self.assertIn("xVersion 2.0.0 needs y 3.0.0; has 2.0.0; no release that runs on this core meets it", out)
        rows[1]["best_release"] = "3.1.0"
        reqs = dr.check_requirements(Src(), rows)
        self.assertIn("its best release 3.1.0 meets it", "\n".join(dr.requirement_lines(reqs)))

    def test_recommend_proposes_the_version_to_pin(self):
        base = dict(current="2.2.0", best_release="2.3.0", snapshot="2.4.0-SNAPSHOT", since_release="2.3.0",
                    commits=[("2026-09-01", "a", "fix")], build="success", in_use_since=None, problem=None,
                    others=[dict(name="pihcore", since="2026-10-01", ci="success")])
        self.assertEqual(dr.recommend(base, TODAY, 14)[2], "2.4.0-SNAPSHOT")
        self.assertEqual(dr.recommend(dict(base, others=[]), TODAY, 14)[2], "2.3.0")
        self.assertEqual(dr.recommend(dict(base, commits=[("2026-12-06", "a", "x")]), TODAY, 14)[2], "2.3.0")


class RangeHandler(http.server.BaseHTTPRequestHandler):
    files = {}

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        body = self.files.get(self.path)
        self.send_response(200 if body is not None else 404)
        self.send_header("Content-Length", str(len(body or b"")))
        self.end_headers()

    def do_GET(self):
        body = self.files.get(self.path)
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        lo, hi = (int(x) for x in self.headers["Range"].split("=")[1].split("-"))
        part = body[lo:hi + 1]
        self.send_response(206)
        self.send_header("Content-Length", str(len(part)))
        self.end_headers()
        self.wfile.write(part)


class ModuleConfigTests(unittest.TestCase):
    def setUp(self):
        self.server = http.server.HTTPServer(("127.0.0.1", 0), RangeHandler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.repo = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_reads_config_from_a_jar_by_range(self):
        filler = "x" * 200000
        RangeHandler.files = {"/org/openmrs/module/a-omod/1.0.0/a-omod-1.0.0.jar": jar(
            config_xml=config_xml("a", {"org.openmrs.module.b": "1.0"}), big_txt=filler)}
        cfg = dr.Sources(self.repo).module_config("org.openmrs.module", "a-api", "1.0.0")
        self.assertEqual(cfg["requires"], {"org.openmrs.module.b": "1.0"})

    def test_falls_back_to_omod_packaging_and_fills_placeholders_from_the_pom(self):
        RangeHandler.files = {"/org/openmrs/module/s-omod/0.3.0/s-omod-0.3.0.omod": jar(
            config_xml=config_xml("s", {"org.openmrs.module.b": "${bVersion}", "org.openmrs.module.c": "${cVersion}"}))}
        base = "/org/openmrs/module"
        src = FakeSources(urls={
            f"{self.repo}{base}/s-omod/0.3.0/s-omod-0.3.0.pom":
                pom(parent=("org.openmrs.module", "s", "0.3.0")) + "<properties><bVersion>2.0</bVersion></properties>",
            f"{self.repo}{base}/s/0.3.0/s-0.3.0.pom": "<properties><cVersion>3.0</cVersion></properties>"})
        src.maven_repo = self.repo
        cfg = src.module_config("org.openmrs.module", "s-omod", "0.3.0")
        self.assertEqual(cfg["requires"], {"org.openmrs.module.b": "2.0", "org.openmrs.module.c": "3.0"})

    def test_missing_jar_is_none(self):
        RangeHandler.files = {}
        self.assertIsNone(dr.Sources(self.repo).module_config("org.openmrs.module", "z-omod", "1.0.0"))


if __name__ == "__main__":
    unittest.main()
