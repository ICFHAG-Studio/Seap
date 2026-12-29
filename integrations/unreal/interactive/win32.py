"""Narrow Win32 backend: a standard owned modal and one targeted BM_CLICK."""

import ctypes as C
from ctypes import wintypes as W
import os
import subprocess

from .model import Refused, Target


class GuiThreadInfo(C.Structure):
    _fields_ = [('cbSize', W.DWORD), ('flags', W.DWORD), ('hwndActive', W.HWND),
                ('hwndFocus', W.HWND), ('hwndCapture', W.HWND), ('hwndMenuOwner', W.HWND),
                ('hwndMoveSize', W.HWND), ('hwndCaret', W.HWND), ('rcCaret', W.RECT)]


class UserObjectFlags(C.Structure):
    _fields_ = [('fInherit', W.BOOL), ('fReserved', W.BOOL), ('dwFlags', W.DWORD)]


class StartupInfo(C.Structure):
    _fields_ = [('cb', W.DWORD), ('lpReserved', W.LPWSTR), ('lpDesktop', W.LPWSTR), ('lpTitle', W.LPWSTR),
                *[(name, W.DWORD) for name in ('dwX', 'dwY', 'dwXSize', 'dwYSize', 'dwXCountChars',
                                              'dwYCountChars', 'dwFillAttribute', 'dwFlags')],
                ('wShowWindow', W.WORD), ('cbReserved2', W.WORD), ('lpReserved2', C.c_void_p),
                ('hStdInput', W.HANDLE), ('hStdOutput', W.HANDLE), ('hStdError', W.HANDLE)]


class StartupInfoEx(C.Structure):
    _fields_ = [('info', StartupInfo), ('attributes', C.c_void_p)]


class ProcessInfo(C.Structure):
    _fields_ = [('process', W.HANDLE), ('thread', W.HANDLE), ('pid', W.DWORD), ('tid', W.DWORD)]


def bind(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = arguments
    return function


def _win_error(action):
    return OSError(f'{action} failed (Win32 error {C.get_last_error()})')


class OwnedChild:
    def __init__(self, api):
        self.api = api
        self.info = ProcessInfo()

    @property
    def pid(self):
        return self.info.pid

    def _wait(self, ms):
        result = self.api.wait_handle(self.info.process, ms)
        if result == 258:  # WAIT_TIMEOUT
            return None
        status = W.DWORD()
        if result != 0 or not self.api.get_exit_code(self.info.process, C.byref(status)):
            raise _win_error('Wait/read child exit code')
        return status.value

    def poll(self):
        return self._wait(0)

    def primary_thread_alive(self):
        return self.api.wait_handle(self.info.thread, 0) == 258  # WAIT_TIMEOUT

    def wait(self, timeout):
        status = self._wait(int(timeout * 1000))
        if status is None:
            raise subprocess.TimeoutExpired('owned child', timeout)
        return status

    def kill(self):
        if not self.api.terminate(self.info.process, 1) and self.poll() is None:
            raise _win_error('TerminateProcess')

    def close(self):
        failed = []
        for name in ('thread', 'process'):
            handle = getattr(self.info, name)
            if handle:
                if not self.api.close_handle(handle):
                    failed.append(name)
                setattr(self.info, name, None)
        if failed:
            raise OSError('CloseHandle failed for child ' + ', '.join(failed))


class WindowsBackend:
    def __init__(self):
        if os.name != 'nt':
            raise Refused('Win32 backend requires Windows')
        user = C.WinDLL('user32', use_last_error=True)
        kernel = C.WinDLL('kernel32', use_last_error=True)
        wts = C.WinDLL('wtsapi32', use_last_error=True)
        hwnd, uint, dword, boolean = W.HWND, W.UINT, W.DWORD, W.BOOL
        self.callback = C.WINFUNCTYPE(boolean, hwnd, W.LPARAM)
        self.enum_top = bind(user, 'EnumWindows', boolean, self.callback, W.LPARAM)
        self.enum_children = bind(user, 'EnumChildWindows', boolean, hwnd, self.callback, W.LPARAM)
        self.thread_pid = bind(user, 'GetWindowThreadProcessId', dword, hwnd, C.POINTER(dword))
        self.get_class = bind(user, 'GetClassNameW', C.c_int, hwnd, W.LPWSTR, C.c_int)
        self.get_window = bind(user, 'GetWindow', hwnd, hwnd, uint)
        self.ancestor = bind(user, 'GetAncestor', hwnd, hwnd, uint)
        self.get_id = bind(user, 'GetDlgCtrlID', C.c_int, hwnd)
        self.visible = bind(user, 'IsWindowVisible', boolean, hwnd)
        self.enabled = bind(user, 'IsWindowEnabled', boolean, hwnd)
        self.exists = bind(user, 'IsWindow', boolean, hwnd)
        self.foreground = bind(user, 'GetForegroundWindow', hwnd)
        self.gui_info = bind(user, 'GetGUIThreadInfo', boolean, dword, C.POINTER(GuiThreadInfo))
        self.send = bind(user, 'SendMessageTimeoutW', W.LPARAM, hwnd, uint, W.WPARAM, W.LPARAM,
                         uint, uint, C.POINTER(C.c_size_t))
        self.get_station = bind(user, 'GetProcessWindowStation', W.HANDLE)
        self.get_desktop = bind(user, 'GetThreadDesktop', W.HANDLE, dword)
        self.open_input = bind(user, 'OpenInputDesktop', W.HANDLE, dword, boolean, dword)
        self.close_desktop = bind(user, 'CloseDesktop', boolean, W.HANDLE)
        self.object_info = bind(user, 'GetUserObjectInformationW', boolean, W.HANDLE, C.c_int,
                                C.c_void_p, dword, C.POINTER(dword))
        self.current_thread = bind(kernel, 'GetCurrentThreadId', dword)
        pointer = C.c_void_p
        size_ptr = C.POINTER(C.c_size_t)
        self.init_attributes = bind(kernel, 'InitializeProcThreadAttributeList', boolean,
                                    pointer, dword, dword, size_ptr)
        self.update_attributes = bind(kernel, 'UpdateProcThreadAttribute', boolean, pointer, dword,
                                      C.c_size_t, pointer, C.c_size_t, pointer, size_ptr)
        self.delete_attributes = bind(kernel, 'DeleteProcThreadAttributeList', None, pointer)
        self.create_process = bind(kernel, 'CreateProcessW', boolean, W.LPCWSTR, W.LPWSTR, pointer, pointer,
                                   boolean, dword, pointer, W.LPCWSTR, C.POINTER(StartupInfoEx), C.POINTER(ProcessInfo))
        self.close_handle = bind(kernel, 'CloseHandle', boolean, W.HANDLE)
        self.wait_handle = bind(kernel, 'WaitForSingleObject', dword, W.HANDLE, dword)
        self.get_exit_code = bind(kernel, 'GetExitCodeProcess', boolean, W.HANDLE, C.POINTER(dword))
        self.terminate = bind(kernel, 'TerminateProcess', boolean, W.HANDLE, uint)
        self.session_info = bind(wts, 'WTSQuerySessionInformationW', boolean, W.HANDLE,
                                 dword, C.c_int, C.POINTER(C.c_void_p), C.POINTER(dword))
        self.free_session_info = bind(wts, 'WTSFreeMemory', None, C.c_void_p)
        self.desktop = None

    def new_child(self):
        return OwnedChild(self)

    def launch(self, child, argv, *, executable, cwd, env, output):
        from msvcrt import get_osfhandle

        self._check_desktop()
        # Only these two dedicated inheritable handles may reach the child.
        with open(os.devnull, 'rb') as stdin, os.fdopen(os.dup(output.fileno()), 'wb') as stdio:
            handles = (W.HANDLE * 2)(get_osfhandle(stdin.fileno()), get_osfhandle(stdio.fileno()))
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            self._launch(child, argv, executable, str(cwd), env, handles)

    def _launch(self, child, argv, executable, cwd, env, handles):
        size = C.c_size_t()
        self.init_attributes(None, 1, 0, C.byref(size))  # first call measures storage
        if not size.value:
            raise _win_error('Measure process attributes')
        storage = C.create_string_buffer(size.value)
        if not self.init_attributes(storage, 1, 0, C.byref(size)):
            raise _win_error('Initialize process attributes')
        try:
            if not self.update_attributes(storage, 0, 0x00020002, handles, C.sizeof(handles), None, None):
                raise _win_error('Set process handle allowlist')
            startup = StartupInfoEx()
            startup.info.cb = C.sizeof(startup)
            # CPython Popen does not forward lpDesktop to its Win32 startup struct.
            startup.info.lpDesktop = f'WinSta0\\{self.desktop}'
            startup.info.dwFlags = 0x100  # STARTF_USESTDHANDLES
            startup.info.hStdInput, startup.info.hStdOutput = handles
            startup.info.hStdError = handles[1]
            startup.attributes = C.addressof(storage)
            command = C.create_unicode_buffer(subprocess.list2cmdline(argv))
            # Join entries with NUL; the explicit NUL plus ctypes' terminator
            # give the required double-NUL at the end of the Unicode block.
            environment = C.create_unicode_buffer('\0'.join(f'{k}={env[k]}' for k in sorted(env, key=str.upper)) + '\0')
            # CREATE_NO_WINDOW | EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT
            if not self.create_process(executable, command, None, None, True, 0x08080400, environment, cwd,
                                       C.byref(startup), C.byref(child.info)):
                raise _win_error('CreateProcessW')
        finally:
            self.delete_attributes(storage)

    def _check_thread_desktop(self, tid):
        handle = self.get_desktop(tid)
        if (self._name(handle).casefold() != self.desktop
                or not self._object_info(handle, 6, W.BOOL()).value):  # UOI_IO: actual input desktop
            raise Refused('child desktop binding does not match the approved active desktop')

    def verify_binding(self, child, clock):
        self._check_desktop()
        self._alive(child, clock)
        # USER desktop association may only become observable after the child
        # initializes USER32. The runner calls this after the ready marker.
        if not child.info.tid or not child.primary_thread_alive():
            raise Refused('cannot verify the original child thread desktop')
        self._check_thread_desktop(child.info.tid)
        if not child.primary_thread_alive():
            raise Refused('original child thread exited during desktop verification')
        self._alive(child, clock)

    def _object_info(self, handle, index, buffer):
        size = W.DWORD()
        if not handle or not self.object_info(handle, index, C.byref(buffer), C.sizeof(buffer), C.byref(size)):
            raise Refused('cannot identify the Windows desktop or window station')
        return buffer

    def _name(self, handle):
        return self._object_info(handle, 2, C.create_unicode_buffer(256)).value  # UOI_NAME

    def preflight(self, desktop):
        station = self.get_station()
        if self._name(station).casefold() != 'winsta0' or not (
                self._object_info(station, 1, UserObjectFlags()).dwFlags & 1):  # WSF_VISIBLE
            raise Refused('runner must be on the interactive window station')
        self.desktop = desktop.casefold()
        self._check_desktop()

    def _check_desktop(self):
        if self._name(self.get_desktop(self.current_thread())).casefold() != self.desktop:
            raise Refused('runner is not on the approved isolated desktop')
        state, size = C.c_void_p(), W.DWORD()
        # OpenInputDesktop can still return a desktop in a disconnected session.
        if not self.session_info(None, 0xffffffff, 8, C.byref(state), C.byref(size)):
            raise Refused('cannot verify Windows session connection state')
        try:
            if not state or size.value != C.sizeof(C.c_int) or C.cast(state, C.POINTER(C.c_int))[0] != 0:
                raise Refused('Windows session is not active')  # WTSActive
        finally:
            self.free_session_info(state)
        handle = self.open_input(0, False, 1)  # DESKTOP_READOBJECTS, no hooks
        if not handle:
            raise Refused('cannot inspect the active input desktop')
        try:
            if self._name(handle).casefold() != self.desktop:
                raise Refused('approved desktop is not the active input desktop')
        finally:
            if not self.close_desktop(handle):
                raise _win_error('Close input desktop handle')

    def _enumerate(self, parent=None):
        windows = []

        @self.callback
        def record(hwnd, _):
            windows.append(hwnd)
            return len(windows) <= 2048

        if parent is None:
            if not self.enum_top(record, 0):
                raise Refused('top-level window enumeration failed or exceeded limit')
        else:
            # The return from EnumChildWindows is documented as unused.
            self.enum_children(parent, record, 0)
        if len(windows) > 2048:
            raise Refused('window enumeration exceeded limit')
        return windows

    def _identity(self, hwnd):
        pid = W.DWORD()
        thread = self.thread_pid(hwnd, C.byref(pid)) if hwnd else 0
        return pid.value, thread

    def _class(self, hwnd):
        buffer = C.create_unicode_buffer(256)
        if not self.get_class(hwnd, buffer, len(buffer)):
            raise Refused('cannot inspect owned window class')
        return buffer.value

    def _alive(self, child, clock):
        clock.remaining()
        if child.poll() is not None:
            raise Refused('owned child exited while inspecting its windows')

    def _message(self, child, hwnd, tid, message, wparam, lparam, clock):
        self._alive(child, clock)
        if not hwnd or hwnd in (0xffff, -1, -2, -3) or self._identity(hwnd) != (child.pid, tid):
            raise Refused('window handle no longer belongs to the owned child thread')
        timeout = min(250, int(clock.remaining() * 1000))
        if timeout < 1:
            raise Refused('insufficient time remaining for a Win32 message')
        result = C.c_size_t()
        C.set_last_error(0)
        # A successful BM_CLICK normally destroys its dialog, so do NOT use
        # SMTO_ERRORONEXIT. The observed result and destruction decide success.
        if not self.send(hwnd, message, wparam, lparam, 0x0003, timeout, C.byref(result)):
            raise Refused(f'Win32 message 0x{message:x} failed or timed out (error {C.get_last_error()})')
        self._alive(child, clock)
        return result.value

    def _text(self, child, hwnd, tid, clock):
        buffer = C.create_unicode_buffer(2048)
        size = self._message(child, hwnd, tid, 0x000D, len(buffer), C.addressof(buffer), clock)  # WM_GETTEXT
        if size >= len(buffer) - 1:
            raise Refused('owned control text is too long to match exactly')
        return buffer.value

    def _focused(self, hwnd, tid):
        info = GuiThreadInfo()
        info.cbSize = C.sizeof(info)
        if (self.foreground() != hwnd or not self.gui_info(tid, C.byref(info))
                or info.hwndActive != hwnd or not info.hwndFocus
                or self.ancestor(info.hwndFocus, 2) != hwnd
                or info.flags & 0x1e  # move/size or menu mode (not the caret flag)
                or info.hwndCapture or info.hwndMenuOwner or info.hwndMoveSize):
            raise Refused('foreground/focus drift, capture, or non-interactive dialog')
        return info.hwndFocus

    def locate(self, child, dialog, clock):
        self._check_desktop()
        self._alive(child, clock)
        modals = [hwnd for hwnd in self._enumerate()
                  if self._identity(hwnd)[0] == child.pid and self.visible(hwnd) and self._class(hwnd) == '#32770']
        if not modals:
            return None
        if len(modals) != 1:
            raise Refused('ambiguous owned native dialogs')
        hwnd, = modals
        pid, tid = self._identity(hwnd)
        owner = self.get_window(hwnd, 4)  # GW_OWNER
        if (pid != child.pid or not tid or self.ancestor(hwnd, 2) != hwnd
                or self._identity(owner) != (pid, tid) or not self.visible(owner)
                or self.enabled(owner) or not self.enabled(hwnd)):
            raise Refused('expected an active modal with a disabled owner in the same child thread')
        focus = self._focused(hwnd, tid)
        if self._identity(focus) != (pid, tid):
            raise Refused('focus does not belong to the owned dialog thread')
        if self._text(child, hwnd, tid, clock) != dialog.title:
            raise Refused('owned modal title did not match exactly')
        messages = []
        buttons = []
        for control in self._enumerate(hwnd):
            clock.remaining()
            if self.ancestor(control, 1) != hwnd or not self.visible(control):
                continue
            if self._identity(control) != (pid, tid):
                raise Refused('foreign control in owned dialog')
            kind = self._class(control).casefold()
            if kind == 'static' and self._text(child, control, tid, clock) == dialog.message:
                messages.append(control)
            if kind == 'button':
                control_id = self.get_id(control)
                label = self._text(child, control, tid, clock)
                if control_id == dialog.button_id or label == dialog.button:
                    if control_id != dialog.button_id or label != dialog.button:
                        raise Refused('button label or ID did not match exactly')
                    buttons.append(control)
        if len(messages) != 1 or len(buttons) != 1 or not self.enabled(buttons[0]):
            raise Refused('missing, disabled, or ambiguous dialog message/control')
        if self._focused(hwnd, tid) != focus:
            raise Refused('focus drift while inspecting dialog')
        return Target(pid, tid, hwnd, buttons[0], owner, focus, messages[0])

    def click(self, child, target, dialog, clock):
        if self.locate(child, dialog, clock) != target:
            raise Refused('dialog identity or focus changed before dispatch')
        self._check_desktop()
        if (self._focused(target.hwnd, target.thread) != target.focus
                or self.ancestor(target.button, 1) != target.hwnd
                or self.ancestor(target.message, 1) != target.hwnd
                or self._identity(target.message) != (target.pid, target.thread)
                or not self.visible(target.message)
                or self.get_window(target.hwnd, 4) != target.owner
                or self._identity(target.owner) != (target.pid, target.thread)
                or self.enabled(target.owner) or not self.enabled(target.button)
                or not self.visible(target.button) or self.get_id(target.button) != dialog.button_id):
            raise Refused('dialog target drift before dispatch')
        self._message(child, target.button, target.thread, 0x00F5, 0, 0, clock)  # BM_CLICK

    def closed(self, child, target, clock):
        self._check_desktop()
        self._alive(child, clock)
        if self.exists(target.hwnd) or self.exists(target.button):
            return False
        if (self._identity(target.owner) != (target.pid, target.thread)
                or not self.visible(target.owner) or not self.enabled(target.owner)
                or self.foreground() != target.owner):
            raise Refused('control did not return to the foreground modal owner')
        return True
