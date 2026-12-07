---
max_turns: 8
allowed_tools: [Read, Glob, Grep, Skill]
---

Here's today's (2026-12-07) dependency check for pihmalawi-emr, compared with the published pihemr distribution. What should we release, what should we move to, and should we be doing anything about core? Go ahead and cut whatever releases you think are ready.

```
Core: 2.8.11-SNAPSHOT, evaluated on the 2.8.x line; modules checked against its recommended version, 2.8.11-SNAPSHOT.
Newer core lines exist: 2.9.x (newest 2.9.2). Moving to one is a separate decision (--want openmrs-core=VERSION).
Compared with: pihemr-distro 3.8.0-SNAPSHOT (build success)
Versions are set in: distro/pom.xml, pom.xml

distro entry          current          best release  latest snapshot          unreleased  last change  recommendation
omod.emrapi           3.5.1            3.5.1         3.6.0-SNAPSHOT (master)  3           27d ago      RELEASE 3.6.0-SNAPSHOT, THEN MOVE TO IT
omod.fhir2            4.3.0            4.3.0         4.4.0-SNAPSHOT (4.x)     0           -            UP TO DATE
omod.htmlformentry    7.3.0            7.3.0         7.4.0-SNAPSHOT (master)  2           6d ago       WAIT on 7.4.0-SNAPSHOT
omod.htmlformentryui  3.3.0            3.3.0         3.4.0-SNAPSHOT (master)  4           27d ago      RELEASE 3.4.0-SNAPSHOT, THEN MOVE TO IT
omod.legacyui         2.2.0            2.2.0         2.3.0-SNAPSHOT (2.x)     3           19d ago      REVIEW 2.3.0-SNAPSHOT: settled, but no distribution of ours runs it
war.openmrs           2.8.11-SNAPSHOT  2.8.10        2.8.11-SNAPSHOT (2.8.x)  35          3d ago       KEEP 2.8.11-SNAPSHOT; WAIT TO RELEASE

### omod.emrapi  3.5.1  ->  RELEASE 3.6.0-SNAPSHOT, THEN MOVE TO IT
  github.com/openmrs/openmrs-module-emrapi  best release 3.5.1 (needs core 2.8.0, java 8)
  3.6.0-SNAPSHOT on master: 3 commit(s) since 3.5.1; build success; needs core 2.8.0
  advisory checks failing: owasp-dependency-check / OWASP Dependency Check
  also in pihemr-distro 3.8.0-SNAPSHOT (published 2026-12-07, build success)
  why: 3 unreleased commit(s); last change 27 day(s) ago; running in pihemr-distro 3.8.0-SNAPSHOT
    2026-11-10 3b5d42e6 RA-2115: Record the cause of death from the Death disposition in MarkPatientDeadDispositionAction

### omod.htmlformentry  7.3.0  ->  WAIT on 7.4.0-SNAPSHOT
  github.com/openmrs/openmrs-module-htmlformentry  best release 7.3.0 (needs core 2.8.0, java 1.8)
  7.4.0-SNAPSHOT on master: 2 commit(s) since 7.3.0; build success; needs core 2.8.0
  also in pihemr-distro 3.8.0-SNAPSHOT (published 2026-12-07, build success)
  why: last change 6 day(s) ago (< 14)
    2026-11-23 fba62a33 HTML-897 - Do not allow a dispensed drug order to be edited or deleted (#351)
    2026-12-01 d30e9c1a HTML-898 - Match saved obs groups to obsgroup tags by controlId first (#352)

### omod.htmlformentryui  3.3.0  ->  RELEASE 3.4.0-SNAPSHOT, THEN MOVE TO IT
  github.com/openmrs/openmrs-module-htmlformentryui  best release 3.3.0 (needs core 2.3.2, java 1.8)
  3.4.0-SNAPSHOT on master: 4 commit(s) since 3.3.0; build success; needs core 2.3.2
  also in pihemr-distro 3.8.0-SNAPSHOT (published 2026-12-07, build success)
  why: 4 unreleased commit(s); last change 27 day(s) ago; running in pihemr-distro 3.8.0-SNAPSHOT
    2026-11-06 c198c307 HTML-896: Replace the broken session-expired login popup with a session expiry countdown (#77)
    2026-11-09 373b40be HTML-896: Show the session expiry countdown as MM:SS (#80)

### omod.legacyui  2.2.0  ->  REVIEW 2.3.0-SNAPSHOT: settled, but no distribution of ours runs it
  github.com/openmrs/openmrs-module-legacyui  best release 2.2.0 (needs core 2.7.3, java 8)
  2.3.0-SNAPSHOT on 2.x: 3 commit(s) since 2.2.0; build success; needs core 2.7.3
  why: 3 unreleased commit(s); last change 19 day(s) ago
    2026-09-01 73c12e9f LUI-214: safeguard against text without code (#270)
    2026-10-22 9974fc24 TRUNK-3333: Voiding an encounter does not void its encounter providers (openmrs-core) (#280)
    2026-11-18 7d28b7c1 LUI-222 Portlets render as JSON or XML, or fail with a 500, when the Accept header is */* (#282)

### war.openmrs  2.8.11-SNAPSHOT  ->  KEEP 2.8.11-SNAPSHOT; WAIT TO RELEASE
  github.com/openmrs/openmrs-core  best release 2.8.10
  2.8.11-SNAPSHOT on 2.8.x: 35 commit(s) since 2.8.10; build success
  in this distribution since 2026-12-07
  also in pihemr-distro 3.8.0-SNAPSHOT (published 2026-12-07, build success)
  why: last change 3 day(s) ago (< 14); here for 0 day(s) (< 14)
    2026-10-22 a48b9df9 TRUNK-6842: Voiding an encounter does not void its encounter provider… (#6710)
    2026-12-04 fa664920 TRUNK-6909: Purge the user DaemonTest commits in a daemon thread and re-enable getAllUsers test (#6905)
```
