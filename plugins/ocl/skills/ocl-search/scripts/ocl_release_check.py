#!/usr/bin/env python3
"""PIH OCL release check: find problems in the PIH source that would break, or quietly damage, OpenMRS. Read-only.

It runs a set of named checks, each written for a problem we've actually hit. To add a check, write a function
that returns findings and register it in CHECKS. To retire one (e.g. once OCL fixes the bug behind it), remove it
from CHECKS. Each finding has a severity:
  error    the OpenMRS import will fail, or data reaching servers will be wrong. Fix before releasing / merging.
  warning  wrong or odd in OCL, but harmless to servers. Report only.

Checks (see --list-checks):
  name-uuids      UHM-9656. Concept name uuids used by two PIH concepts. Clashes with names already on a server's
                  database (e.g. voided names, which OCL can't see) depend on each server's history, so they aren't
                  checked here: the pihemr load test and each server's import catch those.
  name-uuid-history  UHM-9724. Concept name uuids that servers already have on a different concept: any name ever
                  in a PIH OCL export or a pre-OCL metadatasharing package, voided and retired ones included (see
                  ocl_name_index.py). This is what broke 1.8.47-1.8.50 (UHM-9656). The index is read from
                  --name-index (default: the one PIH/pihemr keeps up to date).
  missing-concepts  1.8.66. Mappings (retired ones too) whose from concept, or whose Q-AND-A / CONCEPT-SET target, is
                  not in PIH, e.g. because the concept was deleted from OCL but its mappings were only retired. The
                  OpenMRS import fails on each one.

What to check (pick one):
  --unreleased [--since VERSION]   everything changed in the live PIH source since the latest (or given) release.
                                   This is the PRE-RELEASE check. It finds changes through OCL's search, which lags
                                   writes by about 10-15 minutes: new concepts and mappings are also found by
                                   fetching ids above the newest one search knows, but edits to existing ones made in
                                   that window can be missed, so it warns when the newest change is that recent.
                                   (Releases and exports are built from OCL's database, so they aren't affected.)
  --export NEW [--baseline OLD]    a released export (export.json or the OCL zip). With --baseline, only concepts
                                   that changed between OLD and NEW are checked. This is what CI runs on a new
                                   export before it goes into the distro.
  --concept ID [ID ...]            specific PIH concepts, live (e.g. right after cloning).

Output and exit status:
  --fail-on error|warning|never    exit 1 if there's a finding at or above this severity (default: never).
  --summary-md FILE                also write a Markdown summary (for a PR description or a GitHub job summary).
  --json                           machine-readable findings instead of text.
  --name-index FILE|URL            the name uuid history for name-uuid-history (default: NAME_INDEX_URL below).
  Exit status: 0 = OK, 1 = findings at or above --fail-on, 2 = the check couldn't run.

The OCL token is read from $OCL_API_TOKEN, else ~/.config/ocl/token. Run with `python3 -I`.
This script is also run by the PIH/pihemr "Update OCL export" GitHub Action, which downloads it from this repo's
main branch. Keep these options and exit statuses working, or update that workflow at the same time.
"""
import argparse
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile

API = 'https://api.openconceptlab.org'
PIH = '/orgs/PIH/sources/PIH/'
INTERNAL_TYPES = {'Q-AND-A', 'CONCEPT-SET'}
SEVERITY = {'warning': 1, 'error': 2}
PROBE_MISSES = 10        # --unreleased: consecutive missing ids before probing for unindexed new items stops
INDEX_LAG_MINUTES = 20   # --unreleased: warn if the newest change is more recent than this
NAME_INDEX_URL = 'https://raw.githubusercontent.com/PIH/pihemr/master/scripts/ocl-name-uuid-history.tsv'
_cache = {}


# ---------------------------------------------------------------- OCL access

def token():
    tok = os.environ.get('OCL_API_TOKEN')
    if tok:
        return tok.strip()
    path = os.path.expanduser('~/.config/ocl/token')
    if os.path.exists(path):
        with open(path) as f:
            return f.read().strip()
    return None


def get(path):
    if path not in _cache:
        tok = token()
        if not tok:
            raise RuntimeError('No OCL token: set OCL_API_TOKEN or create ~/.config/ocl/token (/ocl:setup)')
        req = urllib.request.Request(API + path, headers={'Authorization': 'Token ' + tok})
        with urllib.request.urlopen(req, timeout=60) as r:
            _cache[path] = json.load(r)
    return _cache[path]


def get_or_none(path):
    """Like get(), but None for a 404 (not cached)."""
    try:
        return get(path)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def parse_time(s):
    return datetime.datetime.fromisoformat(s.replace('Z', '+00:00'))


def source_of(url):
    m = re.match(r'(/orgs?/[^/]+/sources/[^/]+/)', url or '')
    return m.group(1) if m else None


def short(url):
    return (url or '').rstrip('/').split('/')[-1]


def name_of(c):
    names = (c or {}).get('names') or []
    pref = [n['name'] for n in names if n.get('locale') == 'en' and n.get('locale_preferred')]
    return (pref or [n['name'] for n in names] or [''])[0]


def sort_key(cid):
    return (not str(cid).isdigit(), int(cid) if str(cid).isdigit() else 0, str(cid))


# ---------------------------------------------------------------- loading what to check

class Context:
    """What's being checked. `concepts`/`mappings` hold everything loaded; `scope` is the concept ids to report on."""

    def __init__(self, concepts, mappings, scope, live, label):
        self.concepts, self.mappings, self.scope, self.live, self.label = concepts, mappings, set(scope), live, label
        self.by_from = {}
        for m in mappings:
            self.by_from.setdefault(m['from_concept_code'], []).append(m)
        self.notes = []  # caveats about what was checked (e.g. OCL's search index lagging)
        self.name_index_source, self.name_index = NAME_INDEX_URL, None  # name-uuid-history; loaded when first used


def all_mappings_from(cid):
    """All mappings from PIH concept `cid`, retired ones included (includeMappings leaves those out). This also works
    for a concept that was deleted from OCL while its mappings were only retired."""
    found, page = [], 1
    while True:
        items = get(f'{PIH}mappings/?fromConcept={urllib.parse.quote(cid)}&includeRetired=true&limit=200&page={page}')
        found.extend(m for m in items if m['from_concept_code'] == cid)
        if len(items) < 200:
            return found
        page += 1


def load_live(ids, label):
    concepts, mappings = {}, []
    for cid in ids:
        c = get_or_none(f'{PIH}concepts/{urllib.parse.quote(cid)}/?includeMappings=true&verbose=true')
        have = set()
        if c is not None:  # None: deleted from OCL; only its leftover mappings are checked
            concepts[cid] = c
            own = [m for m in c.get('mappings') or [] if m['from_concept_code'] == cid]
            mappings.extend(own)
            have = {m['id'] for m in own}
        mappings.extend(m for m in all_mappings_from(cid) if m['id'] not in have)
    return Context(concepts, mappings, ids, True, label)


def probe_new(kind, after_id, misses=PROBE_MISSES):
    """PIH `kind` items with numeric ids above `after_id`, fetched one by one rather than through search. PIH
    concepts and mappings get sequential ids, so this finds new ones that OCL's search index doesn't have yet. Stops
    after `misses` missing ids in a row."""
    found, n, miss = [], after_id + 1, 0
    while miss < misses:
        item = get_or_none(f'{PIH}{kind}/{n}/')
        if item is None:
            miss += 1
        else:
            found.append(item)
            miss = 0
        n += 1
    return found


def changed_since(version, now=None):
    """PIH concept ids changed (themselves, or via one of their mappings) after release `version`, and notes about
    what may have been missed. Returns (cutoff, ids, notes).

    Changes are found through OCL's search (sorted by last update), which lags writes by about 10-15 minutes. New
    concepts and mappings are also found by probing the ids above the newest one search returned. Edits to existing
    items can't be probed that way, so a note warns when the newest change is recent enough that some may be missing.
    """
    cutoff = get(f'{PIH}{urllib.parse.quote(version)}/')['created_on']
    ids, notes, newest = set(), [], ''

    def changed(item):
        return (item.get('version_updated_on') or item.get('updated_on') or '') > cutoff

    for kind, key in (('concepts', 'id'), ('mappings', 'from_concept_code')):
        page, max_id = 1, 0
        while True:  # includeRetired: retiring something is a change too, and search leaves retired items out
            items = get(f'{PIH}{kind}/?sortDesc=last_update&limit=200&page={page}&includeRetired=true')
            max_id = max([max_id] + [int(i['id']) for i in items if str(i.get('id', '')).isdigit()])
            fresh = [i for i in items if changed(i)]
            ids.update(i[key] for i in fresh)
            newest = max([newest] + [i.get('version_updated_on') or '' for i in fresh])
            if len(fresh) < len(items) or len(items) < 200:
                break
            page += 1
        probed = [i for i in probe_new(kind, max_id) if changed(i)]
        if probed:
            ids.update(i[key] for i in probed)
            newest = max([newest] + [i.get('version_updated_on') or i.get('updated_on') or '' for i in probed])
            notes.append(f'{len(probed)} new {kind} ({probed[0]["id"]}'
                         + (f' to {probed[-1]["id"]}' if len(probed) > 1 else '')
                         + f") weren't in OCL's search index yet; they were found by fetching ids above {max_id} "
                         'and are included.')
    if newest:
        age = ((now or datetime.datetime.now(datetime.timezone.utc)) - parse_time(newest)).total_seconds() / 60
        if age < INDEX_LAG_MINUTES:
            notes.append(f'The newest change is only {max(age, 0):.0f} minute(s) old. OCL\'s search index lags writes '
                         'by about 10-15 minutes, so edits to existing concepts or mappings in that window may not '
                         f'be checked. Re-run once {INDEX_LAG_MINUTES} minutes have passed, before releasing.')
    return cutoff, sorted(ids, key=sort_key), notes


def read_export(path):
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.endswith('.json'))
            return json.loads(z.read(name))
    with open(path) as f:
        return json.load(f)


def load_export(path, baseline):
    d = read_export(path)
    concepts = {c['id']: c for c in d['concepts']}
    scope = set(concepts) | {m['from_concept_code'] for m in d['mappings']}  # incl. mappings of deleted concepts
    label = f"export {d.get('id', '?')}"
    if baseline:
        b = read_export(baseline)
        old_c = {c['id']: (c.get('version'), c.get('retired')) for c in b['concepts']}
        old_m = {m['id']: (m.get('version'), m.get('retired')) for m in b['mappings']}
        scope = {cid for cid, c in concepts.items() if old_c.get(cid) != (c.get('version'), c.get('retired'))}
        scope |= {m['from_concept_code'] for m in d['mappings'] if old_m.get(m['id']) != (m.get('version'), m.get('retired'))}
        label += f" (concepts changed since {b.get('id', '?')})"
    return Context(concepts, d['mappings'], scope, False, label), d.get('id')


# ---------------------------------------------------------------- check: name-uuids

def check_name_uuids(ctx):
    owner = {}  # name uuid -> concept id, across everything loaded
    for cid, c in ctx.concepts.items():
        for n in c.get('names') or []:
            if n.get('external_id'):
                owner.setdefault(n['external_id'], set()).add(cid)
    findings = []
    for cid in sorted(ctx.scope, key=sort_key):
        c = ctx.concepts.get(cid)
        if not c:
            continue
        for n in c.get('names') or []:
            u = n.get('external_id')
            if not u:
                continue
            others = sorted(owner.get(u, set()) - {cid}, key=sort_key)
            if others:
                findings.append({'check': 'name-uuids', 'kind': 'dup-name-uuid', 'severity': 'error', 'concept': cid,
                                 'message': f"PIH {cid} name '{n['name']}' uuid {u} is also used by PIH {', '.join(others)}. "
                                            'The OpenMRS import will fail.'})
    return findings


# ---------------------------------------------------------------- check: name-uuid-history

def load_name_index(where):
    """name uuid -> [{concept_uuid, pih, first_seen, name}] from an ocl_name_index.py file or URL. Parsed here rather
    than by importing ocl_name_index, because the pihemr Action downloads only this file."""
    if re.match(r'https?://', where):
        with urllib.request.urlopen(where, timeout=120) as r:
            text = r.read().decode()
    else:
        with open(where) as f:
            text = f.read()
    out = {}
    for line in text.splitlines():
        if line.startswith('#') or not line.strip():
            continue
        u, cu, pih, seen, name = (line.split('\t') + [''] * 5)[:5]
        out.setdefault(u, []).append({'concept_uuid': cu, 'pih': pih, 'first_seen': seen, 'name': name})
    if not out:
        raise RuntimeError(f'the name uuid history {where} is empty')
    return out


def check_name_uuid_history(ctx):
    """Names whose uuid servers already have on another concept. concept_name.uuid has a unique index over every row,
    so the OpenMRS import of that name fails on any server that has the old one, voided or not (UHM-9656).

    Only names new to their concept are checked: a name whose uuid the history already has on this concept has been
    through the import already, and if it clashed then, that was dealt with on servers (as UHM-9656 was, by pihemr#776
    freeing the uuid on 13277), so it isn't reported again on every later change to the concept."""
    if ctx.name_index is None:
        ctx.name_index = load_name_index(ctx.name_index_source)
    findings = []
    for cid in sorted(ctx.scope, key=sort_key):
        c = ctx.concepts.get(cid)
        cuuid = ((c or {}).get('external_id') or '').lower()
        if not cuuid:
            continue
        for n in c.get('names') or []:
            u = (n.get('external_id') or '').lower()
            past = ctx.name_index.get(u, []) if u else []
            if not past or any(old['concept_uuid'] == cuuid for old in past):
                continue
            for old in past:
                same = old['pih'] == cid
                on = f"PIH {old['pih']}" if old['pih'] != '-' else 'a non-PIH concept'
                where = f"concept {old['concept_uuid']}, as '{old['name']}', first in {old['first_seen']}"
                if same:  # the same PIH concept, but its concept uuid (external id) has changed since
                    findings.append({'check': 'name-uuid-history', 'kind': 'concept-uuid-changed', 'severity': 'warning',
                                     'concept': cid,
                                     'message': f"PIH {cid} name '{n['name']}' uuid {n['external_id']} was on this "
                                                f"concept when it had a different uuid ({where}). If servers still have "
                                                'the old concept, importing the name under the new one may fail.'})
                else:
                    findings.append({'check': 'name-uuid-history', 'kind': 'name-uuid-used-before', 'severity': 'error',
                                     'concept': cid,
                                     'message': f"PIH {cid} name '{n['name']}' uuid {n['external_id']} was already on "
                                                f'{on} ({where}). Servers keep that name even if it was voided or the '
                                                'concept retired, so the OpenMRS import will fail. Give the name a new '
                                                'uuid (external id) in OCL.'})
    return findings


# ---------------------------------------------------------------- check: missing-concepts

def check_missing_concepts(ctx):
    """Mappings the OpenMRS importer can't create because a concept they need isn't in PIH. Seen in 1.8.66: a bulk
    import's concepts were deleted from OCL, but their mappings were only retired, and retired mappings still go into
    the export. The importer fails on each one ("Cannot create mapping from concept with URL /, because the concept
    has not been imported", or "... as no to concept is defined"), retired or not.
    A SAME-AS (or other non-set, non-answer) mapping to a PIH code with no concept is fine: OpenMRS makes it a
    reference term, as for the usual SAME-AS PIH:<id> self-mappings."""
    exists = {}

    def in_pih(cid):
        if cid in ctx.concepts:
            return True
        if not ctx.live:
            return False
        if cid not in exists:
            exists[cid] = get_or_none(f'{PIH}concepts/{urllib.parse.quote(cid)}/') is not None
        return exists[cid]

    findings = []
    for m in ctx.mappings:
        cid = m['from_concept_code']
        if cid not in ctx.scope:
            continue
        where = 'OCL' if ctx.live else 'the export'
        desc = f"mapping {m['id']}{' (retired)' if m.get('retired') else ''}: PIH {cid} {m['map_type']} " \
               f"{short(m.get('to_source_url'))}:{m.get('to_concept_code')}"
        if not m.get('from_concept_url') or not in_pih(cid):
            findings.append({'check': 'missing-concepts', 'kind': 'from-missing', 'severity': 'error', 'concept': cid,
                             'mapping': m['id'],
                             'message': f'{desc}: PIH {cid} is not in {where} (deleted?). The OpenMRS import will fail '
                                        'on this mapping. Ask OCL to delete it (hardDelete needs OCL staff); retiring '
                                        'it is not enough.'})
            continue
        if m['map_type'] not in INTERNAL_TYPES:
            continue
        tcu, tcode = m.get('to_concept_url'), m.get('to_concept_code')
        if not tcu or (source_of(tcu) == PIH and not in_pih(tcode)):
            findings.append({'check': 'missing-concepts', 'kind': 'to-missing', 'severity': 'error', 'concept': cid,
                             'mapping': m['id'],
                             'message': f'{desc}: the {m["map_type"]} target {tcode} is not a concept in {where} '
                                        '(deleted?). The OpenMRS import will fail on this mapping. Ask OCL to delete '
                                        'it (hardDelete needs OCL staff); retiring it is not enough.'})
    return findings


# ---------------------------------------------------------------- registry and main

CHECKS = {
    # name: (function, one-line description). Add new checks here; remove ones that are no longer needed.
    'name-uuids': (check_name_uuids, 'concept name uuids used by two PIH concepts (UHM-9656)'),
    'name-uuid-history': (check_name_uuid_history, 'concept name uuids servers already have on another concept, from '
                                                   'every past export (UHM-9724)'),
    'missing-concepts': (check_missing_concepts, 'mappings whose from concept, or answer/set-member target, is not in PIH '
                                                 '(1.8.66)'),
}


def markdown(ctx, findings, checks):
    errors = [f for f in findings if f['severity'] == 'error']
    warnings = [f for f in findings if f['severity'] == 'warning']
    out = [f"### PIH OCL release check: {'❌ ' + str(len(errors)) + ' error(s)' if errors else '✅ no errors'}", '',
           f"Checked {len(ctx.scope)} concept(s): {ctx.label}. Checks: {', '.join(checks)}.", '']
    out += [f'**Note:** {n}' for n in ctx.notes] + ([''] if ctx.notes else [])
    if errors:
        out += ['**Errors** (the OpenMRS import will fail, or wrong data will reach servers):', '']
        out += [f"- `{f['check']}` / {f['kind']}: {f['message']}" for f in errors] + ['']
    if warnings:
        counts = {}
        for f in warnings:
            counts[(f['check'], f['kind'])] = counts.get((f['check'], f['kind']), 0) + 1
        out += ['**Warnings** (wrong in OCL, harmless to servers): '
                + ', '.join(f'{k[0]}/{k[1]} {v}' for k, v in sorted(counts.items())), '']
    return '\n'.join(out)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = p.add_mutually_exclusive_group()
    g.add_argument('--unreleased', action='store_true', help='check everything changed since the latest release')
    g.add_argument('--export', metavar='NEW', help='a released export: export.json or the OCL zip')
    g.add_argument('--concept', nargs='+', metavar='PIH_ID', help='specific PIH concepts (live)')
    g.add_argument('--list-checks', action='store_true')
    p.add_argument('--since', metavar='VERSION', help='with --unreleased: compare against this release, e.g. 1.8.46')
    p.add_argument('--baseline', metavar='OLD', help='with --export: only check concepts changed since this export')
    p.add_argument('--checks', default=','.join(CHECKS), help=f'comma-separated (default: {",".join(CHECKS)})')
    p.add_argument('--fail-on', choices=['error', 'warning', 'never'], default='never')
    p.add_argument('--summary-md', metavar='FILE')
    p.add_argument('--json', action='store_true')
    p.add_argument('--name-index', metavar='FILE|URL', default=NAME_INDEX_URL,
                   help='name uuid history for the name-uuid-history check (default: %(default)s)')
    a = p.parse_args(argv)

    if a.list_checks:
        for name, (_, desc) in CHECKS.items():
            print(f'{name:<16} {desc}')
        return 0
    if not (a.unreleased or a.export or a.concept):
        p.error('choose what to check: --unreleased, --export or --concept')
    checks = [c.strip() for c in a.checks.split(',') if c.strip()]
    unknown = [c for c in checks if c not in CHECKS]
    if unknown:
        p.error(f'unknown check(s): {", ".join(unknown)}. Known: {", ".join(CHECKS)}')

    try:
        if a.unreleased:
            version = a.since or get(f'{PIH}latest/')['id']
            cutoff, ids, notes = changed_since(version)
            print(f'Checking {len(ids)} PIH concept(s) changed since {version} ({cutoff[:16]}Z): '
                  f'{" ".join(ids) or "(none)"}', file=sys.stderr)
            ctx = load_live(ids, f'changed in the live PIH source since {version}')
            ctx.notes = notes
        elif a.export:
            ctx, _ = load_export(a.export, a.baseline)
        else:
            ctx = load_live(a.concept, 'PIH ' + ' '.join(a.concept))
        ctx.name_index_source = a.name_index
        findings = []
        for name in checks:
            findings.extend(CHECKS[name][0](ctx))
    except Exception as e:  # network, auth, bad file...
        print(f'ERROR: the release check could not run: {e}', file=sys.stderr)
        return 2

    if a.summary_md:
        with open(a.summary_md, 'w') as f:
            f.write(markdown(ctx, findings, checks) + '\n')
    if a.json:
        json.dump(findings, sys.stdout, indent=1)
        print()
    else:
        counts = {}
        for f in findings:
            counts[f"{f['severity']} {f['kind']}"] = counts.get(f"{f['severity']} {f['kind']}", 0) + 1
        print(f'Checked {len(ctx.scope)} concept(s): {ctx.label}')
        print('Summary:', ', '.join(f'{k}={v}' for k, v in sorted(counts.items())) or 'no problems found')
        for n in ctx.notes:
            print(f'NOTE    {n}')
        for f in sorted(findings, key=lambda f: (-SEVERITY[f['severity']], f['check'], sort_key(f['concept']))):
            print(f"{f['severity'].upper():<7} {f['check']}/{f['kind']}: {f['message']}")
    worst = max((SEVERITY[f['severity']] for f in findings), default=0)
    return 1 if a.fail_on != 'never' and worst >= SEVERITY[a.fail_on] else 0


if __name__ == '__main__':
    sys.exit(main())
