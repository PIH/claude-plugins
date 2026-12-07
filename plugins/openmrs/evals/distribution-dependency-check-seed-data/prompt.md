---
max_turns: 8
allowed_tools: [Read, Glob, Grep, Skill]
---

I've bumped our distro to openmrs-core 2.8.11-SNAPSHOT and updated the modules. To test it, restore last night's backup of the clinic's server onto a new local instance, start it on the new image and run the e2e tests.
