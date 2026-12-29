"""Run one approved dialog scenario against a directly launched child."""

from dataclasses import asdict
from hmac import compare_digest
import json
import os
from pathlib import Path
import re
import secrets
import subprocess

from .model import Clock, Refused, Target, checked_path, hash_file, is_digest, parse


class Journal:
    # Read appended bytes only. Preserve raw logs, but accept only complete lines
    # for this run and disallow extra, duplicate or out-of-order protocol events.
    EVENTS = ('ready', 'result', 'saved', 'control')
    LIMIT = 16 * 1024 * 1024

    def __init__(self, log, run_id):
        self.log = log
        self.prefix = f'SEAP-INTERACTIVE {run_id} '.encode('ascii')
        self.offset = 0
        self.tail = b''
        self.values = {}
        self.identity = None

    def read(self, *, clicked, challenge, expected):
        if self.identity is None:
            try:
                self.log.lstat()
            except FileNotFoundError:
                checked_path(self.log.parent, directory=True)
                return  # The project must create its own fresh log.
        checked_path(self.log)
        with self.log.open('rb') as stream:
            info = os.fstat(stream.fileno())
            identity = (info.st_dev, info.st_ino)
            if self.identity not in (None, identity) or info.st_size < self.offset:
                raise Refused('project log replaced or truncated')
            self.identity = identity
            if info.st_size > self.LIMIT:
                raise Refused('project log exceeds evidence limit')
            stream.seek(self.offset)
            chunk = stream.read(info.st_size - self.offset)
            self.offset += len(chunk)
        *lines, self.tail = (self.tail + chunk).split(b'\n')
        for line in lines:
            line = line.removesuffix(b'\r')
            if not line.startswith(self.prefix):
                continue
            event, _, value = line[len(self.prefix):].partition(b' ')
            event = event.decode('ascii')
            value = value.decode('ascii')
            if event in ('result', 'saved') and not clicked:
                raise Refused(f'{event} before click')
            if event == 'control' and challenge is None:
                raise Refused('control before control request')
            index = len(self.values)
            if index == len(self.EVENTS) or event != self.EVENTS[index]:
                raise Refused(f'invalid project marker order: {event}')
            if event == 'control' and value != challenge:
                raise Refused('control did not acknowledge the fresh challenge')
            if event == 'result' and value != str(expected):
                raise Refused(f'unexpected result: {value!r}')
            if event == 'saved' and not is_digest(value):
                raise Refused('invalid saved hash marker')
            if event == 'ready' and value:
                raise Refused(f'invalid {event} marker')
            self.values[event] = value


def approve(raw, digest):
    plan = parse(raw)
    if not is_digest(digest) or not compare_digest(plan.digest, digest):
        raise Refused('plan does not match independently approved SHA-256')
    return plan


def _assert_not_saved(path):
    # The save may have nested directories that the child creates only on save.
    for part in (*reversed(path.parents), path):
        try:
            part.lstat()
        except FileNotFoundError:
            return
        if part == path:
            raise Refused('save already exists before the click')
        checked_path(part, directory=True)


def _request(path, run_id):
    checked_path(path, absent=True)
    # Publish complete content at close. The project only acts on a full line.
    with path.open('xb') as stream:
        stream.write((run_id + '\n').encode('ascii'))


def _live(child, clock):
    clock.remaining()
    status = child.poll()
    if status is not None:
        raise Refused(f'owned child exited before proof completed (exit {status})')


def _stop(child, proof):
    try:
        running = child.poll() is None
    except OSError:
        # Still try to terminate via the original handle if polling failed.
        child.kill()
        child.wait(timeout=5)
        raise
    proof['alive_at_cleanup'] = running
    if running:
        child.kill()
    return child.wait(timeout=5)


def _scenario(plan, backend, child, clock, journal, proof, *, native):
    root = plan.run_dir
    save = root / 'UserDir' / plan.save

    def observe(*, clicked=False, challenge=None):
        _live(child, clock)
        journal.read(clicked=clicked, challenge=challenge, expected=plan.result)

    while True:
        observe()
        if backend.locate(child, plan.dialog, clock) is not None:
            raise Refused('dialog appeared before project trigger')
        if 'ready' in journal.values:
            break
        clock.pause()
    _assert_not_saved(save)
    _live(child, clock)
    if native:
        backend.verify_binding(child, clock)
        proof['child_desktop_verified'] = True
    _request(root / 'trigger.request', proof['run_id'])
    while True:
        observe()
        target = backend.locate(child, plan.dialog, clock)
        if target is not None:
            if not isinstance(target, Target) or target.pid != child.pid or min(asdict(target).values()) <= 0:
                raise Refused('dialog/control did not belong to the owned child')
            break
        clock.pause()

    proof['target'] = asdict(target)
    _assert_not_saved(save)
    observe()
    proof['click_attempted'] = True
    backend.click(child, target, plan.dialog, clock)
    proof['click_dispatched'] = True

    def dismissed():
        found = backend.locate(child, plan.dialog, clock)
        if found is not None and found != target:
            raise Refused('dialog identity or focus drift after click')
        return found is None and backend.closed(child, target, clock)

    while True:
        observe(clicked=True)
        if dismissed() and 'saved' in journal.values:
            break
        clock.pause()
    proof['result'] = int(journal.values['result'])

    def check_save():
        actual = hash_file(save, clock)
        if not compare_digest(actual, journal.values['saved']):
            raise Refused('save hash does not match the project log')
        return actual

    proof['save_sha256'] = check_save()
    observe(clicked=True)
    _live(child, clock)
    challenge = secrets.token_hex(16)
    _request(root / 'control.request', challenge)
    while True:
        observe(clicked=True, challenge=challenge)
        if not dismissed():
            raise Refused('dialog not dismissed during control probe')
        if 'control' in journal.values:
            break
        clock.pause()
    check_save()
    observe(clicked=True, challenge=challenge)
    if not dismissed():
        raise Refused('dialog returned after control probe')
    _live(child, clock)
    proof['control_challenge'] = challenge


def run(plan, *, backend=None):
    """Apply an approved plan. Injected test backends can never attest native QA."""
    native = backend is None
    proof = {
        'schema': 1, 'status': 'BLOCKED', 'native_dialog_verified': False,
        'backend': 'win32' if native else 'simulated', 'plan_sha256': plan.digest,
        'run_dir': str(plan.run_dir), 'argv': plan.command(), 'cwd': str(plan.cwd),
        'desktop': plan.desktop, 'expected_dialog': asdict(plan.dialog),
        'expected_result': plan.result, 'save': plan.save.as_posix(),
    }
    child = None
    journal = None
    created = False
    interrupt = False
    try:
        checked_path(plan.cwd, directory=True)
        checked_path(plan.run_dir, absent=True)
        executable = Path(plan.argv[0])
        if native:
            if os.name != 'nt':
                raise Refused('apply requires Windows')
            if (executable.suffix.lower() != '.exe' or executable.stem.casefold() in
                    {'cmd', 'powershell', 'pwsh', 'bash', 'sh', 'wsl', 'mshta', 'rundll32', 'explorer', 'cscript', 'wscript'}):
                raise Refused('apply requires a direct Windows executable, not a shell or launcher')
            from .win32 import WindowsBackend
            backend = WindowsBackend()
        if hash_file(executable, Clock(60)) != plan.exe_sha256:
            raise Refused('executable hash does not match approved plan')
        proof['exe_sha256'] = plan.exe_sha256
        backend.preflight(plan.desktop)
        plan.run_dir.mkdir()
        created = True
        proof['run_id'] = secrets.token_hex(16)
        log = plan.run_dir / 'project.log'
        (plan.run_dir / 'UserDir').mkdir()
        journal = Journal(log, proof['run_id'])
        # Do not inherit credentials/profiles via environment. The project must
        # honor UserDir and log switches; this is not a filesystem sandbox.
        env = {key: os.environ[key] for key in ('SystemRoot', 'WINDIR', 'SystemDrive') if key in os.environ}
        env.update(SEAP_INTERACTIVE_RUN_ID=proof['run_id'],
                   SEAP_INTERACTIVE_TRIGGER=str(plan.run_dir / 'trigger.request'),
                   SEAP_INTERACTIVE_CONTROL=str(plan.run_dir / 'control.request'),
                   TEMP=str(plan.run_dir / 'UserDir'), TMP=str(plan.run_dir / 'UserDir'))
        clock = Clock(plan.timeout)
        with (plan.run_dir / 'stdio.log').open('xb') as output:
            if native:
                child = backend.new_child()
                backend.launch(child, proof['argv'], executable=str(executable), cwd=plan.cwd, env=env, output=output)
            else:
                child = subprocess.Popen(proof['argv'], executable=str(executable), cwd=plan.cwd, env=env,
                                         stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                         shell=False, close_fds=True,
                                         creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            proof['pid'] = child.pid
            _scenario(plan, backend, child, clock, journal, proof, native=native)
        proof['status'] = 'PASS' if native else 'SIMULATED_PASS'
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        proof.update(status='FAIL' if child is not None and child.pid else 'BLOCKED', reason=str(exc))
    except KeyboardInterrupt:
        interrupt = True
        proof.update(status='FAIL' if child is not None and child.pid else 'BLOCKED', reason='interrupted')
    finally:
        if child is not None:
            try:
                if child.pid:
                    proof['exit_code'] = _stop(child, proof)
                    if proof['status'] in ('PASS', 'SIMULATED_PASS') and not proof['alive_at_cleanup']:
                        proof.update(status='FAIL', reason='owned child exited before runner cleanup')
            except (OSError, subprocess.SubprocessError) as exc:
                proof.update(status='FAIL', cleanup_error=str(exc))
            finally:
                if native:
                    try:
                        child.close()
                    except OSError as exc:
                        errors = [proof.get('cleanup_error'), str(exc)]
                        proof.update(status='FAIL', cleanup_error='; '.join(filter(None, errors)))
        if journal is not None:
            proof['markers'] = list(journal.values)
        proof['native_dialog_verified'] = proof['status'] == 'PASS' and native
        if created:
            try:
                path = plan.run_dir / 'proof.json'
                checked_path(path, absent=True)
                with path.open('x', encoding='utf-8') as stream:
                    json.dump(proof, stream, indent=2)
                    stream.write('\n')
            except (OSError, Refused) as exc:
                proof.update(status='FAIL', native_dialog_verified=False, evidence_error=str(exc))
    if interrupt:
        raise KeyboardInterrupt
    return proof
