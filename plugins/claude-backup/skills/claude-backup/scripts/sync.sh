#!/usr/bin/env bash
# Back up the parts of Claude Code's config that can't be recreated into this git repo, then commit and push.
# Lives in the backup repo next to redact.py. Excluded on purpose: credentials, transcripts, history, caches, plugins.
# Env: CLAUDE_CONFIG_DIR (default ~/.claude), NO_PUSH=1 to commit without pushing.
set -euo pipefail
REPO="$(cd "$(dirname "$0")" && pwd)"
C="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
cd "$REPO"

# One run at a time (mkdir is atomic; works on macOS, which has no flock). Locks older than an hour are stale.
LOCK="$REPO/.git/backup.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
  if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +60 2>/dev/null)" ]; then rmdir "$LOCK"; mkdir "$LOCK"; else exit 0; fi
fi
trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT

mkdir -p claude
[ -f "$C/settings.json" ] && python3 -I "$REPO/redact.py" settings "$C/settings.json" > claude/settings.json
[ -f "$HOME/.claude.json" ] && python3 -I "$REPO/redact.py" mcp "$HOME/.claude.json" > claude/mcp-servers.json
[ -f "$C/CLAUDE.md" ] && cp "$C/CLAUDE.md" claude/CLAUDE.md
for d in skills agents commands; do
  [ -d "$C/$d" ] && rsync -a --delete "$C/$d/" "claude/$d/"
done
# Every project's memory folder, nothing else from projects/ (that's where transcripts live).
if [ -d "$C/projects" ]; then
  rsync -a --delete --prune-empty-dirs --include='*/' --include='*/memory/***' --exclude='*' \
    "$C/projects/" claude/projects/
fi
# Extra paths, one per line, relative to $HOME (e.g. .config/some-skill). Lines starting with # are ignored.
if [ -f backup-paths.txt ]; then
  while IFS= read -r p || [ -n "$p" ]; do
    case "$p" in ''|'#'*) continue ;; esac
    src="$HOME/$p"
    [ -e "$src" ] || continue
    mkdir -p "extra/$(dirname "$p")"
    if [ -d "$src" ]; then rsync -a --delete "$src/" "extra/$p/"; else cp "$src" "extra/$p"; fi
  done < backup-paths.txt
fi

git add -A
BRANCH="$(git symbolic-ref --short HEAD)"
if git diff --cached --quiet; then
  # Nothing new, but push any commit an earlier run couldn't (offline, or no credentials at the time).
  if [ -z "${NO_PUSH:-}" ] && [ -n "$(git rev-list "origin/$BRANCH..HEAD" 2>/dev/null)" ]; then git push -q origin "$BRANCH"; fi
  exit 0
fi

# Refuse to commit anything that looks like a credential.
SECRET_RE='ATATT[A-Za-z0-9_=-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-ant-[A-Za-z0-9_-]{20,}|xox[abpr]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"[A-Za-z_]*(TOKEN|SECRET|PASSWORD|API_KEY)[A-Za-z_]*" *: *"[^"R][^"]{11,}"'
if git diff --cached -U0 | grep '^+' | grep -E "$SECRET_RE" >/dev/null; then
  git reset -q
  echo "$(date '+%Y-%m-%dT%H:%M:%S') ABORTED: staged changes look like they contain a secret" >&2
  exit 1
fi
git commit -q -m "Sync $(date '+%Y-%m-%dT%H:%M:%S')"
[ -n "${NO_PUSH:-}" ] || git push -q origin "$BRANCH"
