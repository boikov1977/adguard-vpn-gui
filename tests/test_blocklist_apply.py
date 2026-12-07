#!/usr/bin/python3
"""Cancelling a bulk blocklist apply must not leave the mode switched."""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agvpn.app import MainWindow  # noqa: E402
from agvpn.cli import CliError, VpnStatus  # noqa: E402


class _ApplyWindow:
    def __init__(self) -> None:
        self.status = VpnStatus(state="disconnected")
        self._blocklist_op = False
        self._blocklist_cancel = None
        self._excl_op = False
        self.exclusion_mode = "selective"
        self.cli = mock.Mock()
        self.cli.exclusions.return_value = []
        self.exclusions_page = mock.Mock()
        self.set_busy = mock.Mock()
        self.clear_busy = mock.Mock()
        self.toast = mock.Mock()
        self.show_error = mock.Mock()
        self._error_details = MainWindow._error_details
        self.load_exclusions = mock.Mock()
        self._after_blocklist_failure = mock.Mock()
        self._after_exclusions = mock.Mock()
        self._update_exclusion_badge = mock.Mock()
        self.hide_banner = mock.Mock()
        self.store = types.SimpleNamespace(add_activity=mock.Mock())
        self.current_location = mock.Mock(return_value=None)
        self._start_blocklist_apply = types.MethodType(
            MainWindow._start_blocklist_apply, self
        )
        self.cancel_blocklist = types.MethodType(
            MainWindow.cancel_blocklist, self
        )

    def run_async(self, job, done, failed) -> None:
        try:
            result = job()
        except Exception as exc:
            failed(exc)
        else:
            done(result)


class BlocklistCancelTests(unittest.TestCase):
    DATA = types.SimpleNamespace(count=2, domains=["a.com", "b.com"])

    def test_cancel_before_the_job_starts_does_not_switch_mode(self):
        window = _ApplyWindow()
        window.set_busy.side_effect = lambda *args, **kwargs: window.cancel_blocklist()

        window._start_blocklist_apply(self.DATA, "replace")

        window.cli.set_exclusion_mode.assert_not_called()
        window.cli.clear_exclusions.assert_not_called()
        window.cli.add_exclusions.assert_not_called()
        window.load_exclusions.assert_called_once_with(force=True)
        self.assertEqual(window.exclusion_mode, "selective")

    def test_cancel_after_the_mode_switch_restores_the_old_mode(self):
        window = _ApplyWindow()
        window.cli.set_exclusion_mode.side_effect = (
            lambda mode: window.cancel_blocklist()
        )

        window._start_blocklist_apply(self.DATA, "replace")

        self.assertEqual(
            [call.args[0] for call in window.cli.set_exclusion_mode.call_args_list],
            ["general", "selective"],
        )
        window.cli.exclusions.assert_not_called()
        window.cli.clear_exclusions.assert_not_called()
        window.cli.add_exclusions.assert_not_called()
        self.assertEqual(window.exclusion_mode, "selective")


if __name__ == "__main__":
    unittest.main()
