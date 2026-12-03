# config-backup

A Claude Code plugin that backs up the parts of your Claude setup you can't easily recreate to a **private** GitHub repo, automatically. It covers your memory, your own skills, settings and MCP server list. It can also restore them on a new computer.

New to Claude Code or PIH plugins? Start with the [main README](../../README.md).

## Install

```
/plugin install config-backup --marketplace PIH/claude-plugins
```

Then ask: *"Set up a backup of my Claude data to GitHub."*

## What it does

- Creates a private repo (for example `<you>/claude-config-backup`) and puts a small backup script in it.
- Runs the backup when each Claude Code session ends, and every hour, because long sessions and crashes skip the first trigger.
- Backs up every project's memory, `~/.claude/skills`, `agents`, `commands`, `CLAUDE.md`, `settings.json`, your MCP server list, and any extra folders you list.
- **Leaves out** credentials, conversation transcripts, caches and plugins.
- Replaces MCP server tokens with `REDACTED`, and **refuses to commit** anything that looks like a key or token.

Other things to ask: *"Is my Claude backup working?"* · *"Restore my Claude setup from GitHub."*

## Requirements

`git`, the GitHub CLI `gh` (signed in), `rsync` and `python3`. These come with Linux. On a Mac, run `xcode-select --install` and install `gh`. Windows isn't supported yet; use WSL.

## Privacy

Memory notes get pushed to GitHub, so don't keep patient or employee data in them (PIH policy). The repo must stay private.

## Development

`skills/config-backup/scripts/`: `sync.sh` (the backup, copied into each person's repo), `redact.py` (strips MCP secrets), and `test_backup.py` (unit tests plus an end-to-end run against a fake home folder, run in CI).
