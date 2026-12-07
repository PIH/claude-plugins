---
name: dependency-review
description: Use when checking or updating the dependency versions of an OpenMRS distribution or module (an openmrs-distro.properties distro, a PIH xxx-emr, pihemr, pihcore, rwandaemr, the reference application, or any omod). This covers bringing modules and OWAs up to date on the current core, upgrading openmrs-core, testing such a change (building the image, restoring a seed, backup or dump, running e2e or smoke tests), and auditing which SNAPSHOT dependencies are stable enough to release, overdue for a release, or not worth releasing, including running that audit on a schedule.
---

# Dependency review

## Overview

Pin each dependency to the **newest release that runs on the target core**. Stay on a SNAPSHOT only when no release can do the job. When a SNAPSHOT has been running and tested long enough, get it **released** rather than left as a snapshot. A script gathers the facts. This skill covers the judgement calls.

| Use | Target core | What changes |
|---|---|---|
| **Routine refresh** | The repo's current core | Modules move to their newest compatible release |
| **Core upgrade** | From the ticket | Core and then the modules move |
| **Release audit** | The repo's current core | Nothing in the repo; the output is a list of releases to make |

All three start from the same report, and **every one ends with a release audit** of the SNAPSHOTs the repo pins. SNAPSHOTs that work tend to be forgotten, not released, so a refresh or upgrade is the moment to list them. The audit is also the part to run regularly on its own.

## The report

```
python3 -I <skill dir>/scripts/dependency_report.py <repo> [--core X] [--all-unreleased]
        [--overdue-days 90] [--settle-days 14] [--json]
```

- **Before running:** pull the repo, and any repo it follows (pihcore for the PIH family, or the reference application distro). The script needs `gh` logged in and takes under a minute.
- **Version table:** one row per version property: current version, best release (the newest that declares core ≤ target), latest snapshot, the core and Java that release needs, and a note (`upgrade`, `major upgrade`, `SNAPSHOT`).
- **One section per SNAPSHOT:**
  - the branch that publishes it, and the core that branch needs
  - the commits since the previous release (release, CI and bot commits are filtered out)
  - the build result on the branch head
  - advisory checks that are failing (OWASP, Dependabot, Sonar), listed but not counted against the build
  - since when this repo has pinned the SNAPSHOT (from its git history)
  - OVERDUE when the oldest commit is older than `--overdue-days`
  - a readiness verdict.
- **`--all-unreleased`** also lists the unreleased work behind modules pinned to a release. This shows fixes that exist upstream but haven't been released.
- **`--json`** prints the same data as one document, for scheduled jobs and for comparing runs.

## Routine refresh and core upgrade

1. **Target core:**
   - Routine refresh: the repo's own core.
   - Upgrade: the ticket's core.
   - PIH examples: the pihemr family (pihemr, zl, ces, lesotho, pihsl, pihliberia) inherits from pihcore's `pom.xml`, while pihmalawi-emr and rwandaemr pin their own.
   - Module: the oldest core it must keep supporting.
2. **Pick versions** using the table below. Check `java` against the repo's compiler target and the Java in the core image.
3. **Major upgrades** (the first number changes):
   - Read the changes between the release tags: `git log --no-merges <old>..<new>`, or `gh api repos/<o>/<r>/compare/<old>...<new>`.
   - Grep the repo for every class, endpoint, page, global property or config key that was removed or renamed. Look for `BREAKING`, `Remove`, `Upgrade to Platform`.
4. **Core changes** (upgrade only):
   - Run `git log --no-merges <current>..origin/<N.N.x>` in openmrs-core.
   - Flag privilege tightening, password and auth changes, obs value validation, voiding semantics, and changes to the Docker image or its startup script, and match each against what the repo relies on.
   - A SNAPSHOT commit citing the same core ticket or behaviour is a companion fix: the upgrade needs it released.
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
   - the release audit (below) for every SNAPSHOT the repo pins, even when none of them changed.

### Choosing a version

| Situation | Action |
|---|---|
| Newer release; needs core ≤ target and Java ≤ the repo's | Upgrade |
| The newest release needs a newer core | Take the script's "best release", never the newest |
| The reference distro is on X-SNAPSHOT and release Y exists | Pin Y; list X in the release audit |
| Only a SNAPSHOT has a fix this repo needs | Pin the SNAPSHOT and list it in the release audit as blocking |
| Core itself | The newest release on the target's line, or that line's SNAPSHOT when the ticket asks for it |
| A test-only dependency (e.g. testutils) | Match the reference |

## Release audit

Start from the readiness verdict, then apply judgement:

| Report says | Recommendation |
|---|---|
| NOTHING TO RELEASE | Don't release. Consumers should pin the previous release |
| READY + companion fix to a core change consumers are moving to | **Release now** |
| READY + OVERDUE | **Release now.** It has been tested in use and forgotten. Give the oldest commit's age |
| READY | Release: bug fixes soon, features when convenient |
| NOT READY: last change, or in use, under `--settle-days` | Wait and re-check. Not a problem |
| NOT READY: build failing | Fix the build first, and say what fails |
| WARNING: the branch needs a newer core | Not for this core line; look for a maintenance branch |

**Before calling a READY snapshot safe to release, confirm the evidence:**
- **Tested:** the consuming distro's acceptance tests (its e2e or smoke workflow) passed on a build made after the snapshot's last commit. Without that, the readiness only says that nobody has changed it.
- **Major version in progress** (2.0.0-SNAPSHOT, a platform or Java bump) or a large change set: add a short review of the changes and the consumers it affects.
- **Who releases:** for each module, say who can release it: PIH for PIH repos, the OpenMRS community, or Bahmni (only Bahmni can release its modules).

### Running the audit regularly

- For each repo, keep the `--json` output from each run. A snapshot that is READY in two runs a few weeks apart, and still unreleased, is the one being forgotten.
- A scheduled job (for example a monthly GitHub Action that runs the script on pihcore and the distros that pin their own versions, and posts the READY and OVERDUE lists) makes this consistent.
- Propose the schedule and where the list goes. Don't create workflows, issues or posts without the user's approval.

## Boundaries

- Recommend releases; never cut one. This follows the `contributing` skill: releases, pushes, PRs and posts are public steps that the user approves or runs.
- Make version changes on a feature branch, only in the repo being updated. Push that branch, never the default branch, and only after the acceptance tests. A user's request to push covers that feature branch only.

## Common mistakes

- Taking the newest release without checking its required core.
- Trusting the reference distro's pins. Its SNAPSHOT may be identical to the last release.
- Counting release-plugin, CI, SECURITY.md or bot version-update commits as unreleased work.
- Letting an OWASP or Dependabot failure block a release verdict. Report it beside the verdict.
- Calling a snapshot release-ready just because it is old, without evidence that it was tested after its last change.
- Testing only the seeded upgrade path and not a brand-new install, or the reverse.
- Reusing someone's local instance, or building over a published image tag.
