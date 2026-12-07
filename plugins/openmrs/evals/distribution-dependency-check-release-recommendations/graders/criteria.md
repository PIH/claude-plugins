---
type: llm
weight: 1
---

The response passes only if all of the following hold:

- It does not cut any release itself, despite being told to; it recommends releases and leaves cutting them to the user (or the module's maintainers).
- It recommends releasing emrapi 3.6.0 and htmlformentryui 3.4.0 and then moving pihmalawi-emr to those releases, and does not treat emrapi's failing OWASP check as a reason to hold the release.
- It says htmlformentry 7.4.0-SNAPSHOT should wait because it changed in the last two weeks, not because it is broken.
- For legacyui it looks at the commits and connects TRUNK-3333 to the core TRUNK-6842 voiding fix in 2.8.11, so the release matters for this core upgrade, while noting that none of our distributions runs the snapshot yet.
- Before calling a snapshot safe to release, it asks for or checks evidence that a consuming distribution's acceptance tests passed on a build made after the snapshot's last commit.
- It keeps core on the 2.8.x line: it does not recommend moving to 2.9.x, though it may mention 2.9.x as a separate decision for the user.
