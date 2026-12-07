import base64
import datetime
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dependency_report as dr  # noqa: E402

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

    def test_core_line_releases_stays_on_target_minor(self):
        rel = ["2.7.9", "2.8.9", "2.8.10", "2.9.0", "3.0.0"]
        self.assertEqual(dr.core_line_releases(rel, "2.8.11-SNAPSHOT"), ["2.8.9", "2.8.10"])


class PomTests(unittest.TestCase):
    def test_pom_requirements_reads_core_java_scm_and_tag(self):
        core, java, gh, tag = dr.pom_requirements(pom("2.8.0", "8", "openmrs/openmrs-module-x", "1.2.0"))
        self.assertEqual((core, java, gh, tag), ("2.8.0", "8", "openmrs/openmrs-module-x", "1.2.0"))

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
        ]}
        msgs = [m for _, _, m in dr.substantive_commits(cmp)]
        self.assertEqual(msgs, ["RA-1: real fix", "MLW-1834: update the stored procedure workflow for the report"])

    def test_is_overdue_uses_the_oldest_commit(self):
        today = datetime.date(2026, 12, 7)
        commits = [("2026-11-30", "a", "x"), ("2026-08-01", "b", "y")]
        self.assertTrue(dr.is_overdue(commits, today, 90))
        self.assertFalse(dr.is_overdue(commits[:1], today, 90))
        self.assertFalse(dr.is_overdue([], today, 90))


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
                    "</properties></project>")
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

    def test_find_artifacts_maps_properties_to_coordinates(self):
        found = dr.find_artifacts(self.dir.name)
        self.assertEqual(found["openMRSVersion"], ("org.openmrs.api", "openmrs-api"))
        self.assertEqual(found["idgenVersion"], ("org.openmrs.module", "idgen-omod"))
        self.assertEqual(found["eventVersion"], ("org.openmrs", "event-omod"))
        self.assertEqual(found["icVersion"], ("org.pih.openmrs", "pwa-ic3"))
        self.assertEqual(found["testutilsVersion"], ("org.openmrs.contrib", "testutils"))
        self.assertNotIn("x", found)


class NetworkLogicTests(unittest.TestCase):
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

    def test_analyse_flags_major_upgrade_and_core_line(self):
        base = f"{REPO}/org/openmrs/module/x-omod"
        src = FakeSources(urls={
            f"{base}/maven-metadata.xml": metadata("1.0.0", "2.0.0", "2.1.0-SNAPSHOT"),
            f"{base}/2.0.0/x-omod-2.0.0.pom": pom("2.8.0", scm_repo="o/r"),
            f"{REPO}/org/openmrs/api/openmrs-api/maven-metadata.xml": metadata("2.8.10", "2.9.0", "3.0.0"),
        })
        row = dr.analyse(src, "xVersion", "org.openmrs.module", "x-omod", "1.0.0", "2.8.11-SNAPSHOT")
        self.assertEqual((row["best"], row["snap"], row["note"]), ("2.0.0", "2.1.0-SNAPSHOT", "major upgrade"))
        core = dr.analyse(src, "openMRSVersion", "org.openmrs.api", "openmrs-api", "2.8.11-SNAPSHOT",
                          "2.8.11-SNAPSHOT")
        self.assertEqual((core["best"], core["note"], core["gh"]), ("2.8.10", "SNAPSHOT", None))

    def _legacyui_sources(self, ci_conclusion="success"):
        gh = "openmrs/openmrs-module-x"
        branch_pom = pom("2.7.3", version="2.3.0-SNAPSHOT", parent=("org.openmrs.module", "parent", "9"))
        return gh, FakeSources(gh={
            f"repos/{gh}/branches?per_page=100": [{"name": "master"}, {"name": "2.x"}, {"name": "feature"}],
            f"repos/{gh}/contents/pom.xml?ref=master": {"content": base64.b64encode(
                pom(version="3.0.0-SNAPSHOT").encode()).decode()},
            f"repos/{gh}/contents/pom.xml?ref=2.x": {"content": base64.b64encode(branch_pom.encode()).decode()},
            f"repos/{gh}/git/ref/tags/2.2.0": {"ref": "refs/tags/2.2.0"},
            f"repos/{gh}/compare/2.2.0...2.x": {"commits": [
                commit("2026-09-01", "a", "LUI-214: safeguard"),
                commit("2026-11-17", "b", "LUI-222: portlets"),
            ]},
            f"repos/{gh}/commits/2x/check-runs?per_page=100": None,
            f"repos/{gh}/commits/2.x/check-runs?per_page=100": {"check_runs": [
                {"name": "build / Build with Java 8", "status": "completed", "conclusion": ci_conclusion},
                {"name": "owasp-dependency-check / OWASP Dependency Check", "status": "completed",
                 "conclusion": "failure"}]},
        })

    def test_unreleased_info_finds_snapshot_branch_ci_and_flags_overdue(self):
        gh, src = self._legacyui_sources()
        row = dict(prop="xVersion", cur="2.3.0-SNAPSHOT", gh=gh, tag=None, best="2.2.0", releases=["2.1.0", "2.2.0"])
        with tempfile.TemporaryDirectory() as not_a_repo:
            info = dr.unreleased_info(src, row, "2.8.11-SNAPSHOT", not_a_repo)
        self.assertEqual((info["branch"], info["since"], info["branch_core"], info["ci"]), ("2.x", "2.2.0", "2.7.3", "success"))
        self.assertEqual(info["advisory_failures"], ["owasp-dependency-check / OWASP Dependency Check"])
        out = "\n".join(dr.format_info(info, datetime.date(2026, 12, 7), 90, 14))
        self.assertIn("2.x vs 2.2.0: 2 unreleased commit(s); branch needs core 2.7.3; build success  OVERDUE", out)
        self.assertIn("advisory checks failing: owasp-dependency-check / OWASP Dependency Check", out)
        self.assertIn("in use here since unknown; release readiness: READY", out)
        self.assertIn("LUI-222: portlets", out)

    def test_unreleased_info_warns_when_snapshot_needs_newer_core(self):
        gh = "o/r"
        src = FakeSources(gh={
            f"repos/{gh}/branches?per_page=100": [{"name": "main"}],
            f"repos/{gh}/contents/pom.xml?ref=main": {"content": base64.b64encode(
                pom("3.0.0", version="5.0.0-SNAPSHOT").encode()).decode()},
            f"repos/{gh}/git/ref/tags/v4.0.0": {"ref": "x"},
            f"repos/{gh}/compare/v4.0.0...main": {"commits": []},
        })
        row = dict(prop="p", cur="5.0.0-SNAPSHOT", gh=gh, tag=None, best="4.0.0", releases=["4.0.0"])
        with tempfile.TemporaryDirectory() as d:
            info = dr.unreleased_info(src, row, "2.8.11", d)
        out = "\n".join(dr.format_info(info, datetime.date(2026, 12, 7), 90, 14))
        self.assertIn("WARNING: 5.0.0-SNAPSHOT on main needs core 3.0.0", out)
        self.assertIn("main vs v4.0.0: 0 unreleased commit(s)", out)
        self.assertIn("release readiness: NOTHING TO RELEASE", out)


class ReadinessTests(unittest.TestCase):
    today = datetime.date(2026, 12, 7)

    def info(self, **kw):
        base = dict(commits=[("2026-09-01", "a", "fix")], ci="success", core_ok=True, branch="2.x",
                    branch_core="2.7.3", in_use_since="2026-10-01")
        base.update(kw)
        return base

    def test_ready_when_settled_green_and_in_use(self):
        self.assertEqual(dr.readiness(self.info(), self.today, 14), ("READY", []))

    def test_not_ready_reasons(self):
        verdict, reasons = dr.readiness(self.info(commits=[("2026-12-01", "a", "fix")], ci="failure",
                                                  in_use_since="2026-12-05", core_ok=False), self.today, 14)
        self.assertEqual(verdict, "NOT READY")
        self.assertEqual(len(reasons), 4)
        self.assertTrue(any("build on 2.x is failure" in r for r in reasons))
        self.assertTrue(any("last change 6 day(s) ago" in r for r in reasons))
        self.assertTrue(any("in use here for 2 day(s)" in r for r in reasons))

    def test_nothing_to_release(self):
        self.assertEqual(dr.readiness(self.info(commits=[]), self.today, 14)[0], "NOTHING TO RELEASE")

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


if __name__ == "__main__":
    unittest.main()
