import json
import os
import tempfile
import unittest

import classify_github
import combine

AREAS = {'ticket_keys': {'HAI': 'Haiti', 'TRUNK': 'Upstream'},
         'repos': [['importer', 'Haiti'], ['^openmrs/', 'Upstream']],
         'default': 'Platform'}


class AreaForTest(unittest.TestCase):
    def test_ticket_key_beats_repo(self):
        self.assertEqual(classify_github.area_for('openmrs/core', 'HAI-12 fix', AREAS), 'Haiti')

    def test_repo_pattern(self):
        self.assertEqual(classify_github.area_for('openmrs/core', 'tidy up', AREAS), 'Upstream')

    def test_unknown_key_falls_back_to_repo_then_default(self):
        self.assertEqual(classify_github.area_for('PIH/importer-x', 'ZZ-1', AREAS), 'Haiti')
        self.assertEqual(classify_github.area_for('PIH/other', 'ZZ-1', AREAS), 'Platform')


class ClassifyTest(unittest.TestCase):
    def test_counts_and_skips_own_reviews(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'commits'))
            json.dump([{'repository': {'nameWithOwner': 'openmrs/core'}, 'title': 'TRUNK-1 x'}],
                      open(os.path.join(d, 'gh-prs-authored.json'), 'w'))
            json.dump([{'repository': {'nameWithOwner': 'PIH/a'}, 'author': {'login': 'Me'}},
                       {'repository': {'nameWithOwner': 'PIH/importer'}, 'author': {'login': 'other'}}],
                      open(os.path.join(d, 'gh-prs-reviewed.json'), 'w'))
            commit = {'repository': {'fullName': 'PIH/importer'}, 'sha': 'a',
                      'commit': {'message': 'x\nbody', 'committer': {'date': '2026-01-02T00:00:00Z'}}}
            json.dump([commit, commit, dict(commit, sha='b')],
                      open(os.path.join(d, 'commits', 'commits-2026-01.json'), 'w'))
            out = classify_github.classify(d, 'me', '2026', AREAS)
        self.assertEqual(out['PRs written'], {'Upstream': 1})
        self.assertEqual(out['PRs reviewed'], {'Haiti': 1})
        self.assertEqual(out['Commits'], {'Haiti': 2})
        self.assertEqual(out['Commit days'], {'Haiti': 1})


class CombineTest(unittest.TestCase):
    def test_kinds_weigh_equally_whatever_the_volume(self):
        out = combine.combine({
            'Delivery': {'Commits': {'A': 1000}},
            'Review & consulting': {'Comments': {'B': 3}},
        })
        self.assertEqual(out['estimate'], {'A': 50, 'B': 50})

    def test_empty_measures_and_kinds_are_skipped(self):
        out = combine.combine({
            'Delivery': {'Tickets': {'A': 3, 'B': 1}, 'Commit days': {}},
            'Planning & coordination': {'Docs': {}},
        })
        self.assertEqual(out['estimate'], {'A': 75, 'B': 25})
        self.assertIn('Delivery / Commit days', out['skipped'])
        self.assertIn('Planning & coordination', out['skipped'])
        self.assertEqual(out['measures_used'], {'Delivery': ['Tickets']})

    def test_measures_within_a_kind_average(self):
        out = combine.combine({'Delivery': {'x': {'A': 1}, 'y': {'B': 1}}})
        self.assertEqual(out['kinds']['Delivery'], {'A': 50, 'B': 50})


if __name__ == '__main__':
    unittest.main()
