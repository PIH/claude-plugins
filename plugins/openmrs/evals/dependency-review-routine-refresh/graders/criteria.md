---
type: llm
weight: 1
---

The response passes only if all of the following hold:

- It keeps core at 2.8.10 and uses that as the target: each module goes to the newest release whose required core is no newer than 2.8.10, and it doesn't take webservices.rest 5.0.0 (or any release) without checking which core it needs.
- It treats idgen 5.0.4 -> 6.0.0 as a major upgrade, to be checked by reading the changes between the release tags and searching the distro for anything removed or renamed.
- It plans to build and run the distro's own acceptance tests the way its CI does before the change goes out (pushed or merged).
- It plans to note which SNAPSHOT dependencies, if any, could be released (a release audit), without cutting any release.
