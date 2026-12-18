"""Tests for ocl_release_check.py. No network. Run: python3 -I -m unittest discover -s <scripts dir> -p 'test_*.py'"""
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ocl_release_check as rc  # noqa: E402

PIH = rc.PIH


def concept(cid, uuid, names, version='1', retired=False):
    return {'id': cid, 'external_id': uuid, 'version': version, 'retired': retired, 'concept_class': 'Misc',
            'names': [{'name': n, 'locale': 'en', 'locale_preferred': i == 0, 'external_id': u}
                      for i, (n, u) in enumerate(names)]}


def mapping(mid, frm, map_type, to_code, to_source_url, to_concept_url=None, version='1', retired=False):
    return {'id': mid, 'from_concept_code': frm, 'from_concept_url': f'{PIH}concepts/{frm}/',
            'map_type': map_type, 'to_concept_code': to_code,
            'to_source_url': to_source_url, 'to_concept_url': to_concept_url, 'version': version, 'retired': retired}


def self_map(mid, cid):
    return mapping(mid, cid, 'SAME-AS', cid, PIH, f'{PIH}concepts/{cid}/')


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._orig_tok = rc.token
        rc.token = lambda: None  # no network
        self._orig_index = rc.NAME_INDEX_URL
        rc.NAME_INDEX_URL = self.name_index([('unrelated-name', 'unrelated-concept', '1', '1.0.0', 'Other')])

    def tearDown(self):
        rc.token = self._orig_tok
        rc.NAME_INDEX_URL = self._orig_index
        self.tmp.cleanup()

    def export(self, name, version, concepts, mappings, as_zip=False):
        d = {'id': version, 'concepts': concepts, 'mappings': mappings}
        path = os.path.join(self.tmp.name, name)
        if as_zip:
            with zipfile.ZipFile(path, 'w') as z:
                z.writestr('export.json', json.dumps(d))
        else:
            with open(path, 'w') as f:
                json.dump(d, f)
        return path

    def name_index(self, rows, name='index.tsv'):
        """An ocl_name_index.py file: rows of (name uuid, concept uuid, PIH id, first seen, name)."""
        path = os.path.join(self.tmp.name, name)
        with open(path, 'w') as f:
            f.write('# header\n' + ''.join('\t'.join(r) + '\n' for r in rows))
        return path

    def run_check(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rc.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class NameUuids(Base):
    def test_distinct_name_uuids_are_fine(self):
        e = self.export('e.json', '1.0', [concept('20001', 'C1', [('A', 'U1')]), concept('20002', 'C2', [('B', 'U2')])], [])
        code, out, _ = self.run_check('--export', e, '--checks', 'name-uuids', '--fail-on', 'error')
        self.assertEqual(code, 0)

    def test_same_name_uuid_on_two_concepts(self):
        e = self.export('e.json', '1.0', [concept('20001', 'C1', [('A', 'DUP')]), concept('20002', 'C2', [('B', 'DUP')])], [])
        code, out, _ = self.run_check('--export', e, '--checks', 'name-uuids', '--fail-on', 'error')
        self.assertEqual(code, 1)
        self.assertIn('dup-name-uuid', out)


class NameUuidHistory(Base):
    """UHM-9656 / UHM-9724: PIH 21797 was cloned from CIEL and kept CIEL's name uuids. One of them was already on
    servers as a name of 13277, voided in 2022, so OCL couldn't show it, and the import of 1.8.47-1.8.50 failed."""

    PAS_NAME = '7159BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB'
    C13277 = '71107aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'

    def setUp(self):
        super().setUp()
        self.index = self.name_index([
            (self.PAS_NAME.lower(), self.C13277, '13277', 'MDS Medication-136', 'P-aminosalicylic acid'),
            ('n-kept', 'c-kept', '20001', '1.8.1', 'Kept'),
        ], 'history.tsv')
        self.clone = concept('21797', 'NEW-21797-UUID', [('P-aminosalicylic acid', self.PAS_NAME)])

    def test_uhm_9656_clone_reusing_a_voided_name_uuid_is_an_error(self):
        ctx, _ = rc.load_export(self.export('1.8.47.json', '1.8.47', [self.clone], []), None)
        ctx.name_index_source = self.index
        findings = rc.check_name_uuid_history(ctx)
        self.assertEqual([(f['kind'], f['concept'], f['severity']) for f in findings],
                         [('name-uuid-used-before', '21797', 'error')])
        self.assertIn('PIH 13277', findings[0]['message'])
        self.assertIn('MDS Medication-136', findings[0]['message'])

    def test_uhm_9656_through_the_command_line_with_baseline(self):
        old = self.export('1.8.46.json', '1.8.46', [concept('20001', 'C-KEPT', [('Kept', 'N-KEPT')])], [])
        new = self.export('1.8.47.zip', '1.8.47', [concept('20001', 'C-KEPT', [('Kept', 'N-KEPT')]), self.clone],
                          [self_map('m1', '21797')], as_zip=True)
        code, out, _ = self.run_check('--export', new, '--baseline', old, '--name-index', self.index,
                                      '--fail-on', 'error')
        self.assertEqual(code, 1, out)
        self.assertIn('name-uuid-history/name-uuid-used-before', out)
        self.assertIn('Checked 1 concept(s)', out)

    def test_name_already_shipped_on_this_concept_is_not_reported_again(self):
        # Once 1.8.50 is in the history, 21797 has the name too: pihemr#776 freed the uuid on servers, and later edits
        # to 21797 must not keep failing on it.
        index = self.name_index([
            (self.PAS_NAME.lower(), self.C13277, '13277', 'MDS Medication-136', 'P-aminosalicylic acid'),
            (self.PAS_NAME.lower(), 'new-21797-uuid', '21797', '1.8.50', 'P-aminosalicylic acid')], 'after.tsv')
        ctx, _ = rc.load_export(self.export('1.8.51.json', '1.8.51', [self.clone], []), None)
        ctx.name_index_source = index
        self.assertEqual(rc.check_name_uuid_history(ctx), [])

    def test_same_concept_with_a_new_uuid_is_a_warning(self):
        index = self.name_index([('n-kept', 'old-uuid-of-20001', '20001', '1.6.26', 'Kept')], 'moved.tsv')
        ctx, _ = rc.load_export(self.export('e.json', '1.9', [concept('20001', 'NEW-UUID', [('Kept', 'N-KEPT')])], []),
                                None)
        ctx.name_index_source = index
        self.assertEqual([(f['kind'], f['severity']) for f in rc.check_name_uuid_history(ctx)],
                         [('concept-uuid-changed', 'warning')])

    def test_names_staying_on_their_own_concept_are_fine(self):
        same = concept('20001', 'C-KEPT', [('Kept, renamed', 'N-KEPT'), ('Brand new', 'N-NEW')])
        code, out, _ = self.run_check('--export', self.export('e.json', '1.9', [same], []), '--checks',
                                      'name-uuid-history', '--name-index', self.index, '--fail-on', 'error')
        self.assertEqual(code, 0, out)

    def test_unreadable_index_means_the_check_could_not_run(self):
        e = self.export('e.json', '1.9', [self.clone], [])
        for bad in (os.path.join(self.tmp.name, 'missing.tsv'), self.name_index([], 'empty.tsv')):
            code, _, err = self.run_check('--export', e, '--checks', 'name-uuid-history', '--name-index', bad)
            self.assertEqual(code, 2, bad)
            self.assertIn('could not run', err)


class MissingConcepts(Base):
    """1.8.66: concepts deleted from OCL left retired mappings in the export, and the OpenMRS import failed on them."""

    def setUp(self):
        super().setUp()
        self.lab_set = concept('21876', 'C1', [('Lab set', 'N1')])
        self.answer = concept('21879', 'C2', [('Resistant', 'N2')])

    def export_with(self, maps, version='1.1'):
        return self.export(f'{version}.json', version, [self.lab_set, self.answer], maps)

    def test_mapping_from_deleted_concept_is_an_error(self):
        orphan = mapping('47374', '21895', 'Q-AND-A', '21879', PIH, f'{PIH}concepts/21879/', retired=True)
        orphan['from_concept_url'] = ''  # what OCL exports once the concept is gone
        code, out, _ = self.run_check('--export', self.export_with([orphan]), '--checks', 'missing-concepts',
                                      '--fail-on', 'error')
        self.assertEqual(code, 1)
        self.assertIn('missing-concepts/from-missing', out)
        self.assertIn('mapping 47374 (retired)', out)

    def test_set_member_or_answer_that_is_not_a_concept_is_an_error(self):
        member = mapping('47217', '21876', 'CONCEPT-SET', '21896', PIH, None, retired=True)
        answer = mapping('47300', '21876', 'Q-AND-A', '21897', PIH, f'{PIH}concepts/21897/')
        code, out, _ = self.run_check('--export', self.export_with([member, answer]), '--checks', 'missing-concepts',
                                      '--fail-on', 'error')
        self.assertEqual(code, 1)
        self.assertEqual(out.count('missing-concepts/to-missing'), 2, out)

    def test_reference_terms_and_good_mappings_are_fine(self):
        maps = [self_map('m1', '21876'),
                mapping('m2', '21876', 'SAME-AS', '1817', PIH, None),  # PIH reference term, no concept: OK in OpenMRS
                mapping('m3', '21876', 'SAME-AS', 'L28.0', '/orgs/WHO/sources/ICD-10-WHO/', None),
                mapping('m4', '21876', 'CONCEPT-SET', '21879', PIH, f'{PIH}concepts/21879/')]
        for m in maps:
            m['from_concept_url'] = f'{PIH}concepts/21876/'
        code, out, _ = self.run_check('--export', self.export_with(maps), '--checks', 'missing-concepts',
                                      '--fail-on', 'error')
        self.assertEqual(code, 0, out)

    def test_baseline_scope_includes_mappings_of_deleted_concepts(self):
        old = self.export_with([], '1.0')
        orphan = mapping('47374', '21895', 'Q-AND-A', '21879', PIH, f'{PIH}concepts/21879/', retired=True)
        orphan['from_concept_url'] = ''
        code, out, _ = self.run_check('--export', self.export_with([orphan]), '--baseline', old, '--fail-on', 'error')
        self.assertEqual(code, 1, out)
        self.assertIn('from-missing', out)

    def test_live_deleted_concept_is_checked_through_its_retired_mappings(self):
        orphan = mapping('47374', '21895', 'Q-AND-A', '21879', PIH, f'{PIH}concepts/21879/', retired=True)
        orphan['from_concept_url'] = ''

        def fake_get(path):
            if path.startswith(f'{PIH}mappings/?fromConcept=21895&'):
                return [orphan]
            raise rc.urllib.error.HTTPError(path, 404, 'Not Found', None, None)  # 21895 is deleted
        orig = rc.get
        rc.get = fake_get
        self.addCleanup(lambda: setattr(rc, 'get', orig))
        ctx = rc.load_live(['21895'], 'test')
        findings = rc.check_missing_concepts(ctx)
        self.assertEqual([f['kind'] for f in findings], ['from-missing'])


class BaselineAndOutput(Base):
    def test_baseline_limits_scope_to_changed_concepts(self):
        unchanged = [concept('20001', 'C1', [('Known problem', 'OLD-DUP')]), concept('20003', 'C3', [('Same', 'OLD-DUP')])]
        old = self.export('old.json', '1.0', unchanged, [])
        new = self.export('new.zip', '1.1', unchanged + [concept('20002', 'C2', [('New one', 'N2')])],
                          [self_map('m2', '20002')], as_zip=True)
        md = os.path.join(self.tmp.name, 'summary.md')
        code, out, _ = self.run_check('--export', new, '--baseline', old, '--fail-on', 'error', '--summary-md', md)
        self.assertEqual(code, 0, out)  # the 20001/20003 duplicate is old, so not checked
        self.assertIn('Checked 1 concept(s)', out)
        with open(md) as f:
            self.assertIn('no errors', f.read())

    def test_changed_mapping_brings_its_concept_into_scope(self):
        c = concept('20001', 'C1', [('X', 'N1')])
        old = self.export('old.json', '1.0', [c], [self_map('m1', '20001')])
        new = self.export('new.json', '1.1', [c], [self_map('m1', '20001'), self_map('m2', '20001')])
        _, out, _ = self.run_check('--export', new, '--baseline', old)
        self.assertIn('Checked 1 concept(s)', out)

    def test_errors_and_usage(self):
        code, _, err = self.run_check('--export', os.path.join(self.tmp.name, 'missing.json'))
        self.assertEqual(code, 2)
        self.assertIn('could not run', err)
        with self.assertRaises(SystemExit):
            self.run_check('--export', 'x.json', '--checks', 'no-such-check')
        code, out, _ = self.run_check('--list-checks')
        self.assertEqual(code, 0)
        for name in rc.CHECKS:
            self.assertIn(name, out)


class UnreleasedIndexLag(Base):
    """--unreleased finds changes through OCL search, which lags writes by about 10-15 minutes."""

    CUTOFF = '2026-11-16T22:49:32Z'

    def fake_api(self, search, items):
        """search: {kind: [items search returns]}; items: {path: item} for direct fetches (else 404)."""
        def fake_get(path):
            if path == f'{PIH}1.8.59/':
                return {'created_on': self.CUTOFF}
            for kind in ('concepts', 'mappings'):
                if path.startswith(f'{PIH}{kind}/?'):
                    return search.get(kind, []) if 'page=1' in path else []
            if path in items:
                return items[path]
            raise rc.urllib.error.HTTPError(path, 404, 'Not Found', None, None)
        self._orig_get = rc.get
        rc.get = fake_get
        self.addCleanup(lambda: setattr(rc, 'get', self._orig_get))

    def test_new_mappings_missing_from_search_are_found_by_probing(self):
        old = {'id': '47051', 'from_concept_code': '20731', 'version_updated_on': '2026-11-16T21:53:27Z'}
        new = {'id': '47053', 'from_concept_code': '11625', 'version_updated_on': '2026-11-17T15:01:49Z'}
        self.fake_api({'concepts': [], 'mappings': [old]}, {f'{PIH}mappings/47053/': new})  # 47052 is a gap
        now = rc.parse_time('2026-11-17T16:00:00Z')
        _, ids, notes = rc.changed_since('1.8.59', now=now)
        self.assertEqual(ids, ['11625'])
        self.assertEqual(len(notes), 1)
        self.assertIn("weren't in OCL's search index yet", notes[0])
        self.assertIn('above 47051', notes[0])

    def test_recent_change_warns_about_index_lag(self):
        fresh = {'id': '6964', 'version_updated_on': '2026-11-17T14:34:11Z'}
        self.fake_api({'concepts': [fresh], 'mappings': []}, {})
        _, ids, notes = rc.changed_since('1.8.59', now=rc.parse_time('2026-11-17T14:40:00Z'))
        self.assertEqual(ids, ['6964'])
        self.assertTrue(any('minute(s) old' in n for n in notes), notes)
        _, _, notes = rc.changed_since('1.8.59', now=rc.parse_time('2026-11-17T16:00:00Z'))
        self.assertEqual(notes, [])

    def test_already_released_items_found_by_probing_are_ignored(self):
        search = {'mappings': [{'id': '100', 'from_concept_code': '1', 'version_updated_on': '2026-01-01T00:00:00Z'}]}
        self.fake_api(search, {f'{PIH}mappings/101/': {'id': '101', 'from_concept_code': '2',
                                                       'version_updated_on': '2026-11-01T00:00:00Z'}})
        _, ids, notes = rc.changed_since('1.8.59', now=rc.parse_time('2026-11-17T16:00:00Z'))
        self.assertEqual((ids, notes), ([], []))


if __name__ == '__main__':
    unittest.main()
