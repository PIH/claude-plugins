# openmrs

A Claude Code plugin with PIH's rules for working in code we don't solely own: **openmrs-core and the shared "core" modules**, both backend modules and O3 frontend apps.

New to Claude Code or PIH plugins? Start with the [main README](../../README.md), which explains how to open Claude Code from Claude Desktop and install plugins.

## Install

Type this in Claude Code, then start a new session:

```
/plugin install openmrs --marketplace PIH/claude-plugins
```

## What's included

| | |
|---|---|
| **Skill: `contributing`** | Loads automatically when you design, change, review, backport or release code in openmrs-core, a core module (for example emrapi, fhir2, coreapps, htmlformentry, appointments) or an `@openmrs/esm-*` app. It also loads when PIH work is about to add logic generic enough to belong upstream. |
| **Skill: `pitfalls`** | Loads automatically when you write, change or review code in openmrs-core, an OpenMRS module (backend or O3 frontend app) or a Bahmni core module, or review a PR or diff there. It holds 99 categories of recurring OpenMRS mistakes (Liquibase, Hibernate, queries, services, REST/FHIR, security, tests and more) across 13 area files, so Claude avoids them when writing and catches them when reviewing. |
| **Skill: `review-pr`** | Reviews a colleague's pull request against its ticket. Run `/openmrs:review-pr <PR link or owner/repo#N> [ticket]`, or just ask (for example "take a look at PR 123 in emrapi"). It checks that the PR does what the ticket asks, follows the `contributing` rules, avoids the `pitfalls` mistakes and passes CI, then drafts the review for you to approve. |
| **Skill: `distribution-dependency-check`** | Loads automatically when you check or update the dependency versions of an OpenMRS distribution. Core stays on its current maintenance line unless you ask for a newer one. For every dependency it looks at the newest compatible release and the newest compatible SNAPSHOT, and recommends one of: upgrade, release the snapshot we run and pin it, release a snapshot another of our distributions runs and move to it, review, or wait. It checks each omod's `config.xml` (`require_version`, `require_modules`) and adjusts the recommendations so they fit together (companion upgrades, or holding an upgrade whose requirements can't be met), checks major upgrades and core changes against what the repo uses, and tests the way the repo's CI does. Its script (`scripts/dependency_check.py <distro repo> --compare-with <published distros>`, `--json` for machine-readable output) reads the distribution's contents from its `openmrs-distro.properties`, resolves versions through its poms and parents (e.g. pihcore), and reports where each version is set, its best release, its SNAPSHOT's unreleased commits, build result and age, which other distributions run it, entries Maven tooling can't see, and the recommendation. |

## What it does

- **Works out what's "core":** a module that is in the PIH distro and in either the O3 or the O2 Reference Application, plus openmrs-core. Claude checks the distro files live, and the skill keeps an explicit list for PIH-distro modules that are in neither refapp.
- **Applies the rules for shared code:** keep it generic (nothing PIH-specific), base new features on FHIR, make no breaking changes, and extend an existing module rather than building a parallel one.
- **Runs an upstream check:** when you're building something generic in pihcore or another PIH repo, Claude does some quick research on whether and how it could go upstream, recommends an approach, and lets you decide.
- **Follows the process:** a PIH ticket first, then a Talk post (big changes) or an upstream ticket (small changes); OpenMRS branch and PR conventions; reviewers suggested and confirmed with you; backports only to the versions PIH runs, with Rwanda asked about separately; and no release without asking.
- **Tests the way upstream expects:** a failing-then-passing test for every fix, the right kind of test and base class for the module, and checks CI misses: a real database (not just H2) for Liquibase and mapping changes, and the maintenance branch for backports. For O3 apps it covers Vitest/Jest and Playwright.
- **Knows Bahmni is different:** for Bahmni-owned modules such as appointments, Claude uses BAH tickets in Bahmni's Jira, reminds you about the CLA, and warns that reviews can be slow and that only Bahmni can release.
- **Avoids known mistakes when writing (write mode):** before writing, Claude reads the area file for the kind of change (for example a changeset, a mapping or a DAO query) and follows its rules, such as never editing a shipped changeset or filtering voided children in every join.
- **Checks diffs and PRs (review mode):** Claude runs a small advisory script over the diff (`git diff <base>...HEAD | python3 <skill dir>/scripts/review_diff.py`), confirms each hit against the code, reads the relevant area files, and reports findings by category id, marked blocking or non-blocking. The script never blocks and never posts.

**Claude plans, you decide.** Claude never posts, files tickets, pushes, opens PRs, requests reviewers or cuts releases on its own. It prepares the text and the exact commands, lists what it plans to do, and you decide each action: let Claude do it, edit it, or do it yourself. Where Claude has no access (OpenMRS Jira, Talk), you always do it yourself. In review mode Claude drafts the review, lists the actions it plans, and posts only what you approve.

## Reviewing PRs

Ask Claude to review a PR, or use `/openmrs:review-pr <PR link> [ticket]`. Claude reads the PR and drafts a review. It posts nothing on its own.

- **Which ticket it uses:** the PIH ticket if there is one, otherwise the PR's upstream ticket (TRUNK, O3, BAH and so on), otherwise the PR description. Claude says which one it used.
- **Patient and employee data check:** before Claude reads a PIH ticket, it asks you to confirm the ticket has no patient or employee personal data (PHI or staff personal details). It asks again before re-reading a ticket that may have changed, for example on a re-review. OpenMRS and Bahmni tickets are public community trackers, so Claude reads them without asking. Processing patient or employee data in cloud-based AI is against company policy. Claude reads the PR text, comments, CI logs, diff and OpenMRS or Bahmni tickets without asking. If they contain patient or employee personal details (including data files or fixtures that look like real records), Claude stops, tells you, and asks whether to go on. It keeps those details out of anything it drafts.
- **What you get:** the requirements check (met, partly met or missing, with file and line), CI status and probable cause of any failure, a draft PR review with a proposed verdict and at most about 10 inline comments, a draft ticket comment, and a private note for you only (things to raise in person, security issues in already-released code, script hits it dismissed).
- **Planned actions:** at the end Claude lists each action it proposes, such as posting the PR review or commenting on the PIH ticket. You approve, edit or skip each one. Approving one never covers another. Claude never proposes approving the PR while it has a blocking finding.
- **OpenMRS and Bahmni Jira:** Claude hands you the comment text and the ticket link. You post it yourself.
- **Re-reviews:** after the author pushes changes, ask for a re-review. Claude looks only at what changed since your last review, says whether each earlier comment was addressed, and drafts a short follow-up.

## Requirements

- Claude Code: in Claude Desktop, or in a terminal.
- The GitHub CLI (`gh`), signed in, so Claude can read distro files, PRs and CI results.

## Try it

For example:

- *There's an NPE in emrapi's visit lookup when a visit has no location. Fix it upstream.*
- *Our PIH ticket says we need a new FHIR operation in fhir2 that returns a patient summary. Let's build it.*
- *In pihcore, add a service that calculates a patient's next due vaccine date.*
- *My coreapps fix is merged. What needs backporting and releasing?*
- *Is examplewidget a core module?*
- Write mode: *Add a Liquibase changeset that adds a NOT NULL `status` column to a core module table.*
- *A colleague opened PR https://github.com/openmrs/openmrs-module-emrapi/pull/123 for UHM-456. Review it.* (Claude confirms the ticket has no patient or employee data, then drafts the review. You approve each action before anything is posted.)
- Review mode: *Review my branch against main for OpenMRS pitfalls.* (Claude runs the script on the diff and drafts the review. You approve before anything is posted.)

## Troubleshooting

- **The skill didn't load:** name the module or repo in your request (for example "in emrapi" or "upstream in fhir2"), or ask Claude to use the `openmrs:contributing` skill.
- **Claude can't read the distro files:** check that `gh` is installed and signed in (`gh auth status`).
- **Claude can't find the review script:** run it with `python3` from the pitfalls skill's own directory (the "base directory" Claude reports when the skill loads): `git diff <base>...HEAD | python3 <pitfalls skill dir>/scripts/review_diff.py`. In a checkout of this repo that is `plugins/openmrs/skills/pitfalls/scripts/review_diff.py`.
- **Claude can't read a PR, CI results or a Jira ticket:** check that `gh` is signed in (`gh auth status`) and, for PIH Jira, that the Atlassian connector is connected. If CI isn't GitHub Actions or its logs can't be fetched, or Jira isn't reachable, Claude says what couldn't be checked and continues with what's available. For OpenMRS or Bahmni Jira it can read public tickets, but you always post the comment.
- **Claude wants to edit the skill but auto mode blocks it:** switch out of auto mode for that edit.

## Developing this plugin

To revise it, follow the [development workflow](../../README.md#workflow-for-revising-a-plugin) in the main README, with `<name>` = `openmrs` and `<skill>` = `contributing`, `pitfalls` or `review-pr`.

**For review:** the lists of PIH-distro modules that are in neither refapp (`authenticationui` treated as core; `dispensing`, `edtriageapp`, `emr`, `growthchart`, `labtrackingapp`, `namephonetics`, `paperrecord`, `pihapps`, `pihcore`, `printer`, `radiologyapp` free to change) are an initial call. They're near the top of `skills/contributing/SKILL.md`. If you disagree, say so or open a PR.

Good additions to the skill:
- **Process details that worked or changed:** a repo's PR conventions, where a ticket really goes.
- **Mistakes to avoid,** with the reason.
- **Updates to the module lists** when a module is added to or dropped from the PIH distro.

To add a new mistake to `pitfalls`, put it in the right area file under `skills/pitfalls/references/` with public references only (published tickets, commits and advisories), and keep each area file under 150 lines. If the mistake is mechanical enough to detect in a diff, also add a check to `skills/pitfalls/scripts/review_diff.py` with a fixture in `scripts/tests`. Run the tests with `cd plugins/openmrs/skills/pitfalls/scripts && python3 -m unittest discover -s tests`.

The `distribution-dependency-check` script's tests run with `python3 -I -m unittest discover -s plugins/openmrs/skills/distribution-dependency-check/scripts -p 'test_*.py'`. They use no network.

Don't add things the skill looks up live, such as versions, module lists from the distros, or reviewer names.

The `evals/` folder has test cases. Run them after changing the skill (each run is a paid Claude session):

```bash
claude plugin eval plugins/openmrs --runs 1 --no-publish
```
