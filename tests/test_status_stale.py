#!/usr/bin/python3
"""A failed status poll must not keep presenting the old state as protection.

No display is needed: the real ``MainWindow`` methods run on a duck-typed
stub, and the presentation rule is a pure function.
"""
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
from agvpn.i18n import _  # noqa: E402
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


class _StatusWidgetsWindow:
    """Duck-typed window for the pure status-summary part of the sidebar."""

    def __init__(self, failures: int, loaded: bool = False,
                 state: str = "unknown") -> None:
        self.status = VpnStatus(state=state)
        self.status_loaded = loaded
        self.status_stale = False
        self.pending_state = None
        self._status_failures = failures
        self.busy = False
        self.busy_kind = None
        self._cancel_pending = False
        self.cli = types.SimpleNamespace(available=True)
        self.power = mock.Mock()
        self.cancel_btn = mock.Mock()
        self.side_status_title = mock.Mock()
        self.side_status_sub = mock.Mock()
        self.status_pill = mock.Mock()
        self.status_pill.get_style_context.return_value = mock.Mock()
        self._indicator = None
        self._last_page = ""
        self.dashboard = mock.Mock()
        self.locations_page = mock.Mock()


class StatusSummaryTests(unittest.TestCase):
    def _texts(self, failures: int) -> tuple[str, str, str]:
        window = _StatusWidgetsWindow(failures)
        MainWindow._update_status_widgets(window)
        return (
            window.side_status_title.set_text.call_args[0][0],
            window.side_status_sub.set_text.call_args[0][0],
            window.status_pill.set_text.call_args[0][0],
        )

    def test_initial_check_is_explicit(self):
        self.assertEqual(
            self._texts(0),
            (_("Проверяем статус…"), _("Спрашиваем adguardvpn-cli"),
             f"● {_('Проверка…')}"),
        )

    def test_first_failure_stops_claiming_that_check_is_in_progress(self):
        self.assertEqual(
            self._texts(1),
            (_("Статус неизвестен"), _("Нажмите «Обновить»"),
             f"● {_('Неизвестно')}"),
        )

    def test_repeated_failure_names_the_cli_and_the_next_step(self):
        self.assertEqual(
            self._texts(2),
            (_("CLI не отвечает"), _("Проверьте сеть и журнал CLI."),
             f"● {_('CLI не отвечает')}"),
        )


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

    def test_repeated_failure_toast_points_to_network_and_cli_log(self):
        window = _StatusWindow()
        window._status_failures = 2
        MainWindow._status_error(
            window, CliError("timed out", kind="timeout"), False, 0)
        window.toast.assert_called_once_with(
            _("CLI не отвечает"), _("Проверьте сеть и журнал CLI."), error=True)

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
