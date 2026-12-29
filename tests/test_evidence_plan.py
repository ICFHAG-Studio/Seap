import unittest
from copy import deepcopy

from pipeline import evidence_plan, flow


def request():
    execution = dict(method='manual', role='qa_engineer', scope=['src/records'],
                     resources=['test-slot'], capabilities=['records'],
                     conditions=['fixture-ready'], depends=[])
    return dict(
        schema=1, candidate=dict(commit='a'*40, tree='b'*40, engine='Python', target='records'),
        tasks={'import': dict(execution, checks=['Import']),
               'export': dict(execution, checks=['Export'])},
        interactions={'RoundTrip': dict(execution)},
        available=dict(roles={'qa_engineer': dict(methods=['manual'], scope=['src'],
                                                   capabilities=['records'])},
                       resources=['test-slot'], conditions={'fixture-ready': True}, completed={}),
    )


class EvidencePlan(unittest.TestCase):
    def test_pass_and_missing_interaction(self):
        data = request()
        original = deepcopy(data)
        result = evidence_plan.plan_verification(data)
        self.assertEqual(result['status'], 'READY')
        self.assertEqual(result['mode'], 'FULL')
        self.assertEqual(flow.scenarios(result['plan']), {'Import', 'Export', 'RoundTrip'})
        self.assertEqual(result['selected_checks'], ['Import', 'Export', 'RoundTrip'])
        self.assertEqual(data, original)
        data['interactions'] = {}
        with self.assertRaisesRegex(ValueError, 'interactions for groups'):
            evidence_plan.plan_verification(data)

    def test_each_executability_dimension_blocks(self):
        cases = {
            'method': 'ci', 'scope': ['src-copy/records'], 'resources': ['other-slot'],
            'capabilities': ['other'], 'role': 'reviewer', 'conditions': ['not-observed'],
            'depends': ['export'],
        }
        for field, value in cases.items():
            with self.subTest(field=field):
                data = request()
                data['tasks']['import'][field] = value
                result = evidence_plan.plan_verification(data)
                self.assertEqual(result['status'], 'BLOCKED')
                self.assertIn(field, result['preflight']['import']['blockers'])
                self.assertEqual(flow.scenarios(result['plan']), {'Import', 'Export', 'RoundTrip'})

    def test_dependency_needs_exact_observation_and_valid_graph(self):
        data = request()
        data['tasks']['import']['depends'] = ['export']
        pair = {key: data['candidate'][key] for key in ('commit', 'tree')}
        data['available']['completed']['export'] = dict(pair, verdict='PASS', source='observed')
        self.assertEqual(evidence_plan.plan_verification(data)['status'], 'READY')
        data['available']['completed']['export']['tree'] = 'c'*40
        self.assertEqual(evidence_plan.plan_verification(data)['status'], 'BLOCKED')
        for deps in (['absent'], ['import'], ['export']):
            with self.subTest(deps=deps):
                malformed = deepcopy(data)
                malformed['tasks']['export']['depends'] = deps
                with self.assertRaisesRegex(ValueError, 'dependenc'):
                    evidence_plan.plan_verification(malformed)

    def test_reject_unsafe_or_ambiguous_declarations(self):
        for scope in (['src/../other'], ['C:/outside'], ['src/*'], ['src\\records'], ['src/CON'], ['src//records']):
            with self.subTest(scope=scope):
                data = request()
                data['tasks']['import']['scope'] = scope
                with self.assertRaisesRegex(ValueError, 'scope'):
                    evidence_plan.plan_verification(data)
        data = request()
        data['tasks']['import']['checks'] = ['RoundTrip']
        with self.assertRaisesRegex(ValueError, 'distinct identifier'):
            evidence_plan.plan_verification(data)
        data = request()
        data['tasks']['import']['waiver'] = True
        with self.assertRaisesRegex(ValueError, 'task import'):
            evidence_plan.plan_verification(data)
