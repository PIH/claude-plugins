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
    def __init__(self, urls=None, gh=None, configs=None, zips=None):
        super().__init__()
        self.urls, self.gh, self.configs, self.zips = urls or {}, gh or {}, configs or {}, zips or {}

    def _zip_entry(self, url, name):
        return self.zips[(url, name)]

    def last_modified(self, url):
        return "2026-12-01" if any(u == url for u, _ in self.zips) else None

    def module_config(self, g, a, v):
        text = self.configs.get((dr.omod_artifact(a), v))
        return dr.parse_module_config(text) if text else None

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

    def test_newer_core_lines(self):
        rel = ["2.7.9", "2.8.10", "2.9.0", "2.9.1", "2.10.0", "3.0.0"]
        self.assertEqual(dr.newer_core_lines(rel, "2.8.11-SNAPSHOT"), {"2.9": "2.9.1", "2.10": "2.10.0", "3.0": "3.0.0"})
        self.assertEqual(dr.newer_core_lines(rel, "2.10"), {"3.0": "3.0.0"})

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


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


DISTRO = ("name=X\nversion=${project.version}\nwar.openmrs=${openMRSVersion}\nomod.idgen=${idgenVersion}\n"
          "omod.event=${eventVersion}\nomod.event.groupId=org.openmrs\n"
          "omod.serialization.xstream=0.3.0\nomod.serialization.xstream.type=omod\n"
          "omod.x=${project.parent.version}\n"
          "owa.pwa-ic3=${icVersion}\nowa.pwa-ic3.groupId=org.pih.openmrs\nowa.pwa-ic3.type=zip\n"
          "content.c=${project.parent.version}\n# omod.commented=${x}\nspa.core=next\nproperty.a=b\n")


class DistroTests(unittest.TestCase):
    """A Malawi-style repo: distro/pom.xml's parent is the root pom, which sets the versions."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        root = self.dir.name
        write(f"{root}/pom.xml", "<project><artifactId>x-emr</artifactId><version>9.4.0-SNAPSHOT</version>"
              "<properties><openMRSVersion>2.8.11-SNAPSHOT</openMRSVersion><idgenVersion>6.0.0</idgenVersion>"
              "<eventVersion>${eventRelease}</eventVersion><eventRelease>4.0.0</eventRelease>"
              "<icVersion>2.1.0</icVersion><testutilsVersion>1.8.0</testutilsVersion></properties>"
              "<dependencies><dependency><artifactId>testutils</artifactId><version>${testutilsVersion}</version>"
              "</dependency></dependencies></project>")
        write(f"{root}/api/pom.xml", "<project><dependencies><dependency><artifactId>idgen-api</artifactId>"
              "<version>${idgenVersion}</version></dependency></dependencies></project>")
        write(f"{root}/distro/pom.xml", "<project><parent><groupId>org.pih</groupId><artifactId>x-emr</artifactId>"
              "<version>9.4.0-SNAPSHOT</version></parent><artifactId>x-distro</artifactId></project>")
        write(f"{root}/distro/openmrs-distro.properties", DISTRO)
        write(f"{root}/distro/target/openmrs-distro.properties", "war.openmrs=1")

    def tearDown(self):
        self.dir.cleanup()

    def test_distro_entries_are_war_omods_and_owas(self):
        entries = dr.distro_entries(dr.parse_properties_file(DISTRO))
        self.assertEqual([(e["key"], e["g"], e["a"]) for e in entries], [
            ("war.openmrs", "org.openmrs.api", "openmrs-api"),
            ("omod.idgen", "org.openmrs.module", "idgen-omod"),
            ("omod.event", "org.openmrs", "event-omod"),
            ("omod.serialization.xstream", "org.openmrs.module", "serialization.xstream-omod"),
            ("omod.x", "org.openmrs.module", "x-omod"),
            ("owa.pwa-ic3", "org.pih.openmrs", "pwa-ic3")])

    def test_find_distro_file_skips_build_output(self):
        self.assertEqual(dr.find_distro_file(self.dir.name),
                         os.path.join(self.dir.name, "distro", "openmrs-distro.properties"))

    def test_resolve_entries_through_the_local_pom_chain(self):
        entries, unresolved, chain = dr.resolve_entries(FakeSources(), self.dir.name,
                                                        dr.find_distro_file(self.dir.name))
        self.assertEqual([lv["where"] for lv in chain], ["distro/pom.xml", "pom.xml"])
        got = {e["key"]: (e["version"], e["prop"], e["defined_in"], e["declared"]) for e in entries}
        self.assertEqual(got, {
            "war.openmrs": ("2.8.11-SNAPSHOT", "openMRSVersion", "pom.xml", True),
            "omod.idgen": ("6.0.0", "idgenVersion", "pom.xml", True),
            "omod.event": ("4.0.0", "eventVersion", "pom.xml", False),
            "omod.serialization.xstream": ("0.3.0", None, "distro/openmrs-distro.properties", False),
            "owa.pwa-ic3": ("2.1.0", "icVersion", "pom.xml", False)})
        self.assertEqual(unresolved, [])

    def test_remote_parent_sets_the_versions(self):
        """A pihemr-style repo: distro/pom.xml's parent is pihcore, published to Maven."""
        root = self.dir.name
        write(f"{root}/distro/pom.xml", "<project><parent><groupId>org.openmrs.module</groupId>"
              "<artifactId>pihcore</artifactId><version>2.2.0-SNAPSHOT</version><relativePath/></parent>"
              "<artifactId>pihemr-distro</artifactId><properties><pihcoreVersion>${project.parent.version}"
              "</pihcoreVersion></properties></project>")
        write(f"{root}/distro/openmrs-distro.properties",
              "war.openmrs=${openMRSVersion}\nomod.pihcore=${pihcoreVersion}\nomod.idgen=${idgenVersion}\n")
        src = FakeSources(urls={f"{REPO}/org/openmrs/module/pihcore/2.2.0-SNAPSHOT/pihcore-2.2.0-SNAPSHOT.pom":
                                "<project><artifactId>pihcore</artifactId><version>2.2.0-SNAPSHOT</version>"
                                "<scm><url>https://github.com/PIH/openmrs-module-pihcore</url></scm>"
                                "<properties><openMRSVersion>2.8.11-SNAPSHOT</openMRSVersion>"
                                "<idgenVersion>6.0.0</idgenVersion></properties>"
                                "<dependencies><dependency><version>${idgenVersion}</version></dependency>"
                                "</dependencies></project>"})
        entries, _, chain = dr.resolve_entries(src, root, f"{root}/distro/openmrs-distro.properties")
        self.assertEqual([(lv["where"], lv["local"], lv["gh"]) for lv in chain], [
            ("distro/pom.xml", True, None),
            ("org.openmrs.module:pihcore:2.2.0-SNAPSHOT", False, "PIH/openmrs-module-pihcore")])
        got = {e["key"]: (e["version"], e["prop"], e["defined_in"], e["declared"]) for e in entries}
        pihcore = "org.openmrs.module:pihcore:2.2.0-SNAPSHOT (github.com/PIH/openmrs-module-pihcore)"
        self.assertEqual(got, {"war.openmrs": ("2.8.11-SNAPSHOT", "openMRSVersion", pihcore, True),
                               "omod.pihcore": ("2.2.0-SNAPSHOT", "pihcoreVersion", "distro/pom.xml", True),
                               "omod.idgen": ("6.0.0", "idgenVersion", pihcore, True)})

    def test_remote_since_binary_searches_the_pom_history(self):
        gh = "PIH/openmrs-module-pihcore"
        dates = ["2026-12-05", "2026-11-20", "2026-11-12", "2026-11-01", "2026-10-01"]
        values = ["3.6.0-SNAPSHOT"] * 3 + ["3.5.1"] * 2
        api = {f"repos/{gh}/commits?path=pom.xml&per_page=100":
               [{"sha": f"s{i}", "commit": {"committer": {"date": f"{d}T00:00:00Z"}}} for i, d in enumerate(dates)]}
        for i, v in enumerate(values):
            api[f"repos/{gh}/contents/pom.xml?ref=s{i}"] = b64pom(f"<emrapiVersion>{v}</emrapiVersion>")
        src = FakeSources(gh=api)
        self.assertEqual(src.remote_since(gh, "pom.xml", "emrapiVersion", "3.6.0-SNAPSHOT"), "2026-11-12")
        self.assertIsNone(src.remote_since(gh, "pom.xml", "emrapiVersion", "9.9.9"))

    def test_published_distro_reads_its_properties_file(self):
        base = f"{REPO}/org/pih/openmrs/pihemr-distro"
        src = FakeSources(urls={f"{base}/maven-metadata.xml": metadata("3.7.0", "3.8.0-SNAPSHOT")},
                          zips={(f"{base}/3.8.0-SNAPSHOT/pihemr-distro-3.8.0-SNAPSHOT.jar", "openmrs-distro.properties"):
                                "war.openmrs=2.8.11-SNAPSHOT\nomod.emrapi=3.6.0-SNAPSHOT\n"})
        o = src.published_distro("org.pih.openmrs:pihemr-distro")
        self.assertEqual((o["name"], o["published"], o["ci"]), ("pihemr-distro 3.8.0-SNAPSHOT", "2026-12-01", "unknown"))
        self.assertEqual(o["pins"], {("war", "openmrs-core"): "2.8.11-SNAPSHOT", ("omod", "emrapi"): "3.6.0-SNAPSHOT"})
        self.assertIsNone(src.published_distro("org.pih.openmrs:missing-distro"))


def b64pom(text):
    return {"content": base64.b64encode(text.encode()).decode()}


class SourcesTests(unittest.TestCase):
    def test_best_compatible_skips_releases_that_need_a_newer_core(self):
        base = f"{REPO}/org/openmrs/module/x-omod"
        src = FakeSources(urls={
            f"{base}/3.0.0/x-omod-3.0.0.pom": pom("3.0.0"),
            f"{base}/2.5.0/x-omod-2.5.0.pom": pom("2.8.0", scm_repo="openmrs/openmrs-module-x", tag="2.5.0"),
        })
        best, core, _, _, gh, tag = src.best_compatible("org.openmrs.module", "x-omod", ["2.4.0", "2.5.0", "3.0.0"],
                                                        "2.8.11-SNAPSHOT")
        self.assertEqual((best, core, gh, tag), ("2.5.0", "2.8.0", "openmrs/openmrs-module-x", "2.5.0"))

    def test_best_compatible_needs_both_pom_and_config_xml_to_allow_the_core(self):
        base = f"{REPO}/org/openmrs/module/x-omod"
        src = FakeSources(urls={
            f"{base}/2.6.0/x-omod-2.6.0.pom": pom("2.9.0", scm_repo="o/x"),
            f"{base}/2.5.0/x-omod-2.5.0.pom": pom("2.8.0", scm_repo="o/x"),
            f"{base}/2.4.0/x-omod-2.4.0.pom": pom("2.7.0", scm_repo="o/x"),
        }, configs={("x-omod", "2.6.0"): config_xml("x", {}, core="1.9.9"),
                    ("x-omod", "2.5.0"): config_xml("x", {}, core="2.4.0 - 2.7.*"),
                    ("x-omod", "2.4.0"): config_xml("x", {}, core="1.11.3, 1.10.2 - 1.10.*")})
        rel = ["2.4.0", "2.5.0", "2.6.0"]
        self.assertEqual(src.best_compatible("org.openmrs.module", "x-omod", rel, "2.8.11-SNAPSHOT")[:3],
                         ("2.4.0", "2.7.0", "1.11.3, 1.10.2 - 1.10.*"))
        src.configs = {}
        self.assertEqual(src.best_compatible("org.openmrs.module", "x-omod", rel, "2.8.11")[:3], ("2.5.0", "2.8.0", None))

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
    def check(self, src, cur, others=(), target="2.8.11-SNAPSHOT", since=None, range=None, excluded=None):
        e = dict(key="omod.x", id="x", kind="omod", g="org.openmrs.module", a="x-omod", version=cur, prop="xVersion",
                 defined_in="pom.xml", declared=True, since=lambda: since, range=range, range_in="pom.xml",
                 excluded=excluded)
        return dr.check_dependency(src, e, target, "/nonexistent", list(others), TODAY, 14)

    def test_snapshot_on_maintenance_branch_others_run_it(self):
        src = module_sources([commit("2026-09-01", "a", "LUI-214: safeguard"), commit("2026-11-01", "b", "LUI-222")])
        others = [dict(name="pihemr-distro 3.8.0-SNAPSHOT", published="2026-12-01", ci="success",
                       pins={("omod", "x"): "2.3.0-SNAPSHOT"})]
        d = self.check(src, "2.1.0", others)
        self.assertEqual((d["best_release"], d["snapshot"], d["snapshot_branch"], d["since_release"]),
                         ("2.2.0", "2.3.0-SNAPSHOT", "2.x", "2.2.0"))
        self.assertEqual(d["advisory_failures"], ["OWASP Dependency Check"])
        self.assertEqual(d["others"], [dict(name="pihemr-distro 3.8.0-SNAPSHOT", since=None, published="2026-12-01",
                                            ci="success")])
        self.assertEqual(d["action"], "UPGRADE to 2.2.0 NOW; RELEASE 2.3.0-SNAPSHOT, THEN MOVE TO IT")

    def test_running_the_snapshot_with_nothing_unreleased_pins_the_release(self):
        d = self.check(module_sources([commit("2026-01-01", "c", "[maven-release-plugin] prepare")]), "2.3.0-SNAPSHOT")
        self.assertEqual(d["action"], "PIN 2.2.0")

    def test_report_shows_table_and_details(self):
        src = module_sources([commit("2026-11-30", "b", "LUI-222: portlets")], build="failure")
        d = self.check(src, "2.3.0-SNAPSHOT", since="2026-11-01")
        self.assertEqual(d["action"], "KEEP 2.3.0-SNAPSHOT; WAIT TO RELEASE")
        self.assertEqual(d["in_use_since"], "2026-11-01")
        d["declared"] = False
        info = dict(distro_file="distro/openmrs-distro.properties", defined_in=["pom.xml"], others=[], unresolved=[],
                    core=dict(current="2.8.11-SNAPSHOT", line="2.8", target="2.8.11-SNAPSHOT",
                              newer_lines={"2.9": "2.9.1"}))
        out = dr.text_report(info, [d], TODAY)
        self.assertIn("set by <xVersion> in pom.xml", out)
        self.assertIn("Not declared as a pom dependency (Maven vulnerability checks and the versions plugin won't see "
                      "them): omod.x", out)
        self.assertIn("Core: 2.8.11-SNAPSHOT, evaluated on the 2.8.x line; modules checked against its recommended "
                      "version, 2.8.11-SNAPSHOT.", out)
        self.assertIn("Newer core lines exist: 2.9.x (newest 2.9.1). Moving to one is a separate decision (--want openmrs-core=VERSION).", out)
        self.assertIn("2.3.0-SNAPSHOT (2.x)", out)
        self.assertIn("why: snapshot build is failure; last change 7 day(s) ago (< 14)", out)
        self.assertIn("2026-11-30 bbbbbbbb LUI-222: portlets", out)

    def core(self, current, want=None, last_change="2026-10-01"):
        api = f"{REPO}/org/openmrs/api/openmrs-api"
        ok = {"check_runs": [{"name": "build", "status": "completed", "conclusion": "success"}]}
        src = FakeSources(urls={f"{api}/maven-metadata.xml": metadata("2.8.9", "2.8.10", "2.8.11-SNAPSHOT", "2.9.0",
                                                                       "2.9.1-SNAPSHOT", "2.10.0-SNAPSHOT")},
                          gh={f"repos/{dr.CORE_REPO}/git/ref/tags/2.8.10": {"ref": "x"},
                              f"repos/{dr.CORE_REPO}/git/ref/tags/2.9.0": {"ref": "y"},
                              f"repos/{dr.CORE_REPO}/compare/2.8.10...2.8.x": {"commits": [
                                  commit(last_change, "a", "TRUNK-6842: fix")]},
                              f"repos/{dr.CORE_REPO}/compare/2.9.0...2.9.x": {"commits": [
                                  commit(last_change, "b", "TRUNK-6900: fix")]},
                              f"repos/{dr.CORE_REPO}/commits/2.8.x/check-runs?per_page=100": ok,
                              f"repos/{dr.CORE_REPO}/commits/2.9.x/check-runs?per_page=100": ok})
        e = dict(key="war.openmrs", id="openmrs-core", kind="war", g=dr.CORE[0], a=dr.CORE[1],
                 version=current, prop="openMRSVersion", defined_in="pom.xml", declared=True, since=None)
        return dr.check_dependency(src, e, None, "/nonexistent", [], TODAY, 14, want)

    def test_core_uses_the_line_snapshot(self):
        row = self.core("2.8.11-SNAPSHOT")
        self.assertEqual((row["best_release"], row["snapshot"], row["snapshot_branch"], row["since_release"]),
                         ("2.8.10", "2.8.11-SNAPSHOT", "2.8.x", "2.8.10"))
        self.assertEqual(row["action"], "RELEASE 2.8.11-SNAPSHOT, THEN PIN THE RELEASE")

    def test_core_behind_on_its_line_upgrades_and_waits_like_a_module(self):
        row = self.core("2.8.7", last_change="2026-12-04")
        self.assertEqual(row["action"], "UPGRADE to 2.8.10 NOW; WAIT on 2.8.11-SNAPSHOT")
        self.assertEqual(row["proposed"], "2.8.10")

    def test_core_on_a_settled_line_snapshot_others_run_is_released_then_adopted(self):
        row = self.core("2.8.7")
        self.assertEqual(row["action"], "UPGRADE to 2.8.10 NOW; REVIEW 2.8.11-SNAPSHOT: settled, but no distribution "
                                        "of ours runs it")
        self.assertEqual(row["proposed"], "2.8.10")

    def test_wanted_core_snapshot_replaces_the_recommendation_and_keeps_it_as_a_reason(self):
        row = self.core("2.8.7", want="2.8.11-SNAPSHOT", last_change="2026-12-04")
        self.assertEqual((row["action"], row["proposed"]), ("UPGRADE to 2.8.11-SNAPSHOT (requested)", "2.8.11-SNAPSHOT"))
        self.assertEqual(row["reasons"][:2], ["without the request: UPGRADE to 2.8.10 NOW; WAIT on 2.8.11-SNAPSHOT",
                                              "last change 3 day(s) ago (< 14)"])

    def test_wanted_core_on_another_line_evaluates_that_line(self):
        row = self.core("2.8.11-SNAPSHOT", want="2.9.0", last_change="2026-12-04")
        self.assertEqual((row["best_release"], row["snapshot"], row["snapshot_branch"]), ("2.9.0", "2.9.1-SNAPSHOT", "2.9.x"))
        self.assertEqual(row["action"], "UPGRADE to 2.9.0 (requested)")
        self.assertIn("without the request: UPGRADE to 2.9.0 NOW; WAIT on 2.9.1-SNAPSHOT", row["reasons"])

    def test_wanted_module_that_needs_a_newer_core_says_so(self):
        d = self.check(module_sources([]), "2.2.0")
        src = FakeSources(urls={f"{BASE}/3.0.0/x-omod-3.0.0.pom": pom("2.9.0")})
        d["action"], d["reasons"] = "UP TO DATE", []
        dr.apply_want(src, d, "3.0.0", "2.8.10")
        self.assertEqual(d["action"], "UPGRADE to 3.0.0 (requested)")
        self.assertIn("3.0.0 needs core 2.9.0; the core here is 2.8.10", d["reasons"])

    def test_master_is_evaluated_unless_it_needs_a_newer_core(self):
        branches = [("4.x", "4.4.0-SNAPSHOT", "2.8.0"), ("master", "5.0.0-SNAPSHOT", "2.8.0"), ("6.x", "6.1.0-SNAPSHOT", "2.8.0")]
        self.assertEqual(dr.pick_snapshot(branches, "2.8.10")[0], "master")
        newer_core = [("master", "5.0.0-SNAPSHOT", "3.0.0"), ("4.x", "4.4.0-SNAPSHOT", "2.8.0")]
        self.assertEqual(dr.pick_snapshot(newer_core, "2.8.10")[0], "4.x")

    def test_in_range(self):
        self.assertTrue(dr.in_range("2.8.11-SNAPSHOT", "[2.8.0,2.8.999)"))
        self.assertFalse(dr.in_range("2.9.0", "[2.8.0,2.8.999)"))
        self.assertTrue(dr.in_range("3.6.0", "[3.2,3.99999]"))
        self.assertFalse(dr.in_range("4.0.0-SNAPSHOT", "[3.2,3.99999]"))
        self.assertTrue(dr.in_range("3.2.0", "[3.2,)"))
        self.assertFalse(dr.in_range("3.2", "(3.2,)"))
        self.assertTrue(dr.in_range("1.5", "(,1.0],[1.2,2.0)"))
        self.assertFalse(dr.in_range("1.1", "(,1.0],[1.2,2.0)"))
        self.assertTrue(dr.in_range("1.0", "[1.0]"))
        self.assertTrue(dr.in_range("9.0", "1.0"))

    def test_versions_plugin_rules(self):
        text = """<plugin><groupId>org.codehaus.mojo</groupId><artifactId>versions-maven-plugin</artifactId>
            <configuration><excludeProperties>sdkVersion, fooVersion</excludeProperties><properties>
              <property><name>openMRSVersion</name><version>[2.8.0,2.8.999]</version></property>
              <property><name>webservicesRestVersion</name><version>[3.2,3.99999]</version></property>
            </properties></configuration></plugin>
            <plugin><artifactId>maven-compiler-plugin</artifactId><version>3.1</version></plugin>"""
        self.assertEqual(dr.versions_plugin_rules(text), ({"openMRSVersion": "[2.8.0,2.8.999]",
                                                           "webservicesRestVersion": "[3.2,3.99999]"},
                                                          {"sdkVersion", "fooVersion"}))
        self.assertEqual(dr.versions_plugin_rules("<project/>"), ({}, set()))

    def test_never_released_snapshot_is_checked_by_hand(self):
        d = dict(current="2.2.0-SNAPSHOT", best_release=None, snapshot=None, problem="no branch")
        self.assertEqual(dr.recommend(d, TODAY, 14)[:2], ("CHECK BY HAND", ["no branch", "never released"]))

    def test_snapshot_branches_reads_every_page(self):
        gh = "o/r"
        src = FakeSources(gh={f"repos/{gh}/branches?per_page=100": [{"name": f"b{i}"} for i in range(100)],
                              f"repos/{gh}/branches?per_page=100&page=2": [{"name": "master"}],
                              f"repos/{gh}/contents/pom.xml?ref=master": b64pom(pom("2.8.0", version="2.2.0-SNAPSHOT"))})
        self.assertEqual(src.snapshot_branches(gh), [("master", "2.2.0-SNAPSHOT", "2.8.0")])

    def test_versions_plugin_range_does_not_limit_the_recommendation_but_is_reported(self):
        src = module_sources([commit("2026-09-01", "a", "LUI-214")])
        src.urls[f"{BASE}/2.1.0/x-omod-2.1.0.pom"] = pom("2.7.0", scm_repo=GH, tag="2.1.0")
        d = self.check(src, "2.1.0", range="[2.0,2.1.999]")
        self.assertEqual((d["best_release"], d["proposed"]), ("2.2.0", "2.2.0"))
        self.assertEqual(dr.versions_plugin_findings([d]), [
            "<xVersion> is held to [2.0,2.1.999] in pom.xml, which excludes 2.2.0: widen or remove the range"])
        d = self.check(src, "2.1.0", range="[2.0,2.99]")
        self.assertEqual(dr.versions_plugin_findings([d]), [])

    def test_excluded_property_is_reported_not_obeyed(self):
        d = self.check(module_sources([]), "2.1.0", excluded="pom.xml")
        self.assertEqual(d["action"], "UPGRADE to 2.2.0")
        self.assertEqual(dr.versions_plugin_findings([d]), [
            "<xVersion> is excluded from the versions plugin in pom.xml: check that this is still intended"])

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
            self.assertEqual(dr.in_use_since(d, "<xVersion>1.1.0-SNAPSHOT</xVersion>"), "2026-03-01")
            self.assertIsNone(dr.in_use_since(d, "<xVersion>9.9.9-SNAPSHOT</xVersion>"))


def config_xml(id_, requires, package=None, core=None):
    reqs = "".join(f'<require_module version="{v}">\n  {p}\n</require_module>' if v else
                   f"<require_module>{p}</require_module>" for p, v in requires.items())
    return (f"<module><id>{id_}</id><package>{package or 'org.openmrs.module.' + id_}</package>"
            + (f"<require_version>{core}</require_version>" if core else "") +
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
        self.assertEqual(cfg, dict(id="coreapps", package="org.openmrs.module.coreapps", require_version=None,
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

    def test_omod_artifact(self):
        self.assertEqual([dr.omod_artifact(a) for a in ("x-omod", "x-api", "webservices.rest-omod-common")],
                         ["x-omod", "x-omod", "webservices.rest-omod"])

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

    def test_core_required_in_config_xml(self):
        versions = {"org.openmrs.module.a": ("aVersion", "1.0"), "org.openmrs.module.b": ("bVersion", "1.0")}
        configs = {("org.openmrs.module.a", "1.0"): dr.parse_module_config(config_xml("a", {}, core="2.9.0")),
                   ("org.openmrs.module.b", "1.0"): dr.parse_module_config(config_xml("b", {}, core="2.2.1"))}
        probs = dr.requirement_problems(versions, configs, "2.8.11-SNAPSHOT")
        self.assertEqual([(p["prop"], p["kind"], p["spec"]) for p in probs], [("aVersion", "core", "2.9.0")])
        out = "\n".join(dr.requirement_lines(dict(current=probs, proposed=[], unread=[])))
        self.assertIn("aVersion 1.0 requires core 2.9.0 in its config.xml; target is 2.8.11-SNAPSHOT", out)
        self.assertEqual(dr.requirement_problems(versions, configs), [])

    def test_check_requirements_compares_current_and_proposed_sets(self):
        class Src:
            configs = {("x-omod", "1.0.0"): config_xml("x", {"org.openmrs.module.y": "2.0.0"}),
                       ("x-omod", "2.0.0"): config_xml("x", {"org.openmrs.module.y": "3.0.0"}),
                       ("y-omod", "2.0.0"): config_xml("y", {}),
                       ("y-api", "2.0.0"): None}

            def module_config(self, g, a, v):
                text = self.configs.get((a, v))
                return dr.parse_module_config(text) if text else None
        rows = [dict(id="x", kind="omod", artifact="org.openmrs.module:x-omod", current="1.0.0", proposed="2.0.0",
                     best_release="2.0.0"),
                dict(id="y", kind="omod", artifact="org.openmrs.module:y-omod", current="2.0.0", proposed="2.0.0",
                     best_release="2.0.0"),
                dict(id="openmrs-core", kind="war", artifact=":".join(dr.CORE), current="2.8.10", proposed="2.8.10",
                     best_release="2.8.10"),
                dict(id="some-owa", kind="owa", artifact="org.pih:some-owa", current="1", proposed="1", best_release="1")]
        reqs = dr.check_requirements(Src(), rows)
        self.assertEqual(reqs["current"], [])
        self.assertEqual([(p["prop"], p["spec"], p["have"], p["kind"]) for p in reqs["proposed"]],
                         [("x", "3.0.0", "2.0.0", "too old")])
        self.assertEqual(reqs["unread"], [])
        out = "\n".join(dr.requirement_lines(reqs))
        self.assertIn("Current versions: all met", out)
        self.assertIn("x 2.0.0 needs y 3.0.0; has 2.0.0; no release that runs on this core meets it", out)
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


class ReconcileSrc:
    """Modules by (artifact, version): config.xml text and the pom's core (default 2.7.0)."""

    def __init__(self, configs, pom_core=None):
        self.configs, self.pom_core = configs, pom_core or {}

    def module_config(self, g, a, v):
        text = self.configs.get((a, v))
        return dr.parse_module_config(text) if text else None

    def requirements(self, g, a, v):
        return self.pom_core.get((a, v), "2.7.0"), "8", None, None

    def config_core(self, g, a, v):
        return (self.module_config(g, a, v) or {}).get("require_version")


def mod(id_, current, proposed, best=None, releases=(), action=None):
    return dict(id=id_, kind="omod", artifact=f"org.openmrs.module:{id_}-omod", current=current, proposed=proposed,
                best_release=best or proposed, releases=list(releases), reasons=[],
                action=action or (f"UPGRADE to {proposed}" if proposed != current else "UP TO DATE"))


def needs(**reqs):
    return {f"org.openmrs.module.{k}": v for k, v in reqs.items()}


class ReconcileTests(unittest.TestCase):
    def test_compatible_set_is_left_alone(self):
        src = ReconcileSrc({("x-omod", "2.0"): config_xml("x", needs(y="1.0")), ("y-omod", "1.0"): config_xml("y", {})})
        rows = [mod("x", "1.0", "2.0"), mod("y", "1.0", "1.0")]
        self.assertEqual(dr.reconcile(src, rows, "2.8.10"), [])
        self.assertEqual(rows[0]["action"], "UPGRADE to 2.0")

    def test_companion_upgrade_when_the_best_release_meets_it(self):
        src = ReconcileSrc({("x-omod", "2.0"): config_xml("x", needs(y="1.5")), ("y-omod", "1.0"): config_xml("y", {}),
                            ("y-omod", "1.5"): config_xml("y", {})})
        rows = [mod("x", "1.0", "2.0"), mod("y", "1.0", "1.0", best="1.5", action="KEEP 1.0")]
        changes = dr.reconcile(src, rows, "2.8.10")
        self.assertEqual((rows[1]["proposed"], rows[1]["action"]), ("1.5", "UPGRADE to 1.5 (needed by x 2.0)"))
        self.assertEqual(rows[0]["proposed"], "2.0")
        self.assertEqual(changes, ["y -> 1.5, needed by x 2.0"])

    def test_steps_back_to_the_newest_release_that_fits(self):
        src = ReconcileSrc({("x-omod", "4.0"): config_xml("x", needs(y="2.17")),
                            ("x-omod", "3.9"): config_xml("x", needs(y="2.17")),
                            ("x-omod", "3.6"): config_xml("x", needs(y="2.10")),
                            ("y-omod", "2.16"): config_xml("y", {})},
                           pom_core={("x-omod", "3.8"): "2.9.0"})
        rows = [mod("x", "3.4", "4.0", releases=["3.4", "3.6", "3.8", "3.9", "4.0"]), mod("y", "2.16", "2.16")]
        changes = dr.reconcile(src, rows, "2.8.10")
        self.assertEqual((rows[0]["proposed"], rows[0]["action"]), ("3.6", "UPGRADE to 3.6, NOT 4.0"))
        self.assertIn("x 4.0 needs y 2.17, and no release of it on this core meets that", rows[0]["reasons"])
        self.assertIn("was: UPGRADE to 4.0", rows[0]["reasons"])
        self.assertEqual(len(changes), 1)

    def test_holds_when_nothing_fits_including_a_missing_module(self):
        src = ReconcileSrc({("x-omod", "4.0"): config_xml("x", needs(reporting="1.25")),
                            ("x-omod", "3.4"): config_xml("x", {})})
        rows = [mod("x", "3.4", "4.0", releases=["3.4", "4.0"])]
        dr.reconcile(src, rows, "2.8.10")
        self.assertEqual((rows[0]["proposed"], rows[0]["action"]), ("3.4", "HOLD at 3.4"))
        self.assertIn("x 4.0 needs reporting 1.25, which the distribution lacks", rows[0]["reasons"])

    def test_a_problem_that_already_exists_does_not_hold_the_upgrade(self):
        src = ReconcileSrc({("x-omod", "4.0"): config_xml("x", needs(reporting="1.0")),
                            ("x-omod", "3.4"): config_xml("x", needs(reporting="1.0"))})
        rows = [mod("x", "3.4", "4.0", releases=["3.4", "4.0"])]
        self.assertEqual(dr.reconcile(src, rows, "2.8.10"), [])
        self.assertEqual(rows[0]["proposed"], "4.0")

    def test_core_required_by_config_xml_holds_the_upgrade(self):
        src = ReconcileSrc({("x-omod", "4.0"): config_xml("x", {}, core="2.9.0"), ("x-omod", "3.4"): config_xml("x", {})})
        rows = [mod("x", "3.4", "4.0", releases=["3.4", "4.0"])]
        dr.reconcile(src, rows, "2.8.10")
        self.assertEqual(rows[0]["action"], "HOLD at 3.4")
        self.assertIn("x 4.0 requires core 2.9.0", rows[0]["reasons"])

    def test_a_wanted_version_is_never_moved(self):
        src = ReconcileSrc({("x-omod", "4.0"): config_xml("x", needs(reporting="1.25")), ("x-omod", "3.4"): config_xml("x", {}),
                            ("z-omod", "2.0"): config_xml("z", needs(x="5.0")), ("z-omod", "1.0"): config_xml("z", {})})
        x = mod("x", "3.4", "4.0", releases=["3.4", "4.0"], action="UPGRADE to 4.0 (requested)")
        x["wanted"] = "4.0"
        z = mod("z", "1.0", "2.0", releases=["1.0", "2.0"])
        x["best_release"] = "5.0"
        changes = dr.reconcile(src, [x, z], "2.8.10")
        self.assertEqual((x["proposed"], x["action"]), ("4.0", "UPGRADE to 4.0 (requested)"))
        self.assertIn("x 4.0 needs reporting 1.25, which the distribution lacks (requested, so not changed)", changes)
        self.assertEqual(z["proposed"], "1.0")

    def test_holding_one_module_cascades_to_modules_that_needed_it(self):
        src = ReconcileSrc({("x-omod", "4.0"): config_xml("x", needs(reporting="1.0")), ("x-omod", "3.4"): config_xml("x", {}),
                            ("z-omod", "2.0"): config_xml("z", needs(x="4.0")), ("z-omod", "1.0"): config_xml("z", {})})
        rows = [mod("x", "3.4", "4.0", releases=["3.4", "4.0"]), mod("z", "1.0", "2.0", releases=["1.0", "2.0"])]
        changes = dr.reconcile(src, rows, "2.8.10")
        self.assertEqual([d["proposed"] for d in rows], ["3.4", "1.0"])
        self.assertEqual(len(changes), 2)

    def test_report_lists_the_adjustments(self):
        info = dict(distro_file="d", defined_in=["pom.xml"], others=[], unresolved=[], reconciled=["x 4.0 -> 3.6: why"],
                    core=dict(current="2.8.10", line="2.8", target="2.8.10", newer_lines={}))
        out = dr.text_report(info, [], TODAY)
        self.assertIn("## Adjusted so the recommended versions fit together\n  x 4.0 -> 3.6: why", out)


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
        class PomSources(dr.Sources):
            def fetch(self, url):
                return self.urls.get(url)
        src = PomSources(self.repo)
        src.urls = {
            f"{self.repo}{base}/s-omod/0.3.0/s-omod-0.3.0.pom":
                pom(parent=("org.openmrs.module", "s", "0.3.0")) + "<properties><bVersion>2.0</bVersion></properties>",
            f"{self.repo}{base}/s/0.3.0/s-0.3.0.pom": "<properties><cVersion>3.0</cVersion></properties>"}
        cfg = src.module_config("org.openmrs.module", "s-omod", "0.3.0")
        self.assertEqual(cfg["requires"], {"org.openmrs.module.b": "2.0", "org.openmrs.module.c": "3.0"})

    def test_missing_jar_is_none(self):
        RangeHandler.files = {}
        self.assertIsNone(dr.Sources(self.repo).module_config("org.openmrs.module", "z-omod", "1.0.0"))


if __name__ == "__main__":
    unittest.main()
