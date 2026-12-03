---
name: work-review
description: Build a review of your own work over a period (a year, quarter or month) as a Claude Doc. It starts with an executive summary of the areas you worked on and an estimated share of time for each, with drill-down links. Sources are Jira, Confluence, GitHub, OpenMRS Talk, Claude Code sessions and, once the connector is approved, calendar meetings. Works for any role (developer, product manager, data, DevOps), because it weights by kind of work, not by tool. Use when someone asks what they worked on, for a year-in-review, self-review or performance-review prep, a list of accomplishments, a time split across projects, or to refresh last year's review.
---

# Work review

Produce a Claude Doc for the person asking, about **their own** work. It starts with an **executive summary**: areas of work, estimated share of time, one line on what they did, and links to drill into the evidence. One section per source follows, then "How this was measured" and "Reproduce this".

## Hard rules

- **PIH policy: patient and employee data must not be processed in cloud AI.** Use only titles, statuses, counts and dates. Never read ticket descriptions, comment text, page bodies, meeting notes or Claude conversation contents. Leave out pages about a named person (performance or accomplishment summaries, transition notes, HR topics), and say how many were left out. Remind the person of the policy once, at the start.
- **Only the person's own activity.** Don't build a review of a colleague. If asked to, decline and suggest the colleague run the skill themselves.
- **Every percentage is an estimate from activity counts, not hours.** Say so in the executive summary and in "How this was measured".
- **Read-only:** never edit, comment on or transition tickets or pages.
- **Weight by kind of work, never by tool.** The team includes developers, product managers, data and DevOps people. Commits and PRs are one measure among many, so a role that writes no code gets an equally fair estimate. Use `scripts/combine.py` for the numbers (see "Combine").

## Before starting

Ask, in one message, only what you can't find out:

1. The period (default: this calendar year to date). `<FROM>` below is its start, `<TO>` its end.
2. Which sources apply. Offer all of them. Skip any the person doesn't use: no GitHub for many PMs, no OpenMRS Talk for most data work.
3. Their GitHub login and OpenMRS Talk username, if those sources apply. `gh api user -q .login` gives the GitHub login.

Keep working files in `~/work-review/<period>/`. Hand the large pulls (Jira, Confluence) to subagents, and tell each one the hard rules above.

## Sources

1. **PIH Jira** (Atlassian connector, site pihemr.atlassian.net).
   - **Delivery:** `assignee WAS currentUser() DURING ("<FROM>", "<TO>") AND updated >= "<FROM>"`. Use `view: "full"` with fields summary, status, project, issuetype, parent and resolutiondate, 100 per page. The compact view drops `parent`.
   - **Planning:** `reporter = currentUser() AND created >= "<FROM>" AND NOT assignee WAS currentUser() DURING ("<FROM>", "<TO>")`. These are tickets written for others.
   - **Review & consulting:** `getWorkActivity` (activity "commented", types "comments"). It caps at 1,000 per call, so query overlapping date windows and de-duplicate by comment id. Count only the issue keys, never the comment text. Comments on issues never assigned to the person are consulting.
   - Don't use `status CHANGED BY currentUser()`: it pulls in old bulk-closed tickets.
2. **Confluence:** `getWorkActivity` (activity "authored,updated", types "docs"). Use titles, spaces and dates only. Pages the person authored count toward Planning. For a role whose deliverables are documents (specs, analyses, runbooks), also count those toward Delivery. Ask if unsure.
3. **OpenMRS Jira** (openmrs.atlassian.net, public REST `/rest/api/3/search/jql`, no login), if the person works upstream. Get their accountId from the reporter of a ticket they filed. Query `(assignee WAS "<id>" DURING ("<FROM>", "<TO>") OR reporter = "<id>") AND updated >= "<FROM>"`.
4. **GitHub** (`gh`), if the person uses it. Include every organization, `openmrs` too.
   - `gh search prs --author=@me --created="<FROM>..<TO>" --limit 1000 --json repository,state,createdAt,title,number` → `gh-prs-authored.json`
   - `gh search prs --reviewed-by=@me --created="<FROM>..<TO>" --limit 1000 --json repository,author,createdAt,number,title` → `gh-prs-reviewed.json`
   - Commit search hits GitHub's secondary rate limit. Run `scripts/fetch_commits.sh <YEAR> <dir>/commits` in the background. It fetches one month per call, pauses 90 s between months and backs off on errors, so it can take an hour or more. Don't poll it.
   - Write an areas file (see "Areas"), then run `python3 -I scripts/classify_github.py <dir> <login> <YEAR> <areas.json>`. It writes `github-by-area.json`. Use **commit days**, not commit counts: one busy day of small commits shouldn't outweigh a week of design work.
5. **OpenMRS Talk**, if used: `https://talk.openmrs.org/user_actions.json?username=<user>&filter=4,5`, paged with `offset`. Count posts per topic and use topic titles only.
6. **Claude Code sessions:** active hours from timestamps in `~/.claude/projects/*/*.jsonl`. Sum the gaps of 15 minutes or less, and never read the message contents. Only about a month is kept, so say so and don't use it in the estimate.
7. **Meetings** (Microsoft 365 connector). **This isn't approved at PIH yet.** Until it is, list it under "Still to add" and say in the executive summary that meetings are missing. For many roles (PM, leadership, data) meetings are a large part of the job, so the estimate understates that work. Don't sign in to the connector unless the person confirms it is approved. When it is available, see "Meetings" below.

## Meetings: attended vs. not

Calendar invites overstate meetings: info sessions, all-hands, optional invites and double bookings. Use subjects, times, organizer, attendee count and response status only. Never read bodies, notes, transcripts or attendee names. Classify each event, strongest signal first:

1. **Attendance record** (Teams attendance report or call record), if the connector exposes it. Count the person's own join-to-leave time. This settles it.
2. **Declined, cancelled, or shown as "free"**: not attended.
3. **Organizer is the person**: attended.
4. **Accepted, with a small invite list** (about 10 people or fewer): attended.
5. **Large invite list** (distribution list, or more than about 25 people) with no response or a tentative one: treat as an info session. Count it under "Info sessions & events" at **zero weight**, so it shows up without driving the estimate.
6. **Overlaps:** when events overlap, count only one: the accepted one, or else the smaller one.
7. **Everything else, grouped by recurring series:** show the person a short list of the ambiguous series (title, how often, total hours) and ask once which ones they actually attend. Save the answer in the working folder so a refresh doesn't ask again.

Then map each series to an area by title. Meetings the person organized count toward **Planning & coordination**, and others' meetings they attended count toward **Review & consulting**. Use hours as the count.

## Areas

Define 5 to 10 areas that match how the person describes their work: projects, sites, products or teams. Propose a list from the Jira projects, epics and Confluence spaces you found, and let the person correct it. Write `areas.json` for the GitHub classifier: ticket-key prefixes to area, repository regexes to area, and a default. Map Jira tickets by project and epic, and Confluence pages by space and title.

## Combine

Build `measures.json`, which holds three kinds of work, each with per-area counts, and run `python3 -I scripts/combine.py measures.json`:

| Kind | Measures (use those that apply) |
|---|---|
| **Delivery** | Tickets assigned and worked on · Docs that are the deliverable · PRs written · Commit days |
| **Review & consulting** | Comments on tickets not assigned to the person · PRs reviewed for others · Talk posts · Others' meetings attended (hours) |
| **Planning & coordination** | Tickets written for others · Confluence pages (plans, designs, runbooks) · Meetings organized (hours) |

The script turns each measure into shares across areas, averages the measures within a kind, then averages the kinds equally. It skips empty measures and kinds and lists them. Report:

- The estimated share per area, which is the executive summary.
- The split by kind, overall and per area (an area × kind matrix in "Combined view").
- What's understated: meetings until the connector is approved, OpenMRS Jira comments (not available), and design or analysis work that leaves few artifacts.
- One sensitivity line when an area's share differs a lot by kind, for example "Haiti merge is ~8% overall but 23% of delivery".

## The doc

- **Executive summary** first. One table row per area: estimated share, one line on what was done (from titles), and drill-down links. Those are Jira searches (JQL with `currentUser()`, URL-encoded), GitHub searches (`https://github.com/pulls?q=...`) and the key Confluence pages. Add a bold line saying meetings are missing until the Microsoft 365 connector is approved, if that's still true.
- Then: Combined view · Delivery by area · Review & consulting · Planning for others · Open work · Code and reviews (if GitHub) · Upstream (if OpenMRS) · Confluence · Talk (if used) · Claude sessions · Meetings or "Still to add" · How this was measured · Reproduce this.
- Links to sections inside the doc go in their own small write, because the docs server refuses a large write that contains `#heading` links.
- **Reproduce this:** a short prompt a colleague can paste: "Use the work-review skill for <period>; my sources are …; my areas are …".
- Before the person shares the doc, remind them that some titles name colleagues or sites.

## Refreshing

To update an existing review (a new quarter, or the meetings connector arriving), reuse the working folder. Re-pull only the new date range, and re-run `combine.py`. Update the executive summary to match.
