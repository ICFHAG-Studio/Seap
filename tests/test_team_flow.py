"""One direct team handoff on the real Hermes 1.1.2 DB and worker APIs."""
from contextlib import closing
import json
import os
from pathlib import Path
from queue import Queue
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from threading import Thread
import unittest

from integrations.hermes.coordination.team import TeamSession
from integrations.hermes.coordination.native import Refused
from integrations.hermes.coordination.worker import Worker
from pipeline import flow
from pipeline.config import DEFAULTS, ROOT


REQUEST = dict(action='request', question='Which fixture supports this check?',
               condition='Fixture verified', evidence='Smoke log', resources_released=True)
RESOLVE = dict(action='resolve', verified=True, answer='Use the isolated fixture', evidence='Fixture smoke passed')


def git(path, *args):
    return subprocess.check_output(['git', '-C', str(path), *args], text=True, timeout=10).strip()


def worker_main():
    from gateway.session_kanban import bind_worker_context, _record_worker_result

    config, context = json.loads(sys.stdin.readline())
    bind_worker_context(dict(policy=dict(source='kanban', kanban_json=json.dumps(context))))
    worker = Worker(context['task_id'], context['run_id'], context['claim_lock'], context['profile'])
    session = TeamSession(config, worker)
    print(json.dumps(dict(available=session.available())), flush=True)
    recorded = False
    for line in sys.stdin:
        args = json.loads(line)
        try:
            if args['action'] == 'finish':
                if not recorded:
                    _record_worker_result(context, 0, 'Fixture exit')
                return
            if args['action'] == 'record_result':
                _record_worker_result(context, 0, 'Fixture result before exit')
                recorded = True
                result = dict(recorded=True)
            elif args['action'] == 'fail_resolution':
                from unittest.mock import patch
                kb = session.board._kb
                append = kb._append_event

                def interrupt(conn, task, kind, *values, **kwargs):
                    append(conn, task, kind, *values, **kwargs)
                    if kind == 'seap_team_resolved':
                        assert conn.in_transaction
                        assert conn.execute('SELECT status FROM tasks WHERE id=?', (task,)).fetchone()[0] == 'ready'
                        raise sqlite3.OperationalError('Injected resolution failure')

                with patch.object(kb, '_append_event', interrupt):
                    result = session.invoke(RESOLVE)
            elif args['action'] == 'manual_stop':
                result = dict(event=session.manual_stop())
            elif args['action'] == 'stale':
                stale = Worker(worker.task, worker.run, 'stale', worker.profile)
                result = dict(available=TeamSession(config, stale).available())
            elif args['action'] == 'wrong_file':
                TeamSession(dict(config, file_id=[0, 0]), worker)
                result = dict(available=True)
            else:
                result = session.invoke(args)
        except Refused as exc:
            result = dict(error=str(exc))
        print(json.dumps(result), flush=True)


@unittest.skipUnless(os.getenv('SEAP_TEST_HERMES_ROOT') and os.getenv('SEAP_TEST_SCRATCH'),
                     'Opt in to disposable Hermes 1.1.2')
class TeamFlowTest(unittest.TestCase):
    def setUp(self):
        self.lab = Path(self.enterContext(tempfile.TemporaryDirectory(dir=os.environ['SEAP_TEST_SCRATCH']))).resolve()
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('HERMES_', 'GIT_'))}
        self.env['HERMES_HOME'] = str(self.lab / 'home')
        self.enterContext(self._environment(self.env))
        from hermes_cli import kanban_db as kb
        from hermes_cli.kanban_db_connect import connect
        from hermes_cli.kanban_db_dispatch import _set_worker_pid

        self.kb, self.set_worker_pid = kb, _set_worker_pid
        self.db = self.lab / 'board.db'
        self.conn = self.enterContext(closing(connect(self.db)))
        self.project = self.lab / 'repo'
        self.worktrees = self.lab / 'worktrees'
        self.workspace = self.worktrees / 'main-task'
        self.scratch = self.lab / 'scratch'
        self.holds = self.lab / 'holds.json'
        self.project.mkdir()
        self.worktrees.mkdir()
        self.scratch.mkdir()
        self.fixture_holds([])
        git(self.project, 'init', '-q')
        (self.project / 'tracked.txt').write_text('Fixture\n', encoding='utf-8')
        git(self.project, 'add', 'tracked.txt')
        git(self.project, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', '-c', 'commit.gpgsign=false',
            'commit', '-qm', 'Fixture')
        self.commit = git(self.project, 'rev-parse', 'HEAD')
        git(self.project, 'worktree', 'add', '-qb', 'main-task', str(self.workspace))
        (self.project / '.seap').mkdir()
        for name in ('seap.toml', 'features.toml'):
            shutil.copyfile(DEFAULTS / name, self.project / '.seap' / name)
        self.local_db = self.workspace / '.seap/state/claims.db'
        self.shared_db = self.project / '.git/seap-resources.db'
        self.local_db.parent.mkdir(parents=True)
        flow.reserve(self.local_db, 'fixture', ['seed'], ['tracked.txt'], ['editor'], 3,
                     base=self.commit, run='seed', shared=self.shared_db)
        flow.release(self.local_db, 'fixture', 'seed', self.shared_db)
        self.config = dict(mode='team_worker', project=str(self.project), board='test', database=str(self.db),
                           hermes=os.environ.get('SEAP_TEST_HERMES_ROOT'), instance='fixture', capacity=3,
                           roles=['coder', 'orchestrator', 'architect'], router=str(ROOT),
                           file_id=[self.db.stat().st_dev, self.db.stat().st_ino],
                           team=dict(worktrees=str(self.worktrees), resolver_root=str(self.scratch), holds=str(self.holds)))

    @staticmethod
    def _environment(env):
        from contextlib import contextmanager

        @contextmanager
        def isolated():
            saved = dict(os.environ)
            os.environ.clear()
            os.environ.update(env)
            try:
                yield
            finally:
                os.environ.clear()
                os.environ.update(saved)
        return isolated()

    def fixture_holds(self, holds):
        self.holds.write_text(json.dumps(dict(board='test', instance='fixture', holds=holds)), encoding='utf-8')

    def task(self, role, title):
        return self.kb.create_task(self.conn, title=title, assignee=role, workspace_kind='worktree',
                                   workspace_path=str(self.workspace), branch_name='main-task')

    def claim(self, task, role):
        claimed = self.kb.claim_task(self.conn, task, expect_assignee=role)
        self.assertIsNotNone(claimed)
        return claimed

    def start_worker(self, task, role, workspace, *, branch=None):
        claimed = self.claim(task, role)
        if branch is None:
            from hermes_cli.kanban_db_workspace import set_workspace_path

            workspace.mkdir()
            set_workspace_path(self.conn, task, workspace)
        context = dict(db=str(self.db), task_id=task, board='test', profile=role, claim_lock=claimed.claim_lock,
                       run_id=claimed.current_run_id, workspace=str(workspace), workspaces_root=str(self.scratch),
                       branch=branch, tenant=None, goal_mode=False, max_runtime_seconds=None)
        paths = [*self.env.get('PYTHONPATH', '').split(os.pathsep), str(ROOT)]
        child = subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), '--team-worker'], cwd=ROOT,
                                 env=dict(self.env, PYTHONPATH=os.pathsep.join(p for p in paths if p)),
                                 text=True, encoding='utf-8', stdin=subprocess.PIPE, stdout=subprocess.PIPE)

        def cleanup():
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)
            child.stdin.close()
            child.stdout.close()

        self.addCleanup(cleanup)
        self.set_worker_pid(self.conn, task, child.pid, run_id=claimed.current_run_id, claim_lock=claimed.claim_lock)
        results = Queue()

        def read():
            for line in child.stdout:
                results.put(json.loads(line))
            results.put(None)

        Thread(target=read, daemon=True).start()

        def send(data):
            child.stdin.write(json.dumps(data) + '\n')
            child.stdin.flush()

        def call(args):
            send(args)
            if args['action'] == 'finish':
                self.assertEqual(child.wait(timeout=10), 0)
                return None
            result = results.get(timeout=15)
            self.assertIsNotNone(result, f'Worker stopped: {child.poll()}')
            return result

        send([dict(self.config, profile=role), context])
        self.assertEqual(results.get(timeout=15), dict(available=True))
        return claimed.current_run_id, call

    def snapshot(self):
        return {name: self.conn.execute(f'SELECT * FROM {name}').fetchall()
                for name in ('tasks', 'task_runs', 'task_events', 'task_comments', 'task_links')}

    def refused(self, call, args, expected):
        before = self.snapshot()
        result = call(args)
        self.assertIn(expected, result.get('error', ''), result)
        self.assertEqual(self.snapshot(), before)

    def test_direct_request_resolve_and_negative_controls(self):
        source = self.task('coder', 'Check local fixture')
        old_run = self.claim(source, 'coder').current_run_id
        self.assertTrue(self.kb.block_task(self.conn, source, kind='needs_input', reason='Old question', expected_run_id=old_run))
        self.assertIsNone(self.kb.claim_task(self.conn, source, expect_assignee='coder'))
        self.assertTrue(self.kb.unblock_task(self.conn, source))
        run, sender = self.start_worker(source, 'coder', self.workspace, branch='main-task')
        self.assertGreater(run, old_run)
        self.assertEqual(sender(dict(action='stale')), dict(available=False))
        self.refused(sender, dict(action='wrong_file'), 'board file')
        self.refused(sender, dict(REQUEST, resolver='coder'), 'different enrolled')
        self.refused(sender, dict(REQUEST, resources_released=False), 'confirm resource release')
        self.refused(sender, RESOLVE, 'independent assigned team decision')
        self.fixture_holds(['operator'])
        self.refused(sender, REQUEST, 'holds present')
        self.fixture_holds([])
        with closing(sqlite3.connect(self.shared_db)) as registry, registry:
            registry.execute("INSERT INTO slots VALUES ('editor','other-run')")
        self.refused(sender, REQUEST, 'Active shared')
        with closing(sqlite3.connect(self.shared_db)) as registry, registry:
            registry.execute('DELETE FROM slots')

        reverse = self.task('orchestrator', 'Other authorized work')
        spare = self.kb.create_task(self.conn, title='Capacity control', assignee='architect')
        # Filling the queue must not prevent a running worker from asking for help.
        delivery = sender(REQUEST)
        self.assertEqual(self.kb.get_task(self.conn, spare).status, 'ready')
        extra = self.kb.create_task(self.conn, title='Ordinary work after a request', assignee='architect')
        self.assertEqual(self.kb.get_task(self.conn, extra).status, 'ready')
        self.assertEqual((delivery['status'], delivery['delivery']), ('scheduled', 'QUEUED'))
        target = delivery['target']
        row = self.kb.get_task(self.conn, source)
        self.assertEqual((row.status, row.current_run_id, row.scheduled_until, row.block_kind),
                         ('scheduled', None, None, 'needs_input'))
        decision = self.kb.get_task(self.conn, target)
        self.assertEqual((decision.status, decision.assignee, decision.workspace_kind, decision.project_id),
                         ('ready', 'orchestrator', 'scratch', None))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM task_links').fetchone()[0], 0)
        self.refused(sender, REQUEST, 'live team claim')
        _, other = self.start_worker(reverse, 'orchestrator', self.workspace, branch='main-task')
        self.refused(other, dict(REQUEST, resolver='coder'), 'cycle')
        self.refused(other, RESOLVE, 'independent assigned team decision')
        other(dict(action='finish'))

        resolver_run, resolver = self.start_worker(target, 'orchestrator', self.scratch / target)
        self.refused(resolver, dict(RESOLVE, target=source), 'Unexpected')
        self.refused(resolver, dict(RESOLVE, verified=1), 'confirm verification')
        self.refused(resolver, dict(action='accept'), 'request and resolve')
        self.refused(resolver, RESOLVE, 'sender exit')
        # A successful native result by itself does not authorize release.
        self.assertEqual(sender(dict(action='record_result')), dict(recorded=True))
        self.refused(resolver, RESOLVE, 'sender exit')
        sender(dict(action='finish'))
        self.fixture_holds(['operator'])
        self.refused(resolver, RESOLVE, 'holds present')
        self.fixture_holds([])
        self.conn.execute('UPDATE tasks SET branch_name=? WHERE id=?', ('changed', source))
        self.refused(resolver, RESOLVE, 'exact team wait')
        self.conn.execute('UPDATE tasks SET branch_name=? WHERE id=?', ('main-task', source))
        self.refused(resolver, dict(action='fail_resolution'), 'Injected resolution failure')
        self.assertEqual(self.kb.get_task(self.conn, source).status, 'scheduled')
        result = resolver(RESOLVE)
        self.assertEqual((result['status'], result['source']), ('ready', source), result)
        self.refused(resolver, RESOLVE, 'No exact pending wait')
        self.assertEqual(self.kb.get_task(self.conn, target).current_run_id, resolver_run)
        events = [(r['kind'], r['run_id']) for r in self.conn.execute(
            'SELECT kind,run_id FROM task_events WHERE task_id=? ORDER BY id', (source,))]
        self.assertIn(('blocked', old_run), events)
        self.assertIn(('scheduled', run), events)
        self.assertIn(('seap_team_resolved', run), events)
        self.assertNotIn(('completed', run), events)
        resolver(dict(action='finish'))

    def test_manual_stop_never_creates_a_resolvable_wait(self):
        source = self.task('coder', 'Manual stop fixture')
        _, sender = self.start_worker(source, 'coder', self.workspace, branch='main-task')
        status = sender(dict(action='manual_stop'))
        self.assertIs(type(status.get('event')), int, status)
        row = self.kb.get_task(self.conn, source)
        self.assertEqual((row.status, row.scheduled_until), ('scheduled', None))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM tasks').fetchone()[0], 1)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM task_events WHERE kind='seap_team_requested'").fetchone())
        sender(dict(action='finish'))


if __name__ == '__main__':
    if sys.argv[1:] == ['--team-worker']:
        worker_main()
    else:
        unittest.main()
