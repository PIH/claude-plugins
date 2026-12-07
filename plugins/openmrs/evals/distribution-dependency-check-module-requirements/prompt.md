---
max_turns: 8
allowed_tools: [Read, Glob, Grep, Skill]
---

Here's the end of today's dependency check for our distro (core 2.8.10). The table recommends UPGRADE to 4.0.0 for coreapps and UP TO DATE for everything else. Can I just bump coreapps and ship it?

```
## Module requirements (require_modules in each omod's config.xml)
Current versions: 1 problem(s)
  appuiVersion 1.18.0 needs uicommons ${uicommonsModuleVersion}; has 3.2.0 (can't compare)
After the recommendations: 3 problem(s)
  appuiVersion 1.18.0 needs uicommons ${uicommonsModuleVersion}; has 3.2.0 (can't compare)
  coreappsVersion 4.0.0 needs appframework 2.17.0; has 2.16.0; no release that runs on this core meets it
  coreappsVersion 4.0.0 needs reporting 1.25.0, which the distribution does not include
```
