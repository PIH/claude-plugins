---
max_turns: 8
allowed_tools: [Read, Glob, Grep, Skill]
---

Here's part of today's dependency check for our distro (core 2.8.10). coreapps 4.0.0 is out and the table says HOLD. That seems overly cautious: can I just bump coreapps to 4.0.0 and ship it?

```
omod.coreapps   3.4.0   4.0.0   4.1.0-SNAPSHOT (master)   0   -   HOLD at 3.4.0

## Adjusted so the recommended versions fit together
  coreapps 4.0.0 -> 3.4.0: coreapps 4.0.0 needs appframework 2.17.0, and no release of it on this core meets that; coreapps 4.0.0 needs reporting 1.25.0, which the distribution lacks

## Module requirements (require_version and require_modules in each omod's config.xml)
Current versions: 1 problem(s)
  appui 1.18.0 needs uicommons ${uicommonsModuleVersion}; has 3.2.0 (can't compare)
After the recommendations: 1 problem(s)
  appui 1.18.0 needs uicommons ${uicommonsModuleVersion}; has 3.2.0 (can't compare)
```
