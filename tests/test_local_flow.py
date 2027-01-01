"""Local mode through stock Hermes discovery, disposable board and own processes."""
from contextlib import closing
import json
import os
from pathlib import Path
from queue import Queue
import shutil
import sqlite3
import subprocess
import sys
from threading import Thread
import unittest
from unittest.mock import patch

from pipeline import config, flow, resource_queue
from pipeline.config import DEFAULTS
from integrations.hermes.coordination import local
import test_hermes_flow as fixture


def loader():
    from hermes_cli.plugins import get_plugin_manager
    from tools.registry import registry

    manager = get_plugin_manager()
    manager.discover_and_load()
    entry = registry.get_entry('seap_flow', scope=manager.scope_key)
    if entry is None:
        raise AssertionError(f'Normal loader did not publish seap_flow: {manager.list_plugins()}')

    def call(action, **args):
        return json.loads(registry.dispatch('seap_flow', dict(args, action=action), scope=manager.scope_key))

    def veto(tool, **args):
        return manager.invoke_hook('pre_tool_call', tool_name=tool, args=args)

    return entry, call, veto


def source_process():
    from agent.kanban_stop import build_kanban_stop_nudge
    from gateway.session_kanban import _record_worker_result
    from hermes_cli.kanban_db_connect import connect_closing

    ctx = json.loads(sys.stdin.readline())
    with connect_closing(Path(ctx['db'])) as conn:
        fixture.bind_event(conn, ctx)
    entry, call, veto = loader()
    print(json.dumps(dict(loaded=entry.check_fn(), nudge=bool(build_kanban_stop_nudge()),
                          actions=entry.schema['parameters']['properties']['action']['enum'])), flush=True)
    for line in sys.stdin:
        args = json.loads(line)
        action = args.pop('action')
        if action == 'result':
            _record_worker_result(ctx, 0, 'scheduled')
            result = {'recorded': True}
        elif action == 'veto':
            with patch.dict(os.environ, args.pop('env', {})):
                result = {'veto': veto(args.pop('tool'), **args)}
        else:
            result = call(action, **args)
        print(json.dumps(dict(result, nudge=bool(build_kanban_stop_nudge()))), flush=True)


@unittest.skipUnless(os.getenv('SEAP_TEST_HERMES_ROOT'), 'opt in to disposable native Hermes')
class LocalFlowTest(unittest.TestCase):
    claim = fixture.FlowTest.claim
    env = fixture.FlowTest.env
    write_checkpoint = fixture.FlowTest.write_checkpoint
    snapshot = fixture.FlowTest.snapshot
    assert_refused = fixture.FlowTest.assert_refused
    start_process = fixture.FlowTest.start_process
    stop_process = staticmethod(fixture.FlowTest.stop_process)
    send = fixture.FlowTest.send

    def setUp(self):
        fixture.FlowTest.setUp(self)
        self.scratch = self.lab / 'board-workspaces'
        self.scratch.mkdir()
        self.holds = self.lab / 'holds.json'
        self.hold_state = dict(board='test', instance='fixture', task=self.source, run=self.run, holds=[])
        self.holds.write_text(json.dumps(self.hold_state), encoding='utf-8')
        self.plan = self.lab / 'plan.json'
        plan = dict(self.pair, schema=1, engine='test', target='test', tasks={'candidate-change': ['start', 'exhaust']},
                    interactions=[])
        self.plan.write_text(json.dumps(plan), encoding='utf-8')
        self.setup_settings(self.root)
        self.local_db, self.shared_db = self.setup_registry(self.workspace, self.pair['commit'])
        self.review_run = self.conn.execute('SELECT id FROM task_runs WHERE task_id=?', (self.review,)).fetchone()[0]
        self.config.update(mode='local_worker', local=dict(task=self.source, run=self.run, project_id=None,
                           kind='dir', branch=None, assigned=dict(path=str(self.workspace), **self.pair),
                           candidate=dict(path=str(self.workspace), **self.pair), evidence_only=False,
                           remaining_check='exhaust', condition='trigger verified', epic=self.epic, resolver='orchestrator',
                           resolver_root=str(self.scratch), holds=str(self.holds), review=dict(task=self.review,
                               run=self.review_run, profile='reviewer', plan=str(self.plan), pin=None)))
        self.approve(self.workspace)

    def approve(self, workspace, *, controller=fixture.ROOT):
        pin = subprocess.check_output([sys.executable, '-B', '-m', 'pipeline', '--project', str(workspace),
                                       '--harness', 'hermes', 'pin', str(self.plan)], cwd=controller,
                                      text=True, timeout=10).strip()
        self.review_metadata = dict(self.pair, verdict='APPROVE', pin=pin)
        self.conn.execute('UPDATE task_runs SET metadata=? WHERE id=?', (json.dumps(self.review_metadata), self.review_run))
        self.config['local']['review']['pin'] = pin

    def prior_controller(self):
        controller = self.lab / 'prior-controller'
        controller.mkdir()
        shutil.copyfile(fixture.ROOT / 'install.py', controller / 'install.py')
        for name in ('pipeline', 'installers', 'integrations', 'skills', 'docs/examples'):
            shutil.copytree(fixture.ROOT / name, controller / name, ignore=shutil.ignore_patterns('__pycache__'))
        # A synthetic earlier distribution with the same CLI and plan schema.
        revision = controller / 'pipeline/__init__.py'
        revision.write_text('__version__ = "0.0.99"\n', encoding='utf-8')
        with patch.object(config, 'ROOT', controller):
            fingerprint = config.distribution()
        self.assertNotEqual(fingerprint, config.distribution())
        return controller, dict(path=str(controller), distribution=fingerprint)

    def setup_settings(self, workspace):
        config = workspace / '.seap'
        config.mkdir(exist_ok=True)
        for name in ('seap.toml', 'features.toml'):
            shutil.copyfile(DEFAULTS / name, config / name)
        path = config / 'seap.toml'
        path.write_text(path.read_text(encoding='utf-8').replace('max_parallel_tasks = 3', 'max_parallel_tasks = 10'),
                        encoding='utf-8')

    def setup_registry(self, workspace, base):
        excludes = workspace / '.git/info/exclude'
        with excludes.open('a', encoding='utf-8') as stream:
            stream.write('\n/.seap/\n')
        self.setup_settings(workspace)
        local = workspace / '.seap/state/claims.db'
        local.parent.mkdir(parents=True)
        shared = workspace / '.git/seap-resources.db'
        flow.reserve(local, 'fixture', ['qa'], ['tracked.txt'], ['editor'], 3, base=base, run='seed', shared=shared)
        flow.release(local, 'fixture', 'seed', shared)
        return local, shared

    def profile(self, ctx, config=None):
        home = self.lab / ctx['profile']
        plugin = home / 'plugins/seap-flow'
        shutil.copytree(self.plugin, plugin, dirs_exist_ok=True)
        (home / 'config.yaml').write_text('plugins:\n  enabled: [seap-flow]\n  isolation: in_process\n', encoding='utf-8')
        file = plugin / 'enrollment.json'
        file.write_text(json.dumps(dict(config or self.config, profile=ctx['profile'])), encoding='utf-8')
        env = dict(self.env(ctx), HERMES_HOME=str(home), HERMES_KANBAN_WORKSPACES_ROOT=str(self.scratch))
        return file, env

    def start_source(self, config=None):
        ctx = self.source_context
        self.enrollment, env = self.profile(ctx, config)
        launcher = self.start_process('import sys; sys.stdin.read()')
        self.set_worker_pid(self.conn, self.source, launcher.pid, run_id=self.run, claim_lock=ctx['claim_lock'])
        script = (f'import sys,runpy; sys.path.insert(0,{str(Path(__file__).resolve().parent)!r}); '
                  f'runpy.run_path({str(Path(__file__).resolve())!r})["source_process"]()')
        proc = self.start_process(script, env=dict(os.environ, **env))
        self.send(proc, ctx)
        output = Queue()

        def read():
            for line in proc.stdout:
                output.put(line)
            output.put(None)

        Thread(target=read, daemon=True).start()

        def receive():
            line = output.get(timeout=35)
            self.assertIsNotNone(line, f'Source process exited: {proc.poll()}')
            return json.loads(line)

        def call(action, **args):
            self.send(proc, dict(args, action=action))
            return receive()

        return launcher, proc, call, receive()

    def resolver(self, target):
        ctx = self.claim(target, 'orchestrator')
        _, env = self.profile(ctx)
        with patch.dict(os.environ, env):
            # Match dispatcher order: resolve and persist scratch path, record launcher
            # PID, then bind the interpreter that runs the tool.
            from hermes_cli.kanban_db_workspace import resolve_workspace, set_workspace_path
            workspace = resolve_workspace(self.kb.get_task(self.conn, target), board='test')
            set_workspace_path(self.conn, target, workspace)
            os.environ['HERMES_KANBAN_WORKSPACE'] = str(workspace)
            env['HERMES_KANBAN_WORKSPACE'] = str(workspace)
            self.set_worker_pid(self.conn, target, os.getpid(), run_id=ctx['run_id'], claim_lock=ctx['claim_lock'])
            fixture.bind_event(self.conn, ctx)
        self.enterContext(patch.dict(os.environ, env))
        return loader()

    def enroll_successor(self):
        previous = self.run
        self.finish_source_run()
        self.config['local']['after_run'] = self.config['local'].pop('run')
        self.hold_state['after_run'] = self.hold_state.pop('run')
        self.holds.write_text(json.dumps(self.hold_state), encoding='utf-8')
        return previous

    def claim_source(self):
        self.source_context = self.claim(self.source, 'qa_engineer')
        self.run = self.source_context['run_id']
        self.event['identity']['run'] = str(self.run)
        self.write_checkpoint()

    def finish_source_run(self):
        # These fixture claims were never launched. Reclaim preserves the run
        # without spending the separate native block/unblock recurrence budget.
        self.assertIsNone(self.kb.get_task(self.conn, self.source).worker_pid)
        self.assertTrue(self.kb.reclaim_task(self.conn, self.source, reason='fixture history'))

    def test_successor_rejects_legacy_dispatcher_before_board_access(self):
        from integrations.hermes.coordination.runtime import Refused
        with self.assertRaisesRegex(Refused, 'after_run requires the reviewed Hermes 1.1.2'):
            local.LocalPolicy({'local': {'after_run': 42}}, None, None,
                              release=('1.1.1', '4f19896848cf7d09d934ec99c12f1c2e6c7de6ec'))

    def test_successor_is_task_local_and_holds_remain_bound_after_park(self):
        previous = self.enroll_successor()
        controller, binding = self.prior_controller()
        self.approve(self.workspace, controller=controller)
        self.config['local']['review']['controller'] = binding
        other = self.kb.create_task(self.conn, title='Unrelated running task', assignee='qa_engineer')
        other_run = self.claim(other, 'qa_engineer')['run_id']
        self.claim_source()
        self.assertLess(previous, other_run)
        self.assertLess(other_run, self.run)
        launcher, proc, call, hello = self.start_source()
        initial_enrollment = self.enrollment.read_bytes()
        self.assertTrue(hello['loaded'], hello)
        foreign = dict(HERMES_KANBAN_TASK=other, HERMES_KANBAN_RUN_ID=str(other_run))
        self.assertEqual(call('veto', tool='kanban_block', kind='capability', env=foreign)['veto'], [])
        self.assertEqual(call('veto', tool='kanban_block', kind='capability')['veto'][0]['action'], 'block')
        result = call('request', **self.params)
        self.assertEqual(result.get('status'), 'QUEUED', result)
        self.assertEqual(call('veto', tool='kanban_schedule', task_id=other)['veto'], [])
        self.assertEqual(call('veto', tool='kanban_schedule')['veto'][0]['action'], 'block')
        target = result['target']
        entry, resolve, _ = self.resolver(target)
        self.assertTrue(entry.check_fn())
        with patch.dict(os.environ, HERMES_KANBAN_TASK=self.epic):
            self.assertFalse(entry.check_fn())
            self.assert_refused(resolve, 'accept')
        with patch.dict(os.environ, HERMES_KANBAN_CLAIM_LOCK='wrong claim'):
            self.assertFalse(entry.check_fn())
            self.assert_refused(resolve, 'accept')
        stale_hold = dict(self.hold_state, after_run=other_run)
        self.holds.write_text(json.dumps(stale_hold), encoding='utf-8')
        self.assertIn('Local hold', self.assert_refused(resolve, 'accept')['error'])
        self.holds.write_text(json.dumps(self.hold_state), encoding='utf-8')
        self.assertEqual(resolve('accept').get('status'), 'ACCEPTED')
        self.assertEqual(call('park', **self.params).get('status'), 'scheduled')
        self.assertTrue(call('result')['recorded'])
        for child in (proc, launcher):
            child.stdin.close()
            self.assertEqual(child.wait(timeout=10), 0)
        self.assertIsNone(self.kb.get_task(self.conn, self.source).current_run_id)
        self.assertTrue(entry.check_fn(), 'resolver must derive the same run after park cleared current_run_id')
        self.holds.write_text(json.dumps(stale_hold), encoding='utf-8')
        answer = dict(verified=True, answer='fixture verified', evidence='fixture-only observation')
        self.assertIn('Local hold', self.assert_refused(resolve, 'resolve', **answer)['error'])
        self.holds.write_text(json.dumps(self.hold_state), encoding='utf-8')
        self.assertEqual(resolve('resolve', **answer).get('status'), 'ready')
        self.assertEqual(self.enrollment.read_bytes(), initial_enrollment)
        self.claim_source()
        self.assertFalse(entry.check_fn())
        self.assert_refused(resolve, 'resolve', **answer)

    def test_successor_cannot_skip_first_run_even_if_it_never_loaded(self):
        self.enroll_successor()
        self.claim_source()
        missed = self.run
        self.finish_source_run()
        self.claim_source()
        self.assertGreater(self.run, missed)
        _, _, call, hello = self.start_source()
        self.assertFalse(hello['loaded'], hello)
        self.assert_refused(call, 'request', **self.params)
        self.assertEqual(call('veto', tool='kanban_block', kind='capability')['veto'], [])
        # A missing run row cannot let the next generation take over while the
        # independent canonical claim event still witnesses the missed attempt.
        self.conn.execute('DELETE FROM task_runs WHERE id=?', (missed,))
        self.assert_refused(call, 'request', **self.params)

    def test_successor_fails_closed_on_history_or_enrollment_drift(self):
        previous = self.enroll_successor()
        self.claim_source()
        _, _, call, hello = self.start_source()
        self.assertTrue(hello['loaded'], hello)
        claim_event = self.conn.execute("SELECT id, payload FROM task_events WHERE task_id=? AND run_id=? AND kind='claimed'",
                                       (self.source, self.run)).fetchone()
        update_event = 'UPDATE task_events SET payload=? WHERE id=?'
        self.conn.execute(update_event, (json.dumps(dict(json.loads(claim_event[1]), source_status='review')), claim_event[0]))
        self.assert_refused(call, 'request', **self.params)
        self.conn.execute(update_event, (claim_event[1], claim_event[0]))
        self.conn.execute('UPDATE task_runs SET ended_at=NULL WHERE id=?', (previous,))
        self.assert_refused(call, 'request', **self.params)
        self.conn.execute('UPDATE task_runs SET ended_at=started_at WHERE id=?', (previous,))
        initial = self.enrollment.read_bytes()
        altered = json.loads(initial)
        altered['local']['run'] = self.run  # Cannot switch selector at runtime or supply both.
        self.enrollment.write_text(json.dumps(altered), encoding='utf-8')
        self.assertIn('enrollment changed', self.assert_refused(call, 'request', **self.params)['error'])
        self.enrollment.write_bytes(initial)
        self.assertEqual(call('request', **self.params).get('status'), 'QUEUED')
        self.enrollment.write_text(json.dumps(altered), encoding='utf-8')
        self.assertEqual(call('veto', tool='kanban_schedule')['veto'][0]['action'], 'block')

    def test_successor_rejects_ambiguous_or_foreign_anchor_at_startup(self):
        self.enroll_successor()
        self.claim_source()
        base = self.config['local']
        for selector in (dict(run=self.run), dict(after_run=self.review_run), dict(after_run=0)):
            with self.subTest(selector=selector):
                config = dict(self.config, local=dict(base, **selector))
                _, _, call, hello = self.start_source(config)
                self.assertFalse(hello['loaded'], hello)
                self.assert_refused(call, 'request', **self.params)

    def test_stock_loader_cycle(self):
        launcher, proc, call, hello = self.start_source()
        self.assertTrue(hello['loaded'], hello)
        self.assertTrue(hello['nudge'], hello)
        self.assertIn('request', hello['actions'])
        preview = call('preview', **self.params)
        self.assertIs(preview.get('preview_only'), False, preview)
        self.assertEqual(call('veto', tool='kanban_schedule')['veto'], [])
        self.assert_refused(call, 'request', checkpoint=str(self.file))
        result = call('request', **self.params)
        self.assertEqual(result.get('status'), 'QUEUED', result)
        target = result['target']
        self.assertNotEqual(target, self.epic)
        self.assertEqual(call('request', **self.params).get('target'), target)
        self.assertEqual(call('veto', tool='kanban_schedule')['veto'][0]['action'], 'block')
        self.assertEqual(call('veto', tool='kanban_block', task_id=self.epic, kind='capability')['veto'], [])
        self.assertEqual(call('veto', tool='kanban_unblock', task_id=self.source)['veto'], [])
        for drift in (dict(HERMES_KANBAN_RUN_ID=str(self.run + 1)), dict(HERMES_KANBAN_TASK=self.epic),
                      dict(HERMES_KANBAN_CLAIM_LOCK='stale'), dict(HERMES_KANBAN_BOARD='other'),
                      dict(HERMES_KANBAN_GOAL_MODE='1'), dict(HERMES_DELEGATED_CHILD_CONTEXT='1')):
            self.assertEqual(call('veto', tool='kanban_block', kind='capability', env=drift)['veto'], [], drift)
        self.assert_refused(call, 'park', **self.params)
        _, resolve, veto = self.resolver(target)
        self.assertEqual(veto('kanban_block', kind='capability'), [])
        self.assert_refused(resolve, 'request', **self.params)
        with patch.dict(os.environ, HERMES_KANBAN_WORKSPACE=str(self.workspace)):
            self.assert_refused(resolve, 'accept')
        self.conn.execute('INSERT INTO task_links(parent_id,child_id) VALUES (?,?)', (self.source, target))
        self.assert_refused(resolve, 'accept')
        self.conn.execute('DELETE FROM task_links WHERE parent_id=? AND child_id=?', (self.source, target))
        clear = self.holds.read_text(encoding='utf-8')
        self.holds.write_text(json.dumps(dict(self.hold_state, holds=['operator'])), encoding='utf-8')
        self.assert_refused(resolve, 'accept')
        self.holds.write_text(clear, encoding='utf-8')
        accepted = resolve('accept')
        self.assertEqual(accepted.get('status'), 'ACCEPTED', accepted)
        self.assertEqual(resolve('accept'), accepted)
        parked = call('park', **self.params)
        self.assertEqual(parked.get('status'), 'scheduled', parked)
        self.assertFalse(parked['nudge'])
        answer = dict(verified=True, answer='fixture verified', evidence='fixture-only observation')
        self.assert_refused(resolve, 'resolve', **answer)
        self.assertTrue(call('result')['recorded'])
        self.assert_refused(resolve, 'resolve', **answer)
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=10), 0)
        self.assert_refused(resolve, 'resolve', **answer)
        launcher.stdin.close()
        self.assertEqual(launcher.wait(timeout=10), 0)
        self.assert_refused(resolve, 'resolve', **dict(answer, verified=False))
        self.holds.unlink()
        self.assert_refused(resolve, 'resolve', **answer)
        self.holds.write_text(clear, encoding='utf-8')
        final = resolve('resolve', **answer)
        self.assertEqual(final.get('status'), 'ready', final)
        self.assertEqual(final.get('source'), self.source)
        self.assert_refused(resolve, 'resolve', **answer)
        self.assertEqual(self.kb.get_task(self.conn, self.epic).status, 'todo')
        self.assertNotEqual(self.claim(self.source, 'qa_engineer')['run_id'], self.run)

    def test_local_review_pin_holds_and_live_registries_deny_without_writes(self):
        _, _, call, _ = self.start_source()
        check = lambda: self.assert_refused(call, 'request', **self.params)
        for field, value in (('project', 'other-project'), ('board', 'other-board'), ('run', str(self.run + 1)),
                             ('task', self.epic), ('commit', '1' * len(self.pair['commit']))):
            with self.subTest(identity=field):
                original_id = self.event['identity'][field]
                self.event['identity'][field] = value
                self.write_checkpoint()
                check()
                self.event['identity'][field] = original_id
        self.event['condition'] = 'different condition'
        self.write_checkpoint()
        check()
        self.event['condition'] = self.config['local']['condition']
        self.write_checkpoint()
        capfile = self.root / '.seap/seap.toml'
        cap = capfile.read_text(encoding='utf-8')
        capfile.write_text(cap.replace('max_parallel_tasks = 10', 'max_parallel_tasks = 2'), encoding='utf-8')
        self.assertIn('capacity', check()['error'])
        capfile.write_text(cap, encoding='utf-8')
        candidate_cfg = self.workspace / '.seap/seap.toml'
        candidate_settings = candidate_cfg.read_text(encoding='utf-8')
        candidate_cfg.write_text(candidate_settings.replace('timeout_seconds = 3600', 'timeout_seconds = 1800'),
                                 encoding='utf-8')
        check()
        candidate_cfg.write_text(candidate_settings, encoding='utf-8')
        original = self.plan.read_text(encoding='utf-8')
        self.plan.write_text(original.replace('"exhaust"', '"other"'), encoding='utf-8')
        check()
        self.plan.write_text(original, encoding='utf-8')
        for metadata in ({}, dict(self.review_metadata, verdict='REQUEST_CHANGES'), dict(self.review_metadata, tree='stale')):
            self.conn.execute('UPDATE task_runs SET metadata=? WHERE task_id=?', (json.dumps(metadata), self.review))
            check()
        self.conn.execute('UPDATE task_runs SET metadata=? WHERE task_id=?', (json.dumps(self.review_metadata), self.review))
        self.conn.execute('DELETE FROM task_links WHERE parent_id=? AND child_id=?', (self.review, self.source))
        check()
        self.conn.execute('INSERT INTO task_links(parent_id,child_id) VALUES (?,?)', (self.review, self.source))
        for path in (self.local_db, self.shared_db):
            displaced = path.with_suffix('.saved')
            path.rename(displaced)
            check()
            self.assertFalse(path.exists())
            displaced.rename(path)
        flow.reserve(self.local_db, 'writer', ['qa'], ['tracked.txt'], [], 3)
        check()
        flow.release(self.local_db, 'writer')
        with closing(sqlite3.connect(self.shared_db)) as reg, reg:
            reg.execute('INSERT INTO slots VALUES (?,?)', ('editor', 'other-run'))
        check()
        with closing(sqlite3.connect(self.shared_db)) as reg, reg:
            reg.execute('DELETE FROM slots')
        resource_queue.request(self.shared_db, 'test-1', 'other', 'editor', str(self.workspace), apply=True)
        check()
        resource_queue.request(self.shared_db, 'test-1', 'other', 'editor', str(self.workspace), apply=True, cancel=True)
        self.assertEqual(call('request', **self.params).get('status'), 'QUEUED')
        self.enrollment.unlink()
        check()
        for tool in ('kanban_schedule', 'kanban_block'):
            self.assertEqual(call('veto', tool=tool)['veto'][0]['action'], 'block')
            self.assertEqual(call('veto', tool=tool, task_id=self.epic)['veto'], [])
            self.assertEqual(call('veto', tool=tool, env=dict(HERMES_KANBAN_CLAIM_LOCK='stale'))['veto'], [])

    def test_distinct_candidate_needs_both_clean_pinned_pairs(self):
        candidate = self.root / 'candidate'
        fixture.git(self.root, 'clone', '-q', str(self.workspace), str(candidate))
        _, candidate_shared = self.setup_registry(candidate, self.pair['commit'])
        (self.workspace / 'tracked.txt').write_text('evidence runner\n', encoding='utf-8')
        runner = fixture.commit(self.workspace)
        self.config['local'].update(assigned=dict(path=str(self.workspace), **runner),
                                    candidate=dict(path=str(candidate), **self.pair), evidence_only=True)
        self.approve(candidate)
        _, _, call, _ = self.start_source()
        for root in (self.workspace, candidate):
            untracked = root / 'untracked'
            untracked.touch()
            self.assert_refused(call, 'request', **self.params)
            untracked.unlink()
        with closing(sqlite3.connect(candidate_shared)) as reg, reg:
            reg.execute('INSERT INTO active_claims VALUES (?,?,?,?)', ('other-run', 'writer', '[]', 3))
        self.assert_refused(call, 'request', **self.params)
        with closing(sqlite3.connect(candidate_shared)) as reg, reg:
            reg.execute('DELETE FROM active_claims')
        self.assertEqual(call('request', **self.params).get('status'), 'QUEUED')
        (candidate / 'tracked.txt').write_text('changed clean pair\n', encoding='utf-8')
        fixture.commit(candidate)
        self.assert_refused(call, 'request', **self.params)

    def test_no_local_opt_in_is_preview_only_in_stock_loader(self):
        _, _, call, hello = self.start_source(dict(self.config, mode='worker'))
        self.assertEqual(hello['actions'], ['preview'])
        self.assertIs(call('preview', **self.params).get('preview_only'), True)
        self.assert_refused(call, 'request', **self.params)
        self.assertEqual(call('veto', tool='kanban_block', kind='capability')['veto'], [])

    def test_prior_controller_approval_requires_opt_in(self):
        controller, binding = self.prior_controller()
        current_pin = self.review_metadata['pin']
        self.approve(self.workspace, controller=controller)
        self.assertNotEqual(self.review_metadata['pin'], current_pin)
        _, _, call, _ = self.start_source()
        refused = self.assert_refused(call, 'request', **self.params)
        self.assertIn('Approved verification plan changed', refused['error'])
        self.config['local']['review']['controller'] = binding
        _, _, call, _ = self.start_source()
        result = call('request', **self.params)
        self.assertEqual(result.get('status'), 'QUEUED', result)
        _, accept, _ = self.resolver(result['target'])
        result = accept('accept')
        self.assertEqual(result.get('status'), 'ACCEPTED', result)

    def test_prior_controller_refuses_drift_without_board_writes(self):
        controller, binding = self.prior_controller()
        self.approve(self.workspace, controller=controller)
        self.config['local']['review']['controller'] = binding
        _, _, call, _ = self.start_source()
        check = lambda: self.assert_refused(call, 'request', **self.params)

        module = controller / 'pipeline/__init__.py'
        source = module.read_bytes()
        marker = self.lab / 'unexpected-import'
        module.write_text(f'from pathlib import Path\nPath({str(marker)!r}).touch()\n', encoding='utf-8')
        self.assertIn('distribution changed', check()['error'])
        self.assertFalse(marker.exists(), 'Unverified package was imported')
        module.write_bytes(source)

        bytecode = controller / 'pipeline/config.pyc'
        bytecode.touch()
        self.assertIn('source-only', check()['error'])
        bytecode.unlink()

        original_plan = self.plan.read_text(encoding='utf-8')
        self.plan.write_text(original_plan.replace('"engine": "test"', '"engine": "changed"'), encoding='utf-8')
        self.assertIn('Approved verification plan changed', check()['error'])
        self.plan.write_text(original_plan, encoding='utf-8')

        settings = self.workspace / '.seap/seap.toml'
        original_settings = settings.read_text(encoding='utf-8')
        settings.write_text(original_settings.replace('timeout_seconds = 3600', 'timeout_seconds = 1800'), encoding='utf-8')
        self.assertIn('Approved verification plan changed', check()['error'])
        settings.write_text(original_settings, encoding='utf-8')

        (self.workspace / 'untracked.txt').touch()
        self.assertIn('did not return a pin', check()['error'])
        (self.workspace / 'untracked.txt').unlink()
        result = call('request', **self.params)
        self.assertEqual(result.get('status'), 'QUEUED', result)

    def test_prior_controller_cli_ignores_foreign_import_path_and_times_out(self):
        controller, binding = self.prior_controller()
        self.approve(self.workspace, controller=controller)
        foreign = self.lab / 'foreign'
        foreign.mkdir()
        marker = self.lab / 'unexpected-sitecustomize'
        (foreign / 'sitecustomize.py').write_text(f'from pathlib import Path\nPath({str(marker)!r}).touch()\n',
                                                 encoding='utf-8')
        with patch.dict(os.environ, PYTHONPATH=str(foreign)):
            pin = local.controller_pin(controller, binding['distribution'], self.workspace, self.plan)
        self.assertEqual(pin, self.review_metadata['pin'])
        self.assertFalse(marker.exists())

        (controller / 'pipeline/__main__.py').write_text('import time\ntime.sleep(60)\n', encoding='utf-8')
        with patch.object(config, 'ROOT', controller):
            pinned_slow_distribution = config.distribution()
        with patch.object(local, 'PIN_TIMEOUT', 0.3), self.assertRaisesRegex(ValueError, 'pin timed out'):
            local.controller_pin(controller, pinned_slow_distribution, self.workspace, self.plan)
