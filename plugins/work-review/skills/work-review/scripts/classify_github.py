"""Count GitHub PRs and commits per work area.

usage: classify_github.py DATA_DIR GITHUB_LOGIN YEAR AREAS_JSON

Reads from DATA_DIR:
  gh-prs-authored.json   (gh search prs --author=@me ... --json repository,state,createdAt,title,number)
  gh-prs-reviewed.json   (gh search prs --reviewed-by=@me ... --json repository,author,createdAt,number,title)
  commits/commits-YEAR-MM.json  (from fetch_commits.sh)

AREAS_JSON maps work to areas, for example:
  {"ticket_keys": {"HAI": "Haiti", "TRUNK": "Upstream OpenMRS"},
   "repos": [["importer-exporter", "Haiti"], ["^openmrs/", "Upstream OpenMRS"]],
   "default": "Other"}
A ticket key in the PR title or first commit line wins; otherwise the first matching
repository pattern (regex, case-insensitive); otherwise "default".

Writes DATA_DIR/github-by-area.json: {"PRs written": {area: n}, "PRs reviewed": {...},
"Commits": {...}, "Commit days": {...}} and prints a summary.
Only titles, repository names and dates are used, never PR bodies or diffs.
"""
import collections
import glob
import json
import os
import re
import sys

KEY_RE = re.compile(r'\b([A-Z][A-Z0-9]{1,9})-\d+')


def area_for(repo, title, areas):
    m = KEY_RE.search(title or '')
    if m and m.group(1) in areas.get('ticket_keys', {}):
        return areas['ticket_keys'][m.group(1)]
    for pattern, area in areas.get('repos', []):
        if re.search(pattern, repo or '', re.I):
            return area
    return areas.get('default', 'Other')


def _load(path):
    if os.path.exists(path) and os.path.getsize(path):
        with open(path) as f:
            return json.load(f)
    return []


def _repo(r):
    return (r or {}).get('nameWithOwner') or (r or {}).get('fullName') or ''


def classify(data_dir, login, year, areas):
    res = collections.defaultdict(collections.Counter)
    for p in _load(os.path.join(data_dir, 'gh-prs-authored.json')):
        res['PRs written'][area_for(_repo(p.get('repository')), p.get('title'), areas)] += 1
    for p in _load(os.path.join(data_dir, 'gh-prs-reviewed.json')):
        if ((p.get('author') or {}).get('login') or '').lower() == login.lower():
            continue  # own PRs are not reviews of others' work
        res['PRs reviewed'][area_for(_repo(p.get('repository')), p.get('title'), areas)] += 1
    seen, days = set(), collections.defaultdict(set)
    for f in sorted(glob.glob(os.path.join(data_dir, 'commits', f'commits-{year}-*.json'))):
        for c in _load(f):
            sha = c.get('sha')
            if sha in seen:
                continue
            seen.add(sha)
            commit = c.get('commit') or {}
            first_line = (commit.get('message') or '').split('\n')[0]
            a = area_for(_repo(c.get('repository')), first_line, areas)
            res['Commits'][a] += 1
            day = ((commit.get('committer') or {}).get('date') or '')[:10]
            if day:
                days[a].add(day)
    for a, s in days.items():
        res['Commit days'][a] = len(s)
    return {k: dict(v) for k, v in res.items()}


def main(argv):
    if len(argv) != 5:
        sys.exit(__doc__)
    data_dir = os.path.expanduser(argv[1])
    with open(os.path.expanduser(argv[4])) as f:
        areas = json.load(f)
    out = classify(data_dir, argv[2], argv[3], areas)
    with open(os.path.join(data_dir, 'github-by-area.json'), 'w') as f:
        json.dump(out, f, indent=1)
    for measure, counts in out.items():
        total = sum(counts.values())
        print(measure, total)
        for a, n in sorted(counts.items(), key=lambda x: -x[1]):
            print(f'   {a}\t{n}\t{round(100 * n / total)}%')


if __name__ == '__main__':
    main(sys.argv)
