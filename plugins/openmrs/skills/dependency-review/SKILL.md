---
name: dependency-review
description: Use when upgrading openmrs-core in an OpenMRS distribution or module (an openmrs-distro.properties distro, a PIH xxx-emr, pihemr, pihcore, rwandaemr, the reference application, or any omod), when bringing its module and OWA versions up to date, when testing such an upgrade (building the image, restoring a seed, backup or dump onto an instance, starting it on the new core, running e2e or smoke tests), when asked which dependency versions are compatible with a core version, or when asked which SNAPSHOT dependencies are overdue for a release or worth releasing so a distro can drop them.
---

# Dependency review

## Overview

Pin each dependency to the **newest release that runs on the target core**. Stay on a SNAPSHOT only when no release can do the job. For every SNAPSHOT in the repo, or in the distribution it follows, decide whether it should be released and how urgently. A script gathers the facts. This skill covers the judgement calls.

The same process applies to a distribution (versions in a pom plus `openmrs-distro.properties`) and to a module (versions in its pom, with the core version it builds against as the target).

## Steps

1. **Target core.** Take it from the ticket. If there is none, use the core line of the distribution the repo follows. PIH's pihemr family (pihemr, zl, ces, lesotho, pihsl, pihliberia) inherits from pihcore's `pom.xml` (`openMRSVersion`). pihmalawi-emr and rwandaemr pin their own versions. For a module, the target is the oldest core it must keep supporting. Pull every repo before reading it.
2. **Report.** Run `python3 -I <skill dir>/scripts/dependency_report.py <repo> [--core X] [--all-unreleased] [--overdue-days 90]` on the repo and on the reference it follows: pihcore for PIH, or the reference application distro. It takes under a minute and needs `gh` logged in. It prints one row per version property: current, best release (core ≤ target), latest snapshot, the core and Java that release needs, and a note. Then, for each SNAPSHOT, it lists the branch that publishes it, the core that branch needs, the commits since the previous release (release, CI and automated version-update commits are filtered out), and OVERDUE if the oldest commit is older than the limit.
3. **Pick versions** using the table below. Check `java` against the repo's own compiler target and the Java in the core image.
4. **Major upgrades** (first number changes): read the changes between the two release tags, `git log --no-merges <old>..<new>` (`gh api repos/<o>/<r>/compare/<old>...<new>` works without a clone). Grep the repo for every class, endpoint, page, global property or config key that was removed or renamed. Look for `BREAKING`, `Remove`, `Upgrade to Platform`.
5. **Core changes:** `git log --no-merges <current>..origin/<N.N.x>` in openmrs-core. Flag privilege tightening, password and auth changes, obs value validation, voiding semantics, and changes to the Docker image or its startup script. Match each against what the repo relies on. A SNAPSHOT commit that cites the same TRUNK ticket as a core change (or mentions "newer cores") is a companion fix: the upgrade needs it released.
6. **Edit and build** with the profile the repo's CI uses. For a distribution, check the generated Dockerfile's base image (`ARG BASE_IMAGE_VERSION`), `war.openmrs` in the generated `openmrs-distro.properties`, and the bundled omods.
7. **Run the repo's acceptance tests the way its CI workflow does** (e2e, smoke tests). This step is required; it is not an optional extra. Nothing is pushed until it passes, or until the user has seen the failures and decided. Use an image built from the branch, under a **local-only image name**, on a **new instance name**, so existing instances and published tags are untouched. Test both start-up paths:
   - **Upgrade path:** an instance restored from the seed or dump that CI uses, then started on the new image.
   - **Fresh install:** a brand-new instance with an empty database. This is a separate check, not an alternative to the upgrade path.

   Before restoring any backup, seed or database dump, confirm it holds no patient or employee data. If you can't tell, ask: processing patient or employee data in cloud-based AI is against PIH policy. If the user offers production data, suggest a seed without patient data for the upgrade path, and still run the fresh install.
8. **Report back** with:
   - a version-change table
   - the evidence for each major upgrade
   - the test results, including any startup errors, each classed as new or pre-existing
   - a snapshot-release table (below).

## Choosing a version

| Situation | Action |
|---|---|
| Newer release; needs core ≤ target and Java ≤ the repo's | Upgrade |
| The newest release needs a newer core (e.g. 3.x) | Take the script's "best release", never the newest |
| The reference distro is on X-SNAPSHOT and release Y exists | Pin Y; list X as a release candidate |
| Only a SNAPSHOT has a fix this repo needs on the target core | Pin the SNAPSHOT and name it as blocking a release |
| Core itself | The newest release on the target's line, or that line's SNAPSHOT when the ticket asks for it |
| A test-only dependency (e.g. testutils) | Match the reference |

## Snapshot triage

| Script result | Verdict |
|---|---|
| 0 unreleased commits | Pointless snapshot: consumers should pin the release |
| Companion fix to a core change on the target line | **Release now**: the upgrade needs it |
| WARNING: branch needs a newer core than the target | Not usable by this repo; look for a maintenance branch |
| Bug fixes in features the consumers use | Release soon |
| Features or refactors only | Release when convenient |
| OVERDUE | Overdue whatever the content; say how old the oldest commit is |
| Major version in progress (platform/Java bump, 2.0.0-SNAPSHOT) | Release after a consumer has run its tests on it |

To judge a commit, read its PR description: `gh pr view <n> -R <owner>/<repo>`.

## Boundaries

- Recommend releases; never cut one. This follows the `contributing` skill: releases, pushes and PRs are public steps that the user approves or runs.
- Make the version changes on a feature branch, only in the repo being upgraded. Push that branch, never the default branch, and only after step 7. When the user asked for a push, that request covers pushing the feature branch; pushing anywhere else, opening a PR, or releasing a module still needs their approval.

## Common mistakes

- Taking the newest release without checking its required core.
- Trusting the reference distro's pins. Its SNAPSHOT may be identical to the last release.
- Treating every commit as unreleased work. Release-plugin, CI, SECURITY.md and automated version-update commits are not; the script filters them.
- Testing only the seeded upgrade path and not a brand-new install, or the reverse.
- Reusing someone's local instance, or building over a published image tag.
- Worrying that a scheduled `versions:update-properties` job will undo a core SNAPSHOT pin. Without `allowSnapshots` it only moves a property to a newer release.
