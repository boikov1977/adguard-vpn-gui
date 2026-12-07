#!/usr/bin/python3
"""Cancelling connect/disconnect must gate new operations until the CLI dies."""
from __future__ import annotations

import threading
import types
import unittest
from pathlib import Path
import sys
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agvpn.app import MainWindow  # noqa: E402
from agvpn.cli import CliError, Location  # noqa: E402


class _CancelWindow:
    def __init__(self) -> None:
        self.busy = True
        self.busy_kind = "connect"
        self.pending_state = None
        self._excl_op = False
        self._op_id = 1
        self._op_cancel = threading.Event()
        self._switching = False
        self._previous_location = None
        self._pending_target = None
        self._cancel_pending = False
        self._after_cancel = None
        self.cli = mock.Mock()
        self.set_busy = mock.Mock()

        def clear_busy() -> None:
            self.busy = False
            self.busy_kind = None

        self.clear_busy = mock.Mock(side_effect=clear_busy)
        self.toast = mock.Mock()
        self._rearm_watchdog_if_connected = mock.Mock()
        self.refresh_status = mock.Mock()
        self._check_after_cancel = mock.Mock()
        self._connect_error = types.MethodType(MainWindow._connect_error, self)
        self._finish_cancel = types.MethodType(MainWindow._finish_cancel, self)

    @property
    def busy_or_excl(self) -> bool:
        return MainWindow.busy_or_excl.fget(self)


class CancelGateTests(unittest.TestCase):
    def test_cancel_keeps_the_gate_closed(self):
        window = _CancelWindow()
        event = window._op_cancel
        MainWindow.cancel_operation(window)

        self.assertTrue(window._cancel_pending)
        self.assertTrue(window.busy_or_excl)
        self.assertTrue(window.busy)
        window.cli.cancel.assert_called_once_with(event)
        window.clear_busy.assert_not_called()
        window.set_busy.assert_called_once()

    def test_old_worker_callback_opens_the_gate(self):
        window = _CancelWindow()
        MainWindow.cancel_operation(window)
        window._connect_error(
            CliError("cancelled", kind="cancelled"), op_id=1)

        self.assertFalse(window._cancel_pending)
        self.assertFalse(window.busy_or_excl)
        window.clear_busy.assert_called_once()
        window._rearm_watchdog_if_connected.assert_called_once()
        window.refresh_status.assert_called_once()

    def test_cancelled_switch_runs_the_after_cancel_check(self):
        window = _CancelWindow()
        previous = Location("FI", "Finland", "Helsinki")
        window._switching = True
        window._previous_location = previous
        MainWindow.cancel_operation(window)
        self.assertEqual(window._after_cancel, ("switch", previous))

        window._connect_error(
            CliError("cancelled", kind="cancelled"), op_id=1)
        window._check_after_cancel.assert_called_once_with(previous)
        window.refresh_status.assert_not_called()


if __name__ == "__main__":
    unittest.main()
