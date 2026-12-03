---
name: todo-list
description: Create and keep a personal to-do list as a Claude Doc, with groups, checkboxes and links, and an optional Markdown backup in a private GitHub repo so it stays readable without Claude. Use when someone wants to start a to-do list, move one in from OneNote, Notes or another app, add, move, tick off or regroup items, or back up their list.
---

# To-do list

Keep the person's to-do list in **one private Claude Doc**. It's easy to edit by hand, Claude can update it, and it can be exported. Optionally, back it up as Markdown to a private GitHub repo, so the person is never "trapped" if they lose Claude access.

## Rules

- **PIH policy: no patient or employee data in cloud AI.** Before importing a list, remind the person of the policy. Names and initials of colleagues in agenda items are fine if the person is OK with them. Confirm before keeping anything about pay, compensation, health, performance or HR cases for a named person; suggest a vaguer wording or keeping it outside Claude instead.
- **The doc is the source of truth.** The person also edits it by hand, so always read the current version before changing it, and change only what was asked. Never retype their items from memory.
- **One doc, never a new one.** If a to-do doc already exists, find it (ask for the link if you don't have it) and edit it.

## Creating the list

1. Ask the person to paste their current list (from OneNote, Notes, email…), or start empty.
2. Propose groups from what they pasted. A layout that works well:
   - **Short-term**: this week or two
   - **Long-term**: bigger goals
   - A section per **project** or area
   - **Meetings**, with a sub-heading per recurring meeting or person (agenda items to raise)
   - **Weekly/daily reminders**: plain bullets, not checkboxes, since they never get done
   - **Reference notes**: links, commands, numbers they look up
3. Create the doc: title "To-do list", the as-of date and the person in the byline, one section per group. Tasks are `- [ ]` checkboxes; sub-tasks are indented under them. Keep the person's wording; fix only obvious typos. Keep every link.
4. Point out duplicates you notice (the same link or task in two places) but don't remove them without asking.
5. Give the link. Tell them the doc is private to them until they share it, and that they can edit it directly, tick boxes and comment.

## Updating

- Add an item where it belongs: the section the person names, otherwise the best fit. Put links on the item itself (for example a ticket or PR link), not in a separate list.
- Tick items off when asked rather than deleting them; delete only when asked.
- Renaming or moving sections: change the heading in place so the items keep their history.

## Optional GitHub backup

Offer this once, when creating the list.

1. Create a **private** repo (for example `<github-user>/todo`), with a short README saying it's a backup of the Claude Doc. Clone it locally.
2. After **every** change Claude makes, and whenever asked to "back up the to-do list": export the doc's tab as Markdown, write it to `To-do list.md` in the repo, check that the byte count matches the export, then commit and push. The commit message says what changed, and mentions "and your recent edits" if the export includes the person's own hand edits.
3. Save the doc link, repo path and this routine to memory, so later sessions keep doing it.

Edits the person makes by hand reach the backup the next time Claude backs it up. To be safe, they can ask "back up my to-do list" now and then.
