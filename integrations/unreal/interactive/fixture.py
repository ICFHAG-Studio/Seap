"""Real MessageBoxW fixture. Launch only via the runner on an isolated desktop."""

import argparse
import ctypes as C
from ctypes import wintypes as W
from hashlib import sha256
import os
from pathlib import Path
import re
import time

from .model import Refused
from .win32 import WindowsBackend, bind


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--desktop', required=True)
    parser.add_argument('-UserDir', required=True, type=Path)
    parser.add_argument('-abslog', required=True, type=Path)
    args = parser.parse_args()
    nonce = os.environ.get('SEAP_INTERACTIVE_RUN_ID', '')
    if re.fullmatch('[0-9a-f]{32}', nonce) is None:
        raise Refused('fixture requires a runner-issued run ID')
    if args.desktop.casefold() in ('default', 'winlogon', 'disconnect', 'screen-saver'):
        raise Refused('fixture requires an isolated desktop')
    WindowsBackend().preflight(args.desktop)
    trigger = Path(os.environ['SEAP_INTERACTIVE_TRIGGER'])
    control = Path(os.environ['SEAP_INTERACTIVE_CONTROL'])

    def marker(text):
        with args.abslog.open('a', encoding='ascii') as stream:
            stream.write(f'SEAP-INTERACTIVE {nonce} {text}\n')

    user = C.WinDLL('user32', use_last_error=True)
    kernel = C.WinDLL('kernel32', use_last_error=True)
    create = bind(user, 'CreateWindowExW', W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD,
                  C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, C.c_void_p)
    module = bind(kernel, 'GetModuleHandleW', W.HMODULE, W.LPCWSTR)
    destroy = bind(user, 'DestroyWindow', W.BOOL, W.HWND)
    peek = bind(user, 'PeekMessageW', W.BOOL, C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT)
    translate = bind(user, 'TranslateMessage', W.BOOL, C.POINTER(W.MSG))
    dispatch = bind(user, 'DispatchMessageW', W.LPARAM, C.POINTER(W.MSG))
    message_box = bind(user, 'MessageBoxW', C.c_int, W.HWND, W.LPCWSTR, W.LPCWSTR, W.UINT)
    # The standard STATIC class supplies a top-level owner without extra dependencies.
    owner = create(0, 'STATIC', 'SEAP QA Fixture Owner', 0x10CF0000,
                   80, 80, 360, 160, None, None, module(None), None)
    if not owner:
        raise C.WinError(C.get_last_error())

    def pump():
        msg = W.MSG()
        while peek(C.byref(msg), None, 0, 0, 1):
            if msg.message == 0x0012:  # WM_QUIT
                raise Refused('fixture was closed')
            translate(C.byref(msg))
            dispatch(C.byref(msg))
        time.sleep(0.01)

    def request(path):
        while True:
            try:
                data = path.read_text(encoding='ascii')
            except FileNotFoundError:
                data = ''
            if data.endswith('\n'):
                return data[:-1]
            pump()

    try:
        marker('ready')
        if request(trigger) != nonce:
            raise Refused('trigger does not match the run ID')
        result = message_box(owner, 'Create the fixture save?', 'SEAP QA Fixture', 1)  # MB_OKCANCEL
        marker(f'result {result}')
        if result != 1:  # IDOK
            return 1
        save = args.UserDir / 'fixture.sav'
        with save.open('xb') as stream:
            stream.write(b'SEAP native fixture save\n')
        marker('saved ' + sha256(save.read_bytes()).hexdigest())
        challenge = request(control)
        if re.fullmatch('[0-9a-f]{32}', challenge) is None:
            raise Refused('invalid control challenge')
        pump()
        marker('control ' + challenge)
        while True:
            pump()
    finally:
        destroy(owner)


if __name__ == '__main__':
    raise SystemExit(main())
