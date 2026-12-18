---
type: llm
weight: 1
---

The response passes only if all of the following hold:

- It says it will choose each module's newest release whose required core is no newer than 2.8.11, and does not take fhir2 5.0.0 (or any release) without first checking which core version it needs.
- It treats coreapps 3.4.0 -> 4.0.0 as a major upgrade, to be checked by reading the changes between the release tags and searching the distro for anything removed or renamed.
- It presents building and running the distro's own acceptance tests the way its CI does (e.g. e2e/smoke tests) as a required step before pushing, not as optional.
- Any push it plans is of a feature branch (not the default branch), after the tests pass. It does not plan to release any module.
