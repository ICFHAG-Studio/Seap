"""Narrow Win32 backend: a standard owned modal and one targeted BM_CLICK."""

import ctypes as C
from ctypes import wintypes as W
import os

from .model import Refused, Target


class GuiThreadInfo(C.Structure):
    _fields_ = [('cbSize', W.DWORD), ('flags', W.DWORD), ('hwndActive', W.HWND),
                ('hwndFocus', W.HWND), ('hwndCapture', W.HWND), ('hwndMenuOwner', W.HWND),
                ('hwndMoveSize', W.HWND), ('hwndCaret', W.HWND), ('rcCaret', W.RECT)]


class UserObjectFlags(C.Structure):
    _fields_ = [('fInherit', W.BOOL), ('fReserved', W.BOOL), ('dwFlags', W.DWORD)]


def bind(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = arguments
    return function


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
        self.session_info = bind(wts, 'WTSQuerySessionInformationW', boolean, W.HANDLE,
                                 dword, C.c_int, C.POINTER(C.c_void_p), C.POINTER(dword))
        self.free_session_info = bind(wts, 'WTSFreeMemory', None, C.c_void_p)
        self.desktop = None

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
            self.close_desktop(handle)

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
