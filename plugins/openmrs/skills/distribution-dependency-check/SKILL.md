---
name: distribution-dependency-check
description: Use when checking or updating the dependency versions of an OpenMRS distribution (a repo with an openmrs-distro.properties: a PIH xxx-emr, pihemr, rwandaemr, the reference application), including versions a distribution inherits from a parent module such as pihcore. This covers bringing modules and OWAs up to date on the current core, moving to a newer openmrs-core release or SNAPSHOT, testing such a change (building the image, restoring a seed, backup or dump, running e2e or smoke tests), and deciding which SNAPSHOT dependencies, pinned or not, should be released and then adopted.
---

# Distribution dependency check

## Overview

For one distribution, look at **every dependency's newest compatible release and newest compatible SNAPSHOT**, and decide for each: upgrade to the release, release the snapshot (then pin or move to it), wait, or leave it. A script gathers the facts. This skill covers the judgement calls, the change, and the testing.

**Every check ends with release recommendations**, even a routine refresh or a core upgrade where the user asked only for upgrades: which SNAPSHOTs (ours or ones we could adopt) should be released, which should wait, and why. Snapshots that work tend to be forgotten rather than released, so an update is the moment to list them. Say this in your plan too.

**Core stays on its current maintenance line** (e.g. 2.8.x): the newest release on that line, or the line's SNAPSHOT when the distribution already pins it or the user asks for it. Moving to a newer line (2.8.x → 2.9.x, a new semver minor) is a separate decision: do it only when the user asks. The report lists newer lines so you can mention them.

## What a distribution contains

- **Contents:** the distribution's `openmrs-distro.properties` (`war.openmrs`, `omod.*`, `owa.*`) is the definitive list. The published distribution artifact carries the same file, with the versions filled in.
- **Versions:** the file's `${...}` values come from pom properties: the distribution's own poms, or a parent such as pihcore for the pihemr family. **Change a version where its property is set.** For pihemr that is pihcore, not pihemr.
- **pom dependencies** on the same properties exist so that Maven tooling (the OWASP vulnerability check, the versions plugin) sees each module. They don't define what's in the distribution. The report lists distro entries that no pom declares as a dependency, because that tooling misses them. When you add a module, add both the distro entry and the dependency.

## The report

```
python3 -I <skill dir>/scripts/dependency_check.py <distro repo> [--compare-with <groupId:artifactId[:version]>,...]
        [--want <id>=<version> ...] [--settle-days 14] [--json]
```

- **Before running:**
  - Pull the distribution's repo. A parent outside the repo (e.g. pihcore) is read from Maven at the version the distribution's pom names.
  - `--compare-with` takes our other **published** distributions, e.g. `org.pih.openmrs:pihemr-distro,org.pih.openmrs:pihmalawi-distro`. Their newest published version is read unless you give one.
  - The script needs `gh` logged in, and takes about a minute.
- **Core** is an entry like any other: its best release and SNAPSHOT come from its current maintenance line (e.g. releases and the SNAPSHOT of 2.8.x), and it gets the same recommendations. The version recommended for core is the one the modules are checked against.
- **versions-maven-plugin configuration** (`<property>` ranges and `<excludeProperties>` in any pom of the chain) is not trusted, since it is not reliably kept up to date. The recommendations ignore it. The section "versions-maven-plugin configuration to update" lists each range that excludes a recommended version or best release, and each excluded property, with the pom to change. Include those changes in the plan.
- **`--want <id>=<version>`** (repeatable) takes a version the user says they need, for core or any entry, e.g. `--want openmrs-core=2.8.11-SNAPSHOT --want emrapi=3.6.0-SNAPSHOT`. `<id>` is the entry's id (`openmrs-core`, `emrapi`) or key (`omod.emrapi`). **Whenever the user names a version they need, pass it**, even one the report would not recommend (an unreleased SNAPSHOT with features they need, a release on another core line).
  - The row says "UPGRADE to X (requested)", and its reasons keep what the report would have recommended without the request ("without the request: …"). Carry that into the release recommendations: a wanted SNAPSHOT still needs releasing.
  - A wanted core is what the modules are checked against. A wanted core on another line moves core to that line; nothing else does.
  - The adjusting step never moves a wanted version. It brings other modules up to meet it where a release does, and lists what is still unmet "(requested, so not changed)": tell the user.
- **Table:** one row per distro entry, core included. Each row shows:
  - the current version and the best release (for a module, the newest whose pom core and whose `config.xml` `<require_version>` both allow the recommended core)
  - the latest SNAPSHOT and its branch. For a module that is master/main, unless master needs a newer core; then the newest N.x branch that runs on it. For core, its maintenance branch.
  - the unreleased commits on that SNAPSHOT (release, CI and bot commits filtered out), and how long since the last one
  - the recommendation
- **Details per dependency that has unreleased work:**
  - the commits, and the build result on the branch head
  - advisory checks that fail (OWASP, Dependabot, Sonar), listed beside the build but not counted against it
  - where the version is set (`set by <property> in <pom>`)
  - since when this distribution has pinned the SNAPSHOT: from the git history of the pom that sets it, or from GitHub's history when that pom is a parent like pihcore
  - which `--compare-with` distributions contain that SNAPSHOT, when they were published, and whether their own build is green
- **Not declared as a pom dependency:** distro entries Maven tooling can't see.
- **Adjusted so the recommended versions fit together:** recommendations start one module at a time; then any upgrade that would break a `config.xml` requirement in the recommended set is fixed. Either the required module's best release comes along as a companion upgrade ("UPGRADE to X (needed by …)"), or the module steps back to the newest release that fits ("UPGRADE to X, NOT Y") or stays where it is ("HOLD at X"), with the reason. A problem the current version already has never holds an upgrade back.
- **Module requirements:** each omod's `require_version` (core) and `require_modules`, from the `config.xml` in its published jar. Both are checked twice: against the versions pinned now (on the current core), and against the versions after the recommendations (on the recommended core). A snapshot to be released and moved to stands in for its release. Problems are:
  - **requires core:** the module's `config.xml` doesn't allow the core
  - **too old:** a required module is pinned below the version asked for
  - **missing:** a required module isn't in the distribution
  - **can't compare:** the module was published with an unresolved `${...}` placeholder. This is a defect in that module, not in the distribution
- **`--json`** prints the same data as one document. Requirements are under `requirements.current` and `requirements.proposed`.

## Recommendations

| Report says | Meaning | What to do |
|---|---|---|
| UP TO DATE | On the best release; the SNAPSHOT adds nothing | Nothing |
| UPGRADE to X | A newer compatible release exists | Upgrade (see Choosing a version) |
| PIN X | We pin a SNAPSHOT identical to release X | Pin X |
| RELEASE S, THEN PIN THE RELEASE | We run S; it's settled, green, and has been here ≥ settle days | Recommend the release, then pin it |
| KEEP S; WAIT TO RELEASE | We run S, but it changed recently, its build fails, or it arrived recently | Keep it; re-check later |
| RELEASE S, THEN MOVE TO IT | We don't run S; it's settled and green, and another distribution with a green build has run it ≥ settle days | Recommend the release, then upgrade to it |
| REVIEW S: settled, but no distribution of ours runs it | Nothing proves S in use | Read the commits. Recommend a release when they matter to us, and say it's untested by us |
| WAIT on S | S changed recently or its build fails | Upgrade to the best release meanwhile if the row says so; re-check later |
| UPGRADE to X (needed by M V) | A companion upgrade another recommended upgrade requires | Upgrade both in the same change |
| UPGRADE to X, NOT Y / HOLD at X | Y would break a module requirement no release on this core fixes | Take X; say what Y needs. Y waits for that release or a core move |
| UPGRADE / MOVE to X (requested), KEEP X (requested) | The user asked for X (`--want`) | Take X. Report the "without the request" reason, and any requirement it leaves unmet |
| CHECK … BY HAND | Missing tag, repo or artifact | Look it up yourself |

**Before recommending any release, check the evidence:**
- **Tested:** a consuming distribution's acceptance tests (its e2e or smoke workflow) passed on a build made after the snapshot's last commit. Without that, "settled" only means nobody changed it.
- **Companion fixes:** a SNAPSHOT commit that cites a core ticket the distribution is moving to (e.g. TRUNK-NNNN in a legacyui commit) means the core upgrade needs that module released. Raise its priority.
- **Major versions in progress** (2.0.0-SNAPSHOT, a platform or Java bump) or a large change set: add a short review of the changes and of the consumers they affect.
- **Who releases:** say who can release each module: PIH for PIH repos, the OpenMRS community, or Bahmni (only Bahmni can release its modules).

## Updating the distribution

Whenever you state a plan, including when you are blocked and waiting on the user, it has these five parts, in order:
1. **Core:** the report's recommendation for core, which stays on its current line.
2. **Versions:** each module's newest release that runs on that core, with major upgrades checked against the repo.
3. **Tests:** the repo's acceptance tests, run as its CI does, on the upgrade path and a fresh install. These are required before anything is pushed.
4. **Release recommendations:** which SNAPSHOTs should be released and which should wait. You recommend these; you never cut a release.
5. **Push:** a feature branch only, after the tests pass, and only if the user asked for it.

1. **Core:** the report's recommendation for it, on its current line, unless the user named a version (`--want openmrs-core=…`). PIH examples: the pihemr family (pihemr, zl, ces, lesotho, pihsl, pihliberia) inherits versions from pihcore's `pom.xml`, so changes go in pihcore. pihmalawi-emr and rwandaemr set their own.
2. **Pick versions** using the table below. Check each release's Java against the repo's compiler target and the Java in the core image.
3. **Major upgrades** (the first number changes):
   - Read the changes between the release tags: `git log --no-merges <old>..<new>`, or `gh api repos/<o>/<r>/compare/<old>...<new>`.
   - Grep the repo for every class, endpoint, page, global property or config key that was removed or renamed. Look for `BREAKING`, `Remove`, `Upgrade to Platform`.
4. **Core changes:**
   - Run `git log --no-merges <current>..origin/<N.N.x>` in openmrs-core.
   - Flag privilege tightening, password and auth changes, obs value validation, voiding semantics, and changes to the Docker image or its startup script. Match each against what the repo relies on.
5. **Build** with the profile the repo's CI uses. For a distribution, check the generated Dockerfile's `ARG BASE_IMAGE_VERSION`, the `war.openmrs` in the generated `openmrs-distro.properties`, and the bundled omods.
6. **Run the repo's acceptance tests the way its CI workflow does** (e2e, smoke tests).
   - This step is required. Nothing is pushed until it passes, or until the user has seen the failures and decided.
   - Use an image built from the branch, under a **local-only image name**, on a **new instance name**.
   - Test both start-up paths:
     - **Upgrade path:** an instance restored from the seed or dump that CI uses, then started on the new image.
     - **Fresh install:** a brand-new instance with an empty database. This is a separate check, not an alternative to the upgrade path.
   - Before restoring any backup, seed or dump, confirm it holds no patient or employee data. If you can't tell, ask: processing patient or employee data in cloud-based AI is against PIH policy. If the user offers production data, suggest a seed without patient data, and still run the fresh install.
7. **Report back** with:
   - a version-change table
   - the evidence for each major upgrade
   - the test results, including any startup errors, each classed as new or pre-existing
   - the release recommendations from the report, with the evidence above, even when nothing changed in the repo.

### Choosing a version

| Situation | Action |
|---|---|
| Newer release; needs core ≤ target and Java ≤ the repo's | Upgrade |
| The newest release needs a newer core | Take the report's best release, never the newest |
| Another distribution pins X-SNAPSHOT and release Y exists | Pin Y; recommend X's release if the report says so |
| Only a SNAPSHOT has a fix this distribution needs | Pin the SNAPSHOT, and recommend its release as blocking |
| Core itself | The newest release on the current line, or that line's SNAPSHOT when asked. A new line only when asked |
| A test-only dependency (e.g. testutils) | Match the other distributions |

### Module requirements

The script has already adjusted the recommendations so the set fits together. What's left in "After the recommendations" is either already true today or can't be compared:

| Report says | What to do |
|---|---|
| too old / requires core, in both lists | Already broken or tolerated today. Bump the required module if a release fixes it, and check the startup log for the module refusing to start |
| missing, in both lists | The module runs without it today, or fails at startup. Check the log; add the required module (distro entry and pom dependency) if needed |
| can't compare | Not blocking when the distribution already starts with it. Mention it as a fix for that module's maintainers |

Don't overrule a HOLD or "NOT Y" without fixing what it names: OpenMRS won't start a module whose `config.xml` requirements aren't met.

A clean requirements check doesn't replace the startup test: modules also fail on things `require_modules` doesn't declare.

## Boundaries

- Recommend releases; never cut one. This follows the `contributing` skill: releases, pushes, PRs and posts are public steps that the user approves or runs.
- Make version changes on a feature branch in the repo that sets the version: the distribution's repo, or its parent (e.g. pihcore) when the version is inherited. Use the same branch name in each repo you change, and test the distribution built against the changed parent. Push those branches, never a default branch, and only after the acceptance tests. A user's request to push covers those feature branches only.

## Common mistakes

- Taking the newest release without checking its required core.
- Moving core to a new line (2.8.x → 2.9.x) because the report lists one, without being asked.
- Trusting another distribution's pins. Its SNAPSHOT may be identical to the last release.
- Upgrading one module without the companion upgrade its `require_modules` asks for.
- Counting release-plugin, CI, SECURITY.md or bot version-update commits as unreleased work.
- Letting an OWASP or Dependabot failure block a release. Report it beside the recommendation.
- Calling a snapshot release-ready just because it is old, without evidence that it was tested after its last change.
- Testing only the seeded upgrade path and not a brand-new install, or the reverse.
- Reusing someone's local instance, or building over a published image tag.
