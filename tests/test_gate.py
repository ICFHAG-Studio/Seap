import copy
import json
import tempfile
import unittest
from pathlib import Path

from pipeline import flow


class Gate(unittest.TestCase):
    def test_legacy_cannot_approve(self):
        rev = dict(commit='a'*40, tree='b'*40, tasks=['import', 'export'])
        data = dict(**rev, ready=rev['tasks'], review=rev, qa=rev, build='PASS',
                    verdict='APPROVE', required=['Import'], results={'Import': 'PASS'})
        self.assertEqual(flow.verify(data), 'BLOCKED')

    def test_coverage(self):
        self.assertTrue(hasattr(flow, 'assess'))
        plan = flow.load(Path('docs/examples/plan.json'))
        report = flow.load(Path('docs/examples/report.json'))
        def check(expected, data=report, spec=plan):
            self.assertEqual(flow.assess(spec, data)[0], expected)
        check('NOT RUN')
        report['results']['ImportThenExport'] = 'PASS'
        check('PASS')
        check('NOT RUN', report | {'results': {'Import': 'PASS'}})
        check('BLOCKED', report | {'required': ['Import']})
        check('BLOCKED', spec=plan | {'interactions': []})
        check('BLOCKED', spec=plan | {'commit': 'c'*40})
        check('BLOCKED', report | {'qa': report['qa'] | {'binary': 'd'*64}})
        check('FAIL', report | {'qa': None, 'build': report['build'] | {'status': 'FAIL'}})
        check('FAIL', report | {'incidents': ['Ensure condition failed']})
        check('FAIL', report | {'results': {'Import': 'FAIL'}})
        check('BLOCKED', report | {'review': None})
        check('BLOCKED', report | {'ready': ['import']})

    def test_duplicate(self):
        self.assertTrue(hasattr(flow, 'load'))
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / 'result.json'
            f.write_text('{"results":{"Import":"FAIL","Import":"PASS"}}')
            with self.assertRaises(ValueError):
                flow.load(f)
