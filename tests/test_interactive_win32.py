"""Exercise the real matching logic with a window table, never a desktop."""

import ctypes as C
import os
from ctypes import wintypes as W
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from integrations.unreal.interactive.model import Clock, Dialog, Refused, Target
from integrations.unreal.interactive.win32 import WindowsBackend, StartupInfoEx


class WindowsLaunchTests(unittest.TestCase):
    def setUp(self):
        self.backend = object.__new__(WindowsBackend)
        self.backend.desktop = 'isolatedqa'
        self.backend._check_desktop = Mock()
        self.child = self.backend.new_child()

    def test_create_process_gets_explicit_desktop_and_only_stdio_handles(self):
        api = self.backend
        handles = (W.HANDLE * 2)(12, 13)
        executable = r'C:\Program Files\QA\Fixture.exe'
        args = [executable, 'space here']

        def init(storage, count, flags, size):
            self.assertEqual((count, flags), (1, 0))
            size._obj.value = 64
            return storage is not None

        def create(app, command, sa, ta, inherit, flags, env, cwd, startup, process):
            self.assertEqual(app, executable)
            self.assertEqual(command.value, f'"{executable}" "space here"')
            self.assertEqual((sa, ta, inherit, flags, cwd), (None, None, True, 0x08080400, r'C:\QA'))
            self.assertEqual(''.join(env), 'Path=α\0TEMP=β\0\0')
            info = startup._obj.info
            self.assertEqual(info.cb, C.sizeof(StartupInfoEx))
            self.assertEqual(info.lpDesktop, r'WinSta0\isolatedqa')
            self.assertEqual((info.hStdInput, info.hStdOutput, info.hStdError), (12, 13, 13))
            process._obj.pid = 42
            process._obj.tid = 43
            process._obj.process = 100
            process._obj.thread = 101
            return True

        api.init_attributes = Mock(side_effect=init)
        api.update_attributes = Mock(return_value=True)
        api.delete_attributes = Mock()
        api.create_process = Mock(side_effect=create)
        api._launch(self.child, args, executable, r'C:\QA', {'TEMP': 'β', 'Path': 'α'}, handles)
        storage = api.update_attributes.call_args.args[0]
        api.update_attributes.assert_called_once_with(storage, 0, 0x00020002, handles, C.sizeof(handles), None, None)
        api.delete_attributes.assert_called_once_with(storage)
        self.assertEqual(self.child.pid, 42)

    def test_binding_checks_actual_original_thread_and_active_desktop(self):
        api = self.backend
        self.child.info.tid = 43
        self.child.info.thread = 101
        self.child.info.process = 100
        api.wait_handle = Mock(return_value=258)
        api.get_desktop = Mock(return_value=200)
        api._name = Mock(return_value='IsolatedQA')
        api._object_info = Mock(return_value=W.BOOL(True))
        api.verify_binding(self.child, Clock(3))
        api.get_desktop.assert_called_once_with(43)
        self.assertEqual(api.wait_handle.call_args_list[1].args, (101, 0))
        for name, is_input in (('Default', True), ('IsolatedQA', False)):
            with self.subTest(name=name, is_input=is_input):
                api._name.return_value = name
                api._object_info.return_value = W.BOOL(is_input)
                with self.assertRaisesRegex(Refused, 'child desktop binding'):
                    api.verify_binding(self.child, Clock(3))
        api.wait_handle.side_effect = [258, 0]
        with self.assertRaisesRegex(Refused, 'original child thread'):
            api.verify_binding(self.child, Clock(3))

    def test_timeout_still_allows_both_handles_to_close(self):
        self.child.info.process = 100
        self.child.info.thread = 101
        self.backend.wait_handle = Mock(return_value=258)
        self.backend.close_handle = Mock(side_effect=[False, True])
        with self.assertRaises(subprocess.TimeoutExpired):
            self.child.wait(timeout=5)
        with self.assertRaisesRegex(OSError, 'child thread'):
            self.child.close()
        self.assertEqual([call.args for call in self.backend.close_handle.call_args_list], [(101,), (100,)])


class WindowTable(WindowsBackend):
    def __init__(self):
        # Identity, class and text for the owner, modal, static and button.
        self.windows = {
            10: (42, 3, 'MainWindow', 'Owner'),
            11: (42, 3, '#32770', 'Title'),
            12: (42, 3, 'Static', 'Message'),
            13: (42, 3, 'Button', 'Yes'),
        }
        self.top = [10, 11]
        self.controls = [12, 13]
        self.visible = lambda hwnd: hwnd in self.windows
        self.exists = self.visible
        self.enabled = lambda hwnd: hwnd != 10
        self.get_id = lambda hwnd: 6
        self.get_window = lambda hwnd, _: 10
        self.foreground = lambda: self.active
        self.active = 11
        self.focus = 13
        self._message = Mock()

    def _check_desktop(self):
        pass

    def _enumerate(self, parent=None):
        return self.top if parent is None else self.controls

    def _identity(self, hwnd):
        return self.windows.get(hwnd, (0, 0))[:2]

    def _class(self, hwnd):
        return self.windows[hwnd][2]

    def _text(self, child, hwnd, tid, clock):
        return self.windows[hwnd][3]

    def ancestor(self, hwnd, _):
        return 11

    def gui_info(self, tid, pointer):
        pointer._obj.hwndActive = self.active
        pointer._obj.hwndFocus = self.focus
        return True


class WindowsMatchingTests(unittest.TestCase):
    def setUp(self):
        self.backend = WindowTable()
        self.child = SimpleNamespace(pid=42, poll=lambda: None)
        self.dialog = Dialog('Title', 'Message', 'Yes', 6)
        self.clock = Clock(3)

    def locate(self):
        return self.backend.locate(self.child, self.dialog, self.clock)

    @unittest.skipUnless(os.name == 'nt', 'Win32 DLL binding check')
    def test_native_signatures_bind_without_inspecting_desktop(self):
        self.assertIsNone(WindowsBackend().desktop)

    def test_only_exact_control_dispatched(self):
        target = self.locate()
        self.assertEqual(target, Target(42, 3, 11, 13, 10, 13, 12))
        self.backend.click(self.child, target, self.dialog, self.clock)
        self.backend._message.assert_called_once_with(self.child, 13, 3, 0x00F5, 0, 0, self.clock)

    def test_other_process_is_not_a_candidate(self):
        self.backend.windows[11] = (43, 3, '#32770', 'Title')
        self.assertIsNone(self.locate())
        self.backend._message.assert_not_called()

    def test_multiple_owned_modals_are_ambiguous(self):
        self.backend.windows[14] = (42, 3, '#32770', 'Other modal')
        self.backend.top.append(14)
        with self.assertRaisesRegex(Refused, 'ambiguous'):
            self.locate()
        self.backend._message.assert_not_called()

    def test_multiple_matching_controls_are_ambiguous(self):
        self.backend.controls.append(14)
        self.backend.windows[14] = self.backend.windows[13]
        with self.assertRaisesRegex(Refused, 'ambiguous'):
            self.locate()

    def test_text_and_id_are_exact(self):
        originals = self.backend.windows.copy()
        for hwnd, text in ((11, 'title'), (12, 'Message!'), (13, '&Yes')):
            with self.subTest(hwnd=hwnd):
                self.backend.windows[hwnd] = (*originals[hwnd][:3], text)
                with self.assertRaises(Refused):
                    self.locate()
                self.backend.windows[hwnd] = originals[hwnd]
        self.backend.get_id = lambda _: 5
        with self.assertRaisesRegex(Refused, 'ID did not match'):
            self.locate()

    def test_changed_foreground_or_handle_never_dispatches(self):
        target = self.locate()
        self.backend.active = 10
        with self.assertRaisesRegex(Refused, 'foreground/focus drift'):
            self.backend.click(self.child, target, self.dialog, self.clock)
        self.backend.active = 11
        self.backend.windows[14] = self.backend.windows.pop(12)
        self.backend.controls[0] = 14
        with self.assertRaisesRegex(Refused, 'identity or focus changed'):
            self.backend.click(self.child, target, self.dialog, self.clock)
        self.backend._message.assert_not_called()

    def test_final_send_check_rejects_reused_button_handle(self):
        self.backend.windows[13] = (99, 3, 'Button', 'Yes')
        self.backend.send = Mock()
        with self.assertRaisesRegex(Refused, 'no longer belongs'):
            WindowsBackend._message(self.backend, self.child, 13, 3, 0x00F5, 0, 0, self.clock)
        self.backend.send.assert_not_called()

    def test_closed_requires_destruction_and_returned_control(self):
        target = self.locate()
        self.assertFalse(self.backend.closed(self.child, target, self.clock))
        del self.backend.windows[11], self.backend.windows[13]
        with self.assertRaisesRegex(Refused, 'control did not return'):
            self.backend.closed(self.child, target, self.clock)
        self.backend.active = 10
        self.backend.enabled = lambda _: True
        self.assertTrue(self.backend.closed(self.child, target, self.clock))
