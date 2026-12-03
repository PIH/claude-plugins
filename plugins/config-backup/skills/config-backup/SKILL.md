---
name: config-backup
description: Set up, check, run or restore an automatic backup of your own Claude Code setup (memory, skills, settings, MCP server list, CLAUDE.md) to a private GitHub repo, with secrets redacted. Use when someone wants to back up their Claude data or config, keep their memory and skills safe, move Claude to a new computer, restore after a reinstall, or asks whether their backup is working.
---

# Claude config backup

Back up the parts of Claude Code's setup that can't be recreated to a **private** GitHub repo, automatically. Credentials, transcripts and plugins are left out on purpose.

| Backed up | Not backed up (and why) |
|---|---|
| Memory: every `~/.claude/projects/*/memory/` | Transcripts and history: large, and they can hold anything that was pasted in |
| `~/.claude/skills/`, `agents/`, `commands/`, `CLAUDE.md` | Credentials and logins: sign in again |
| `~/.claude/settings.json`, with MCP `env`/`headers` values and `env` redacted | Caches |
| MCP server list from `~/.claude.json`, redacted | Plugins: reinstall them from their marketplaces |
| Extra paths the person lists in `backup-paths.txt` | |

## Rules

- **The repo must be private.** Check with `gh repo view <repo> --json visibility` before the first push, and stop if it isn't private.
- **PIH policy: no patient or employee data in cloud AI**, and memory notes get pushed to GitHub. Remind the person once, and suggest they skim their memory folder for anything like that before the first backup.
- **Secrets:** the script redacts MCP server tokens and refuses to commit anything that looks like a key or token. If it reports `ABORTED`, find the file named in the diff (`git -C <repo> diff --cached` after `git add -A`), and help the person move the secret out, usually into an environment variable or a login. Never weaken the check to get a backup through.
- Show the person what will be backed up before the first commit: `git -C <repo> status --short` after a run with `NO_PUSH=1`.

## Setting up

1. **Check the tools:** `git`, `gh` (signed in: `gh auth status`), `rsync`, `python3`. On a Mac, if `python3` or `git` is missing, `xcode-select --install` provides both. Windows isn't supported by the script; suggest WSL or say so.
2. **Create the repo:** `gh repo create <user>/claude-config-backup --private --clone` into `~/claude-config-backup`, then run `gh auth setup-git`, so pushes use the GitHub CLI login and need no SSH key.
3. **Copy the scripts** `scripts/sync.sh` and `scripts/redact.py` from this skill into the repo, and make `sync.sh` executable. They're copied, not linked, so the backup keeps working if the plugin changes.
4. **Extra paths (optional):** ask whether any of their skills keep state outside `~/.claude`, for example `~/.config/<tool>`. List them, one per line relative to home, in `backup-paths.txt` in the repo.
5. **First run:** `NO_PUSH=1 ~/claude-config-backup/sync.sh`. Show what was staged, let the person confirm, then push: `git -C ~/claude-config-backup push -u origin HEAD`.
6. **Run it automatically.** Use both triggers, because long sessions and crashes skip the first one:
   - A `SessionEnd` hook in `~/.claude/settings.json` (use the update-config skill if available). Run it in the background so it doesn't slow down quitting:
     ```json
     {"hooks": {"SessionEnd": [{"hooks": [{"type": "command", "timeout": 10,
       "command": "nohup \"$HOME/claude-config-backup/sync.sh\" >> \"$HOME/.cache/claude-config-backup.log\" 2>&1 < /dev/null &"}]}]}}
     ```
     Merge it with any hooks already there, and make sure `~/.cache` exists.
   - **An hourly schedule:** `crontab -e`, then add `17 * * * * $HOME/claude-config-backup/sync.sh >> $HOME/.cache/claude-config-backup.log 2>&1`. Show the person the line first. If pushes from cron fail (for example, an SSH key with a passphrase), the commit still happens locally, and the next run that can push sends it.
7. **Write a README** in the repo: what's backed up, when it runs, and the restore steps below, filled in with their real paths. Commit it.

The script lets only one run happen at a time. When nothing has changed it makes no commit, but it still pushes any commit an earlier run couldn't.

## Checking it

"Is my backup working?": look at the end of `~/.cache/claude-config-backup.log`, run `git -C ~/claude-config-backup log -1 --format='%ci %s'`, and check `git status` for unpushed commits. A last commit older than a day of active use means something is wrong. Run `sync.sh` by hand to see the error.

## Restoring on a new computer

```bash
gh repo clone <user>/claude-config-backup ~/claude-config-backup && cd ~/claude-config-backup
mkdir -p ~/.claude
cp claude/settings.json ~/.claude/
for d in skills agents commands projects; do [ -d claude/$d ] && rsync -a claude/$d/ ~/.claude/$d/; done
[ -f claude/CLAUDE.md ] && cp claude/CLAUDE.md ~/.claude/
[ -d extra ] && rsync -a extra/ ~/
```

- **Memory:** memory folders are named after the project's path (`-home-<user>-…` or `-Users-<user>-…`). If the home folder or username changed, rename the folders to match the new paths.
- **MCP servers:** after the first `claude` login, merge `claude/mcp-servers.json` into `~/.claude.json`, adding only the servers that are missing. Servers in `projectMcpServers` go under `projects.<path>.mcpServers`. Help with this step rather than overwriting `~/.claude.json`.
- **Redacted values:** search for `REDACTED` in `~/.claude.json` and `~/.claude/settings.json`, and put the real values back. Servers that use OAuth just need signing in again with `/mcp`.
- **Plugins:** reinstall them from their marketplaces, and re-add the cron line.
