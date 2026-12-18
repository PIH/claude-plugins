"""Tests for ocl_name_index.py. No network. Run: python3 -I -m unittest discover -s <scripts dir> -p 'test_*.py'"""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ocl_name_index as ni  # noqa: E402

# A metadatasharing package as XStream writes it: the concept is written once, then referred to by id. The first name
# is voided (as 13277's "P-aminosalicylic acid" was in 2022).
MDS_XML = """<list>
  <org.openmrs.Concept id="2" uuid="71107AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA">
    <names class="set" id="3">
      <org.openmrs.ConceptName id="4" uuid="7159BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB">
        <concept reference="2"/>
        <name>P-aminosalicylic acid</name>
        <voided>true</voided>
      </org.openmrs.ConceptName>
      <org.openmrs.ConceptName id="5" uuid="107644BBBBBBBBBBBBBBBBBBBBBBBBBBBBBB">
        <concept reference="2"/>
        <name>PAS</name>
        <voided>false</voided>
      </org.openmrs.ConceptName>
    </names>
  </org.openmrs.Concept>
  <org.openmrs.ConceptName reference="4"/>
  <org.openmrs.ConceptName id="9" uuid="inline-name">
    <concept class="org.openmrs.ConceptNumeric" id="10" uuid="INLINE-CONCEPT"/>
    <name>Inline</name>
  </org.openmrs.ConceptName>
</list>"""


def mds_zip(xml=MDS_XML):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('header.xml', '<header/>')
        z.writestr('metadata.xml', xml)
    return buf.getvalue()


def ocl_zip(version, concepts):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('export.json', json.dumps({'id': version, 'concepts': concepts, 'mappings': []}))
    return buf.getvalue()


def ocl_concept(cid, uuid, names, source='/orgs/PIH/sources/PIH/'):
    return {'id': cid, 'external_id': uuid, 'url': f'{source}concepts/{cid}/',
            'names': [{'name': n, 'external_id': u} for n, u in names]}


class Reading(unittest.TestCase):
    def test_mds_package_names_include_voided_ones_and_resolve_references(self):
        rows = ni.names_in_file(mds_zip(), 'MDS Medication-136')
        self.assertEqual(sorted(rows), [
            ('107644bbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', '71107aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', '-', 'MDS Medication-136', 'PAS'),
            ('7159bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', '71107aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', '-', 'MDS Medication-136',
             'P-aminosalicylic acid'),
            ('inline-name', 'inline-concept', '-', 'MDS Medication-136', 'Inline'),
        ])

    def test_ocl_export_names_with_pih_ids_and_other_sources(self):
        data = ocl_zip('1.0.0', [ocl_concept('13277', '71107AAA', [('PAS', 'N1')]),
                                 ocl_concept('71107', 'CIEL-C', [('PAS', 'N2')], '/orgs/CIEL/sources/CIEL/'),
                                 ocl_concept('99', '', [('No uuid', 'N3')])])
        self.assertEqual(ni.names_in_file(data, '1.0.0'),
                         [('n1', '71107aaa', '13277', '1.0.0', 'PAS'), ('n2', 'ciel-c', '-', '1.0.0', 'PAS')])

    def test_labels(self):
        self.assertEqual(ni.label_for('a/orgs_PIH_sources_PIH_1.8.51_2026-11-06_154101.zip'), '1.8.51')
        self.assertEqual(ni.label_for('a/PIH_PIHEMR_Concepts_v1.0.3_autoexpand-1.0.3.2023-08-23_150514.zip'), '1.0.3')
        self.assertEqual(ni.label_for('a/PIH_PIH_v1.6.25.2026-01-26_205740.zip'), '1.6.25')
        self.assertEqual(ni.label_for('configuration/pih/concepts/Medication-136.zip', mds_zip()), 'MDS Medication-136')


class IndexFile(unittest.TestCase):
    def test_add_keeps_first_seen_fills_pih_ids_and_round_trips(self):
        idx = ni.Index()
        self.assertEqual(idx.add(ni.names_in_file(mds_zip(), 'MDS Medication-136')), 3)
        later = ocl_zip('1.0.0', [ocl_concept('13277', '71107AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA',
                                              [('PAS', '107644BBBBBBBBBBBBBBBBBBBBBBBBBBBBBB')])])
        self.assertEqual(idx.add(ni.names_in_file(later, '1.0.0')), 0)
        idx.fill_pih_ids()
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'i.tsv')
            idx.write(path)
            again = ni.Index.read(path).by_name_uuid()
        voided = again['7159bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb']
        self.assertEqual(voided, [{'concept_uuid': '71107aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', 'pih': '13277',
                                   'first_seen': 'MDS Medication-136', 'name': 'P-aminosalicylic acid'}])


class GitHistory(unittest.TestCase):
    """build walks every version of every export file in a pihemr-like repo, deleted ones included."""

    def git(self, *args):
        subprocess.run(['git', '-C', self.repo, *args], check=True, capture_output=True)

    def commit(self, path, data, msg):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'wb') as f:
            f.write(data)
        self.git('add', '-A')
        self.git('commit', '-q', '-m', msg)

    def test_build_and_add(self):
        with tempfile.TemporaryDirectory() as d:
            self.repo = os.path.join(d, 'pihemr')
            os.makedirs(self.repo)
            self.git('init', '-q', '-b', 'master')
            self.git('config', 'user.email', 'test@example.org')
            self.git('config', 'user.name', 'test')
            self.commit('configuration/pih/concepts/Medication-136.zip', mds_zip(), 'mds')
            self.commit('configuration/ocl/PIH_PIH_v1.0.0.2023-08-17_1.zip',
                        ocl_zip('1.0.0', [ocl_concept('13277', '71107AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA',
                                                    [('PAS', '107644BBBBBBBBBBBBBBBBBBBBBBBBBBBBBB')])]), 'ocl 1')
            os.remove(os.path.join(self.repo, 'configuration/ocl/PIH_PIH_v1.0.0.2023-08-17_1.zip'))
            self.commit('content/configuration/backend_configuration/ocl/orgs_PIH_sources_PIH_1.8.46_2026-11-01_1.zip',
                        ocl_zip('1.8.46', [ocl_concept('20001', 'C2', [('New', 'N-NEW')])]), 'ocl 2')
            self.commit('README.md', b'not an export', 'other')
            out = os.path.join(d, 'index.tsv')
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(ni.main(['build', '--repo', self.repo, '--ref', 'master', '-o', out]), 0)
            got = ni.Index.read(out).by_name_uuid()
            self.assertEqual(got['7159bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'][0]['pih'], '13277')  # from the deleted export
            self.assertEqual(got['n-new'][0]['first_seen'], '1.8.46')

            new = os.path.join(d, 'orgs_PIH_sources_PIH_1.8.47_2026-11-04_1.zip')
            with open(new, 'wb') as f:
                f.write(ocl_zip('1.8.47', [ocl_concept('21797', 'C3', [('PAS', 'N-PAS')])]))
            with redirect_stderr(io.StringIO()):
                self.assertEqual(ni.main(['add', new, '--index', out]), 0)
            # Committing the added file and then syncing reads nothing new; a hand-committed export is picked up.
            os.replace(new, os.path.join(self.repo, 'content/configuration/backend_configuration/ocl',
                                         os.path.basename(new)))
            self.git('add', '-A')
            self.git('commit', '-q', '-m', 'ocl 3 via the Action')
            self.commit('content/configuration/backend_configuration/ocl/orgs_PIH_sources_PIH_1.8.48_2026-11-05_1.zip',
                        ocl_zip('1.8.48', [ocl_concept('21798', 'C4', [('By hand', 'N-HAND')])]), 'ocl 4 by hand')
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(ni.main(['sync', '--repo', self.repo, '--index', out]), 0)
            self.assertIn('read 1 export file version(s)', err.getvalue())
            self.assertEqual(ni.Index.read(out).by_name_uuid()['n-hand'][0]['pih'], '21798')
            out_text = io.StringIO()
            with redirect_stdout(out_text):
                ni.main(['lookup', 'N-PAS', 'nope', '--index', out])
            self.assertIn('PIH 21797 first seen 1.8.47', out_text.getvalue())
            self.assertIn('nope\tnot in the index', out_text.getvalue())


if __name__ == '__main__':
    unittest.main()
