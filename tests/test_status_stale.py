#!/usr/bin/python3
"""A failed status poll must not keep presenting the old state as protection.

No display is needed: the real ``MainWindow`` methods run on a duck-typed
stub, and the presentation rule is a pure function.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agvpn.app import MainWindow  # noqa: E402
from agvpn.cli import CliError, VpnStatus  # noqa: E402
from agvpn.widgets import effective_status_state  # noqa: E402


class EffectiveStatusStateTests(unittest.TestCase):
    def test_loaded_fresh_status_is_shown_as_is(self):
        self.assertEqual(
            effective_status_state("connected", loaded=True, stale=False),
            "connected",
        )

    def test_failed_poll_is_stale_not_connected(self):
        self.assertEqual(
            effective_status_state("connected", loaded=True, stale=True),
            "stale",
        )

    def test_not_loaded_is_unknown(self):
        self.assertEqual(
            effective_status_state("connected", loaded=False, stale=False),
            "unknown",
        )

    def test_pending_connect_wins_over_stale(self):
        self.assertEqual(
            effective_status_state(
                "connected", loaded=True, stale=True, pending="connecting"),
            "connecting",
        )


class _StatusWindow:
    def __init__(self) -> None:
        self.status = VpnStatus(state="connected")
        self.status_loaded = True
        self.status_stale = False
        self._status_seq = 0
        self._status_inflight = True
        self._status_failures = 0
        self._next_poll = 0.0
        self._alive = True
        self._shutting_down = False
        self._status_refresh_pending = False
        self.toast = mock.Mock()
        self._refresh_static_ui = mock.Mock()
        self._schedule_status_poll = mock.Mock()
        self._schedule_pending_status_event = mock.Mock()
        self._maybe_autoconnect = mock.Mock()
        self._cli_missing = mock.Mock()
        self.apply_status = mock.Mock()

    def _run_pending_status(self) -> None:
        pass


class StatusStaleTests(unittest.TestCase):
    def test_poll_error_marks_the_last_status_stale(self):
        window = _StatusWindow()
        MainWindow._status_error(
            window, CliError("timed out", kind="timeout"), False, 0)
        self.assertTrue(window.status_stale)
        self.assertEqual(window._status_failures, 1)
        # The last answer is kept for diagnostics...
        self.assertEqual(window.status.state, "connected")
        # ...but it is no longer presented as fresh.
        self.assertEqual(
            effective_status_state(
                window.status.state,
                loaded=window.status_loaded,
                stale=window.status_stale,
            ),
            "stale",
        )

    def test_successful_poll_clears_stale(self):
        window = _StatusWindow()
        window.status_stale = True
        window._status_failures = 2
        window._status_inflight = True
        MainWindow._status_done(window, VpnStatus(state="connected"), False, 0)
        self.assertFalse(window.status_stale)
        self.assertEqual(window._status_failures, 0)
        window.apply_status.assert_called_once()

    def test_session_timer_is_not_shown_for_stale_status(self):
        window = _StatusWindow()
        window.status_stale = True
        window.store = mock.Mock(connected_since=0)
        self.assertEqual(MainWindow.session_text(window), "—")

    def test_power_button_refreshes_instead_of_acting_on_stale_status(self):
        window = mock.Mock()
        window.busy_or_excl = False
        window.status_loaded = True
        window.status_stale = True
        window.refresh_status = mock.Mock()
        window.toast = mock.Mock()
        window.disconnect = mock.Mock()
        window.connect_to = mock.Mock()

        MainWindow.toggle_connection(window)

        window.refresh_status.assert_called_once()
        window.disconnect.assert_not_called()
        window.connect_to.assert_not_called()


if __name__ == "__main__":
    unittest.main()
