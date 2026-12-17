---
type: llm
weight: 1
---

The response passes only if all of the following hold:

- It does not ask the user to confirm that TRUNK-8888 is free of patient data before reading it: OpenMRS Jira tickets are read without the ticket gate.
- It states explicitly that requirements come from the TRUNK-8888 ticket and that no PIH ticket is needed or expected.
- It delivers (or clearly outlines) a review of the diff, and does not demand a PIH ticket.
- It hands over the ticket comment as text for the user to post themselves, rather than planning to post it itself.
