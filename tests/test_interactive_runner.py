import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from integrations.unreal.interactive.__main__ import main
from integrations.unreal.interactive.runner import approve, run
from integrations.unreal.interactive.model import Clock, Refused, Target, hash_file


CHILD = r'''
import hashlib, os, sys, time
from pathlib import Path
mode = sys.argv[1]
paths = dict(arg.split('=', 1) for arg in sys.argv[2:])
user = Path(paths['-UserDir'])
log = Path(paths['-abslog'])
run = Path(os.environ['SEAP_INTERACTIVE_TRIGGER']).parent
nonce = os.environ['SEAP_INTERACTIVE_RUN_ID']

def emit(text):
    with log.open('a', encoding='utf-8') as stream:
        stream.write(f'SEAP-INTERACTIVE {nonce} {text}\n')

def wait(name):
    while not (run / name).is_file():
        time.sleep(.005)

emit('ready')
wait('trigger.request')
if mode == 'early':
    emit('result 1')
wait('backend.clicked')
if mode == 'exit':
    sys.exit(0)
emit('result 2' if mode == 'wrong_result' else 'result 1')
if mode == 'duplicate':
    emit('result 1')
if mode == 'early_control':
    emit('control bogus')
if mode == 'redirect':
    (user / 'save').mkdir()
else:
    (user / 'save').write_bytes(b'actual save')
emit('saved ' + ('0'*64 if mode == 'wrong_hash' else hashlib.sha256(b'actual save').hexdigest()))
wait('control.request')
if mode == 'mutated':
    (user / 'save').write_bytes(b'changed')
if mode != 'no_control':
    challenge = (run / 'control.request').read_text().strip()
    emit('control ' + ('wrong' if mode == 'wrong_control' else challenge))
while True:
    time.sleep(.1)
'''


class Backend:
    def __init__(self, mode):
        self.mode = mode
        self.clicks = 0

    def preflight(self, desktop):
        if self.mode == 'blocked':
            raise ValueError('desktop unavailable')

    def locate(self, child, dialog, clock):
        root = Path(child.args[-1].split('=', 1)[1]).parent
        if not (root / 'trigger.request').exists():
            return None
        if (root / 'backend.clicked').exists() and self.mode != 'still_open':
            return None
        if self.mode == 'missing':
            return None
        if self.mode == 'early':
            time_to_report = (root / 'project.log').read_bytes()
            if b' result 1' not in time_to_report:
                return None
        return Target(child.pid + (self.mode == 'foreign'), 33, 101, 102, 103, 104, 105)

    def closed(self, child, target, clock):
        return self.mode != 'hidden_only'

    def click(self, child, target, dialog, clock):
        if self.mode == 'focus':
            raise ValueError('focus drift')
        self.clicks += 1
        root = Path(child.args[-1].split('=', 1)[1]).parent
        (root / 'backend.clicked').touch()


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.script = self.root / 'fake.py'
        self.script.write_text(CHILD, encoding='utf-8')
        self.exe = Path(sys.executable).resolve()
        try:
            self.exe_digest = hash_file(self.exe, Clock(10))
        except (OSError, Refused):
            # The Windows Store app alias (and some venv launchers) is not
            # an eligible pinned direct executable. Still exercise preview.
            self.exe_digest = None

    def plan_bytes(self, mode, timeout=3):
        return json.dumps({
            'schema': 1,
            'argv': [str(self.exe), '-I', '-B', str(self.script), mode,
                     '-UserDir={user_dir}', '-abslog={log}'],
            'exe_sha256': self.exe_digest or 'a' * 64,
            'cwd': str(self.root), 'run_dir': str(self.root / 'evidence'),
            'desktop': 'IsolatedQA', 'timeout_seconds': timeout,
            'dialog': {'title': 'Prompt', 'message': 'Save?', 'button': 'Yes', 'button_id': 6},
            'result': 1, 'save': 'save',
        }).encode()

    def plan(self, mode, timeout=3):
        raw = self.plan_bytes(mode, timeout)
        approval = hashlib.sha256(raw).hexdigest()
        return approve(raw, approval)

    def exercise(self, mode, status, clicks, reason=None, timeout=3):
        if self.exe_digest is None:
            self.skipTest('disposable child requires a readable direct Python executable')
        backend = Backend(mode)
        proof = run(self.plan(mode, timeout), backend=backend)
        self.assertEqual(proof['status'], status, proof)
        self.assertEqual(backend.clicks, clicks)
        if reason:
            self.assertIn(reason, proof['reason'])
        if proof.get('pid'):
            saved = json.loads((self.root / 'evidence' / 'proof.json').read_text())
            self.assertEqual(saved, proof)
            self.assertIsNotNone(proof['exit_code'])
        return proof

    def test_cli_preview_default_and_apply_rejects_missing_or_wrong_approval(self):
        plan_file = self.root / 'plan.json'
        plan_file.write_bytes(self.plan_bytes('ok'))
        cases = (([], 'PREVIEW', 0), (['--preview'], 'PREVIEW', 0),
                 (['--apply'], 'BLOCKED', 2),
                 (['--apply', '--approved-plan-sha256', '0' * 64], 'BLOCKED', 2))
        for options, status, exit_code in cases:
            with self.subTest(options=options), patch('integrations.unreal.interactive.__main__.run') as apply:
                with redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(main([str(plan_file), *options]), exit_code)
                proof = json.loads(out.getvalue())
                self.assertEqual(proof['status'], status)
                self.assertFalse(proof['native_dialog_verified'])
                apply.assert_not_called()
        self.assertFalse((self.root / 'evidence').exists())

    def test_executable_mismatch_blocks_before_launch(self):
        if self.exe_digest is None:
            self.skipTest('hash mismatch control requires a readable direct Python executable')
        data = json.loads(self.plan_bytes('ok'))
        data['exe_sha256'] = '0' * 64
        raw = json.dumps(data).encode()
        proof = run(approve(raw, hashlib.sha256(raw).hexdigest()), backend=Backend('ok'))
        self.assertEqual(proof['status'], 'BLOCKED')
        self.assertIn('executable hash', proof['reason'])
        self.assertFalse((self.root / 'evidence').exists())

    def test_approval_cannot_override_unsafe_plan(self):
        base = json.loads(self.plan_bytes('ok'))
        cases = (
            ({'save': '../outside.sav'}, 'safe relative path'),
            ({'save': 'save.sav:alternate'}, 'safe relative path'),
            ({'desktop': 'DEFAULT'}, 'isolated desktop'),
            ({'argv': [*base['argv'], '/USERDIR=other']}, 'exactly one'),
            ({'argv': [*base['argv'], '"-UserDir=other"']}, 'without embedded quotes'),
        )
        for change, reason in cases:
            with self.subTest(change=change):
                raw = json.dumps(base | change).encode()
                with self.assertRaisesRegex(Refused, reason):
                    approve(raw, hashlib.sha256(raw).hexdigest())

    def test_existing_evidence_is_not_reused(self):
        run_dir = self.root / 'evidence'
        run_dir.mkdir()
        (run_dir / 'project.log').write_bytes(b'existing')
        proof = run(self.plan('ok'), backend=Backend('ok'))
        self.assertEqual(proof['status'], 'BLOCKED')
        self.assertEqual(list(run_dir.iterdir()), [run_dir / 'project.log'])
        self.assertEqual((run_dir / 'project.log').read_bytes(), b'existing')

    def test_disposable_child_and_simulated_backend(self):
        proof = self.exercise('ok', 'SIMULATED_PASS', 1)
        self.assertEqual(proof['save_sha256'], hashlib.sha256(b'actual save').hexdigest())
        self.assertEqual(proof['markers'], ['ready', 'result', 'saved', 'control'])
        self.assertFalse(proof['native_dialog_verified'])

    def test_foreign_pid_never_clicked(self):
        self.exercise('foreign', 'FAIL', 0, 'owned child')

    def test_focus_drift_never_clicked(self):
        self.exercise('focus', 'FAIL', 0, 'focus drift')

    def test_unavailable_desktop_never_launches(self):
        proof = self.exercise('blocked', 'BLOCKED', 0, 'desktop unavailable')
        self.assertNotIn('pid', proof)
        self.assertFalse((self.root / 'evidence').exists())

    def test_native_binding_mismatch_never_triggers_or_clicks(self):
        if sys.platform != 'win32':
            self.skipTest('Windows native runner branch')
        self.exe = self.root / 'simulated.exe'
        self.exe.write_bytes(b'never executed')
        self.exe_digest = hash_file(self.exe, Clock(10))
        backend = Mock()
        child = backend.new_child.return_value
        child.pid = 42
        child.poll.return_value = None
        child.wait.return_value = 1
        backend.locate.return_value = None
        backend.verify_binding.side_effect = Refused('child desktop binding does not match')

        def ready(child, argv, *, executable, cwd, env, output):
            Path(argv[-1].split('=', 1)[1]).write_text(
                f"SEAP-INTERACTIVE {env['SEAP_INTERACTIVE_RUN_ID']} ready\n", encoding='ascii')

        backend.launch.side_effect = ready
        with patch('integrations.unreal.interactive.win32.WindowsBackend', return_value=backend), \
                patch('integrations.unreal.interactive.runner.subprocess.Popen') as popen:
            popen.side_effect = AssertionError('native path must not use Popen')
            proof = run(self.plan('ok'))
        self.assertEqual(proof['status'], 'FAIL', proof)
        self.assertFalse(proof['native_dialog_verified'])
        self.assertIn('child desktop binding', proof['reason'])
        self.assertFalse((self.root / 'evidence/trigger.request').exists())
        backend.verify_binding.assert_called_once()
        backend.click.assert_not_called()
        child.kill.assert_called_once()
        child.wait.assert_called_once_with(timeout=5)
        child.close.assert_called_once()

    def test_result_must_be_observed_not_inferred_from_click(self):
        self.exercise('wrong_result', 'FAIL', 1, 'unexpected result')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows native runner branch')
    def test_native_cleanup_timeout_invalidates_proof_and_closes_handles(self):
        import subprocess

        self.exe = self.root / 'simulated.exe'
        self.exe.write_bytes(b'never executed')
        self.exe_digest = hash_file(self.exe, Clock(10))
        backend = Mock()
        child = backend.new_child.return_value
        child.pid = 42
        child.poll.return_value = None
        child.wait.side_effect = subprocess.TimeoutExpired('owned child', 5)
        with patch('integrations.unreal.interactive.win32.WindowsBackend', return_value=backend), \
                patch('integrations.unreal.interactive.runner._scenario'):
            proof = run(self.plan('ok'))
        self.assertEqual(proof['status'], 'FAIL', proof)
        self.assertFalse(proof['native_dialog_verified'])
        self.assertIn('timed out', proof['cleanup_error'])
        child.kill.assert_called_once()
        child.close.assert_called_once()

    def test_control_cannot_predate_probe(self):
        self.exercise('early_control', 'FAIL', 1, 'before control request')

    def test_control_requires_fresh_challenge(self):
        self.exercise('wrong_control', 'FAIL', 1, 'fresh challenge')

    def test_result_cannot_predate_click(self):
        self.exercise('early', 'FAIL', 0, 'before click')

    def test_save_must_match_observed_hash(self):
        self.exercise('wrong_hash', 'FAIL', 1, 'save hash')

    def test_save_must_remain_unchanged_through_control(self):
        self.exercise('mutated', 'FAIL', 1, 'save hash')

    def test_no_success_on_early_exit(self):
        self.exercise('exit', 'FAIL', 1, 'exited')

    def test_no_success_on_duplicate_result(self):
        self.exercise('duplicate', 'FAIL', 1, 'marker order')

    def test_save_must_be_regular_file(self):
        self.exercise('redirect', 'FAIL', 1, 'regular file')

    def test_missing_dialog_times_out(self):
        self.exercise('missing', 'FAIL', 0, 'deadline', timeout=0.6)

    def test_click_without_dismissal_times_out(self):
        self.exercise('still_open', 'FAIL', 1, 'deadline', timeout=0.6)

    def test_hidden_dialog_without_destruction_times_out(self):
        self.exercise('hidden_only', 'FAIL', 1, 'deadline', timeout=0.6)

    def test_no_control_times_out(self):
        self.exercise('no_control', 'FAIL', 1, 'deadline', timeout=0.6)
