# work-review

A Claude Code plugin that builds a review of your own work over a year, quarter or month, as a [Claude Doc](https://claude.ai). It starts with an executive summary of the areas you worked on, an estimated share of time for each, and links that let you drill into the evidence.

New to Claude Code or PIH plugins? Start with the [main README](../../README.md).

## Install

Type this in Claude Code, then start a new session:

```
/plugin install work-review --marketplace PIH/claude-plugins
```

## How to use it

Just ask, for example:

- *"Do a review of what I worked on in 2026."*
- *"Summarize my work this quarter, with a time split by project."*
- *"Refresh my work review with October to December."*

Claude asks for the period and which sources you use, proposes a list of work areas for you to correct, then gathers the data and writes the doc. A full year with GitHub commits can take an hour or more, because GitHub limits how fast commits can be searched. That step runs in the background.

## What it looks at

| Source | Used for | Needs |
|---|---|---|
| PIH Jira | Tickets you worked on, wrote for others, or commented on | Atlassian connector |
| Confluence | Pages you wrote or updated | Atlassian connector |
| OpenMRS Jira | Upstream tickets (optional) | Nothing (public) |
| GitHub | PRs written and reviewed, commit days (optional) | `gh`, signed in |
| OpenMRS Talk | Posts per topic (optional) | Your Talk username |
| Claude Code | Active hours, about the last month only | Nothing |
| Meetings | Hours in meetings you actually attended | **Microsoft 365 connector, not yet approved at PIH** |

It uses only **titles, statuses, counts and dates**. It never reads ticket descriptions, comment text, page contents or meeting notes, and it leaves out pages about a named person. This follows PIH policy: patient and employee data must not be processed in cloud AI.

## Fair to every role

Developers, product managers, data and DevOps people leave very different trails. A developer may have a thousand commits and a PM none. To keep coding from dominating, the estimate is built from three **kinds of work**, counted equally:

- **Delivery:** tickets you worked on, deliverable documents, PRs, commit days
- **Review & consulting:** comments on others' tickets, PR reviews, Talk posts, others' meetings you attended
- **Planning & coordination:** tickets written for others, plans and designs, meetings you organized

Each measure becomes a share across your areas. The measures within a kind are averaged, then the kinds are averaged. Measures you don't have, such as commits for a PM, are skipped rather than counted as zero. The percentages estimate effort from activity, not hours, and the doc says so.

**Meetings are the big gap** until the Microsoft 365 connector is approved. For roles that spend much of their time in meetings, the estimate understates that work. The skill already describes how to tell meetings you attended from info sessions you were only invited to. It uses response status, organizer, invite size, overlaps and Teams attendance records, and asks you once about unclear recurring series.

## Development

`skills/work-review/scripts/`:

- `fetch_commits.sh`: metered month-by-month GitHub commit search with backoff.
- `classify_github.py`: maps PRs and commits to areas by ticket key, then repository, using an areas file.
- `combine.py`: the kind-of-work weighting.
- `test_scripts.py`: unit tests, run in CI.
