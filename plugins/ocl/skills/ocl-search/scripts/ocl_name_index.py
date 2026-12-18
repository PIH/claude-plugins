#!/usr/bin/env python3
"""Build and update the PIH concept name uuid history: every concept name uuid servers have been given, and the concept
it was on. Read by ocl_release_check.py's name-uuid-history check (UHM-9724). Read-only except for the index file.

Why: concept_name.uuid is unique across every row on a server, voided names and names of retired concepts included.
OCL doesn't keep voided names, so a uuid that was once on another concept (UHM-9656: a CIEL clone reused a name uuid
voided on 13277 in 2022) can't be seen in OCL. Servers got their names from two kinds of file, both kept in PIH/pihemr's
git history, so the history is the list:
  - OCL exports (configuration/ocl, content/configuration/backend_configuration/ocl), 2023 on. Retired concepts and
    their names are included.
  - metadatasharing packages (configuration/pih/concepts), before OCL. These include voided names.
Names that reached servers some other way (CIEL SQL loads, edits made directly on a server) aren't in either, so this
can't be complete; the pihemr load test and each server's import remain the backstop.

Index file: text, one line per (name uuid, concept uuid) pair, sorted, so diffs show only what a release added:
  <name uuid>\t<concept uuid>\t<PIH id or ->\t<first seen in>\t<name>
uuids are lower-cased (MySQL compares them case-insensitively). Then a `#read <git blob id>` line for each export file
version already read, so `sync` only reads new ones.

Usage:
  build --repo PIHEMR_CHECKOUT [--ref origin/master] -o INDEX    a new index from every export and package in the
                                                                    repo's history (about 15 minutes, 3 GB of history)
  sync --repo PIHEMR_CHECKOUT [--ref HEAD] --index INDEX            add the export file versions in the history that
                                                                    the index hasn't read yet (e.g. committed by hand).
                                                                    Works in a blob-less clone (--filter=blob:none):
                                                                    git fetches only the blobs read.
  add EXPORT [EXPORT ...] --index INDEX                             add export files (OCL zip / export.json, or an MDS
                                                                    zip), e.g. a new release before it's committed
  lookup UUID [UUID ...] --index INDEX                              print what the index knows about name uuids
The release check skips names already in the index on the same concept, so check an export BEFORE adding it.
Run with `python3 -I`.
"""
import argparse
import hashlib
import io
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile

EXPORT_DIRS = ('configuration/ocl', 'content/configuration/backend_configuration/ocl', 'configuration/pih/concepts')
HEADER = '# PIH concept name uuid history (UHM-9724). Built by ocl_name_index.py in PIH/claude-plugins; do not edit.\n' \
         '# name_uuid\tconcept_uuid\tpih_id\tfirst_seen\tname\n'


# ---------------------------------------------------------------- reading exports

def names_in_ocl_export(d, label):
    """(name uuid, concept uuid, PIH id, source, name) for every name in an OCL export dict. Collection exports (the
    2023 PIH_PIHEMR_Concepts ones) also hold CIEL and other sources' concepts; those reached servers too."""
    for c in d.get('concepts') or []:
        cuuid = (c.get('external_id') or '').lower()
        if not cuuid:
            continue  # the importer would give it a random uuid: nothing to clash with
        pih = c['id'] if '/sources/PIH/' in (c.get('url') or c.get('version_url') or '/sources/PIH/') else '-'
        for n in c.get('names') or []:
            u = (n.get('external_id') or '').lower()
            if u:
                yield u, cuuid, pih, label, n.get('name') or ''


def names_in_mds_package(xml_bytes, label):
    """(name uuid, concept uuid, '-', source, name) for every ConceptName in a metadatasharing package's metadata.xml,
    voided ones included. XStream writes each object once, then refers to it by id."""
    root = ET.fromstring(xml_bytes)
    by_id = {e.get('id'): e for e in root.iter() if e.get('id') is not None}
    for e in root.iter():
        if 'org.openmrs.ConceptName' not in (e.tag, e.get('class')) or not e.get('uuid'):
            continue
        c = e.find('concept')
        if c is not None and c.get('reference') is not None:
            c = by_id.get(c.get('reference'))
        cuuid = (c.get('uuid') or '').lower() if c is not None else ''
        if cuuid:
            yield e.get('uuid').lower(), cuuid, '-', label, (e.findtext('name') or '')


def names_in_file(data, label):
    """Names in one export file's bytes: an OCL zip, an OCL export.json, or a metadatasharing zip."""
    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            files = z.namelist()
            if 'metadata.xml' in files:
                return list(names_in_mds_package(z.read('metadata.xml'), label))
            j = next((n for n in files if n.endswith('.json')), None)
            if j is None:
                raise ValueError(f'{label}: no export .json or metadata.xml in the zip')
            return list(names_in_ocl_export(json.loads(z.read(j)), label))
    return list(names_in_ocl_export(json.loads(data), label))


def label_for(path, data=None):
    """A short label: the OCL version (e.g. 1.8.51) or the package file name (e.g. MDS Medication-136)."""
    base = path.rsplit('/', 1)[-1]
    m = re.search(r'[_v-](\d+\.\d+\.\d+)[._]', base)
    if m:
        return m.group(1)
    if base.endswith('.zip') and data is not None:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if 'metadata.xml' in z.namelist():
                    return 'MDS ' + base[:-4]
        except zipfile.BadZipFile:
            pass
    return base


# ---------------------------------------------------------------- the index

class Index:
    def __init__(self):
        self.rows = {}  # (name uuid, concept uuid) -> [pih id, first seen, name]
        self.read_blobs = set()  # git blob ids of the export files already read

    def add(self, rows):
        added = 0
        for u, cu, pih, seen, name in rows:
            row = self.rows.get((u, cu))
            if row is None:
                self.rows[(u, cu)] = [pih, seen, name]
                added += 1
            elif row[0] == '-' and pih != '-':
                row[0] = pih
        return added

    def fill_pih_ids(self):
        """Give MDS-only rows the PIH id their concept has in an OCL export."""
        pih_of = {cu: r[0] for (u, cu), r in self.rows.items() if r[0] != '-'}
        for (u, cu), r in self.rows.items():
            if r[0] == '-' and cu in pih_of:
                r[0] = pih_of[cu]

    def write(self, path):
        with open(path, 'w') as f:
            f.write(HEADER)
            for (u, cu), (pih, seen, name) in sorted(self.rows.items()):
                f.write(f'{u}\t{cu}\t{pih}\t{seen}\t{clean(name)}\n')
            for b in sorted(self.read_blobs):
                f.write(f'#read {b}\n')

    @classmethod
    def read(cls, f):
        """From a path or an open text file."""
        if isinstance(f, str):
            with open(f) as fh:
                return cls.read(fh)
        idx = cls()
        for line in f:
            if line.startswith('#read '):
                idx.read_blobs.add(line.split()[1])
            if line.startswith('#') or not line.strip():
                continue
            u, cu, pih, seen, name = (line.rstrip('\n').split('\t') + [''] * 5)[:5]
            idx.rows[(u, cu)] = [pih, seen, name]
        return idx

    def by_name_uuid(self):
        out = {}
        for (u, cu), (pih, seen, name) in self.rows.items():
            out.setdefault(u, []).append({'concept_uuid': cu, 'pih': pih, 'first_seen': seen, 'name': name})
        return out


def blob_id(data):
    """The git blob id of these bytes (what `git hash-object` prints)."""
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def clean(s):
    return re.sub(r'[\t\r\n]+', ' ', s or '')


# ---------------------------------------------------------------- git history

def git(repo, *args):
    return subprocess.run(['git', '-C', repo, *args], check=True, capture_output=True).stdout


def history_blobs(repo, ref):
    """(date, blob, path) for each distinct export file version in `ref`'s history, oldest first."""
    # --no-renames: rename detection reads file contents, which a blob-less clone would download one by one
    out = git(repo, 'log', ref, '--raw', '--no-renames', '--no-abbrev', '--format=C %ad', '--date=short', '--reverse',
              '--',
              *EXPORT_DIRS).decode()
    seen, blobs, date = set(), [], ''
    for line in out.splitlines():
        if line.startswith('C '):
            date = line[2:].strip()
        elif line.startswith(':'):
            meta, path = line.split('\t', 1)
            blob = meta.split()[3]
            if set(blob) != {'0'} and blob not in seen and re.search(r'\.(zip|json)$', path):
                seen.add(blob)
                blobs.append((date, blob, path.split('\t')[-1]))
    return blobs


def sync(idx, repo, ref, log=sys.stderr):
    """Read the export file versions in `ref`'s history that `idx` hasn't read yet."""
    blobs = [b for b in history_blobs(repo, ref) if b[1] not in idx.read_blobs]
    for i, (date, blob, path) in enumerate(blobs, 1):
        data = git(repo, 'cat-file', 'blob', blob)
        idx.read_blobs.add(blob)
        try:
            rows = names_in_file(data, label_for(path, data))
        except (ValueError, ET.ParseError, json.JSONDecodeError, zipfile.BadZipFile, KeyError) as e:
            print(f'  skipped {path} @ {blob[:8]}: {e}', file=log)
            continue
        added = idx.add(rows)
        if added or i % 100 == 0:
            print(f'  [{i}/{len(blobs)}] {date} {path}: +{added}', file=log)
    idx.fill_pih_ids()
    return len(blobs)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('build')
    b.add_argument('--repo', required=True, help='a PIH/pihemr checkout (full history)')
    b.add_argument('--ref', default='origin/master')
    b.add_argument('-o', '--output', required=True)
    sy = sub.add_parser('sync')
    sy.add_argument('--repo', required=True, help='a PIH/pihemr checkout (full history; blob-less is fine)')
    sy.add_argument('--ref', default='HEAD')
    sy.add_argument('--index', required=True)
    a = sub.add_parser('add')
    a.add_argument('exports', nargs='+')
    a.add_argument('--index', required=True)
    lk = sub.add_parser('lookup')
    lk.add_argument('uuids', nargs='+')
    lk.add_argument('--index', required=True)
    args = p.parse_args(argv)

    if args.cmd in ('build', 'sync'):
        idx = Index() if args.cmd == 'build' else Index.read(args.index)
        n = sync(idx, args.repo, args.ref)
        out = args.output if args.cmd == 'build' else args.index
        idx.write(out)
        print(f'read {n} export file version(s); {len(idx.rows)} name uuid/concept pairs, '
              f'{len(idx.by_name_uuid())} name uuids -> {out}', file=sys.stderr)
    elif args.cmd == 'add':
        idx = Index.read(args.index)
        for path in args.exports:
            with open(path, 'rb') as f:
                data = f.read()
            rows = names_in_file(data, label_for(path, data))
            if not rows:
                print(f'ERROR: no names found in {path}', file=sys.stderr)
                return 2
            idx.read_blobs.add(blob_id(data))  # so a later sync doesn't read it again once it's committed
            print(f'{path}: +{idx.add(rows)} pair(s)', file=sys.stderr)
        idx.fill_pih_ids()
        idx.write(args.index)
    else:
        found = Index.read(args.index).by_name_uuid()
        for u in args.uuids:
            for r in found.get(u.lower(), []) or [None]:
                print(f'{u}\t' + ('not in the index' if r is None else
                                  f"concept {r['concept_uuid']} PIH {r['pih']} first seen {r['first_seen']}: {r['name']}"))
    return 0


if __name__ == '__main__':
    sys.exit(main())
