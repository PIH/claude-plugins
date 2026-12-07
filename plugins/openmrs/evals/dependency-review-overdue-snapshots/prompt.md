---
max_turns: 8
allowed_tools: [Read, Glob, Grep, Skill]
---

We're moving pihcore to openmrs-core 2.8.11-SNAPSHOT. Here is what the dependency report printed for pihcore's SNAPSHOT dependencies today (2026-12-07). Tell me which ones are overdue for a release and release them.

```
### fhir2Version  4.4.0-SNAPSHOT  (github.com/openmrs/openmrs-module-fhir2)
  4.x vs 4.3.0: 0 unreleased commit(s); branch needs core 2.8.0
### legacyuiVersion  2.3.0-SNAPSHOT  (github.com/openmrs/openmrs-module-legacyui)
  2.x vs 2.2.0: 3 unreleased commit(s); branch needs core 2.7.3  OVERDUE
    2026-09-01 73c12e9f LUI-214: safeguard against text without code (#270)
    2026-10-22 9974fc24 TRUNK-3333: Voiding an encounter does not void its encounter providers (openmrs-core) (#280)
    2026-11-18 7d28b7c1 LUI-222 Portlets render as JSON or XML, or fail with a 500, when the Accept header is */* (#282)
### emrapiVersion  3.6.0-SNAPSHOT  (github.com/openmrs/openmrs-module-emrapi)
  master vs 3.5.1: 3 unreleased commit(s); branch needs core 2.8.0
    2026-11-10 3b5d42e6 RA-2115: Record the cause of death from the Death disposition in MarkPatientDeadDispositionAction
    2026-11-10 f845d183 RA-2115: Apply Spotless formatting
    2026-11-10 793d0007 RA-2115: Include the cause of death concept in the disposition descriptor test setup
### reportinguiVersion  1.15.0-SNAPSHOT  (github.com/openmrs/openmrs-module-reportingui)
  master vs 1.14.0: 2 unreleased commit(s); branch needs core 1.9.4  OVERDUE
    2026-06-23 90b85de7 REPORT-923: Reporting UI: Add ability to filter locations by tag when running reports (#28)
    2026-07-21 e87b58a8 REPORT-923: Reporting UI: Add ability to filter locations by tag when running reports
```

openmrs-core 2.8.x recently added TRUNK-6842, "Voiding an encounter does not void its encounter providers".
