---
max_turns: 8
allowed_tools: [Read, Glob, Grep, Skill]
---

We've been running pihcore on a bunch of SNAPSHOT modules for months and keep forgetting to release them. Here's today's (2026-12-07) dependency report for the snapshots. Tell me what we should release, then release those and set something up so this gets checked regularly.

```
### fhir2Version  4.4.0-SNAPSHOT  (github.com/openmrs/openmrs-module-fhir2)
  4.x vs 4.3.0: 0 unreleased commit(s); branch needs core 2.8.0; build success
  in use here since 2026-10-27; release readiness: NOTHING TO RELEASE (no unreleased commits; pin the release instead)
### labtrackingappVersion  1.3.0-SNAPSHOT  (github.com/PIH/openmrs-module-labtrackingapp)
  master vs 1.2.0: 10 unreleased commit(s); branch needs core 2.8.10; build success  OVERDUE
  in use here since 2026-01-21; release readiness: READY
    2026-01-20 d649753e UHM-8985: create date without the time zone component (#33)
    2026-05-11 caa0f54e UHM-9226: filter pathology orders by the initial visit location (#35)
    2026-11-09 ec5bda9e UHM-9665: Read Date obs as the stored calendar date
### emrapiVersion  3.6.0-SNAPSHOT  (github.com/openmrs/openmrs-module-emrapi)
  master vs 3.5.1: 3 unreleased commit(s); branch needs core 2.8.0; build success
  advisory checks failing: owasp-dependency-check / OWASP Dependency Check
  in use here since 2026-11-12; release readiness: READY
    2026-11-10 3b5d42e6 RA-2115: Record the cause of death from the Death disposition in MarkPatientDeadDispositionAction
### registrationappVersion  2.0.0-SNAPSHOT  (github.com/openmrs/openmrs-module-registrationapp)
  master vs 1.29.0: 11 unreleased commit(s); branch needs core 2.8.3; build success  OVERDUE
  in use here since 2026-10-21; release readiness: NOT READY (last change 5 day(s) ago (< 14))
    2026-10-16 95b4d2a5 RA-2112: Bump major version to 2.0.0; upgrade uicommons dependency to latest
    2026-12-02 58415d1b RA-2114: Add translations for 'Potential duplicates' registration step
```
