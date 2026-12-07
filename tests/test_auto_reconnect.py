#!/usr/bin/python3
"""GUI-level auto-reconnect wiring tests.

No display is needed: ``MainWindow`` methods run on duck-typed stubs.  The
real policy and log reader are covered separately in test_watchdog.py.
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agvpn import watchdog  # noqa: E402
from agvpn.app import MainWindow  # noqa: E402
from agvpn.cli import CliError, Location, VpnStatus  # noqa: E402
from agvpn.i18n import _  # noqa: E402

SEOUL = Location(iso="KR", country="South Korea", city="Seoul", ping=53)
TOKYO = Location(iso="JP", country="Japan", city="Tokyo", ping=30)


class _StatusWindow:
    """Stub for the subset of ``apply_status`` that arms the watchdog."""

    busy = False
    busy_kind = None

    def __init__(self) -> None:
        self.status = VpnStatus(state="unknown")
        self.status_loaded = False
        self._status_seq = 0
        self.endpoint_cache = mock.Mock()
        self.health_monitor = mock.Mock()
        self.watchdog = mock.Mock()
        self.store = types.SimpleNamespace(
            connected_since=None,
            last_location=None,
            set_connected_since=mock.Mock(),
            set_last_location=mock.Mock(),
            add_activity=mock.Mock(),
        )
        self._refresh_ui = mock.Mock()
        self._notify_state = mock.Mock()
        self._remember_recent_location = mock.Mock()
        self._maybe_remember_status_location = mock.Mock()
        self._remember_endpoint = mock.Mock()
        self.current_location = mock.Mock(return_value=None)
        self._location_name = MainWindow._location_name
        self.apply_status = types.MethodType(MainWindow.apply_status, self)


class ApplyStatusWatchdogTests(unittest.TestCase):
    def test_first_connected_arms_and_resets_old_health(self):
        window = _StatusWindow()
        window.apply_status(VpnStatus(state="connected", location="Seoul"))

        window.health_monitor.reset.assert_called_once()
        window.watchdog.connected.assert_called_once()

    def test_repeated_connected_does_not_reset_a_live_failure(self):
        window = _StatusWindow()
        window.apply_status(VpnStatus(state="connected", location="Seoul"))
        window.health_monitor.reset.reset_mock()
        window.watchdog.connected.reset_mock()

        window.apply_status(VpnStatus(state="connected", location="Seoul"))

        window.health_monitor.reset.assert_not_called()
        window.watchdog.connected.assert_not_called()

    def test_disconnected_starts_the_status_grace(self):
        window = _StatusWindow()
        window.apply_status(VpnStatus(state="connected", location="Seoul"))
        window.health_monitor.reset.reset_mock()

        window.apply_status(VpnStatus(state="disconnected"))

        window.watchdog.disconnected.assert_called_once()
        window.health_monitor.reset.assert_not_called()

    def test_a_real_reconnect_resets_and_arms_again(self):
        window = _StatusWindow()
        window.apply_status(VpnStatus(state="connected", location="Seoul"))
        window.apply_status(VpnStatus(state="disconnected"))
        window.health_monitor.reset.reset_mock()
        window.watchdog.connected.reset_mock()

        window.apply_status(VpnStatus(state="connected", location="Seoul"))

        window.health_monitor.reset.assert_called_once()
        window.watchdog.connected.assert_called_once()


class _Monitor:
    def __init__(self, events) -> None:
        self._events = list(events)

    def poll(self):
        return self._events.pop(0) if self._events else None


class _TickWindow:
    """Stub for ``_watchdog_tick`` and ``_watchdog_reconnect``."""

    busy = False
    _excl_op = False
    _alive = True
    _shutting_down = False

    def __init__(self, events) -> None:
        self.health_monitor = _Monitor(events)
        self.watchdog = watchdog.ReconnectWatchdog(grace_seconds=15)
        self.watchdog.connected()
        self.status = VpnStatus(state="connected")
        self.cli = types.SimpleNamespace(available=True)
        self.store = types.SimpleNamespace(last_location=None)
        self.locations = [SEOUL]
        self._watchdog_retry_fallback = False
        self.current_location = mock.Mock(return_value=SEOUL)
        self.toast = mock.Mock()
        self._notify_hidden_error = mock.Mock()
        self._start_connect = mock.Mock()
        self._location_name = MainWindow._location_name
        self._watchdog_tick = types.MethodType(MainWindow._watchdog_tick, self)
        self._watchdog_reconnect = types.MethodType(
            MainWindow._watchdog_reconnect, self
        )

    @property
    def busy_or_excl(self) -> bool:
        return MainWindow.busy_or_excl.fget(self)


class WatchdogTickTests(unittest.TestCase):
    def test_failure_after_grace_starts_one_automatic_connect(self):
        window = _TickWindow(["failure", None])
        with mock.patch("agvpn.app.time.monotonic", side_effect=[100.0, 115.0]):
            window._watchdog_tick()
            window._start_connect.assert_not_called()
            window._watchdog_tick()

        window._start_connect.assert_called_once_with(
            "Seoul", "Seoul", SEOUL, auto=True
        )

    def test_busy_blocks_until_the_operation_finishes(self):
        window = _TickWindow(["failure", None, None])
        window.busy = True
        with mock.patch("agvpn.app.time.monotonic",
                        side_effect=[100.0, 115.0, 116.0]):
            window._watchdog_tick()
            window._watchdog_tick()
            window._start_connect.assert_not_called()
            window.busy = False
            window._watchdog_tick()

        window._start_connect.assert_called_once()

    def test_manual_disarm_prevents_the_connect(self):
        window = _TickWindow(["failure", None])
        window.watchdog.disarm()
        with mock.patch("agvpn.app.time.monotonic", side_effect=[100.0, 115.0]):
            window._watchdog_tick()
            window._watchdog_tick()

        window._start_connect.assert_not_called()

    def test_last_successful_location_wins_over_a_free_form_status(self):
        window = _TickWindow(["failure", None])
        window.store.last_location = SEOUL.to_dict()
        window.current_location.return_value = Location(
            iso="", country="", city="Seoul, South Korea"
        )
        with mock.patch("agvpn.app.time.monotonic", side_effect=[100.0, 115.0]):
            window._watchdog_tick()
            window._watchdog_tick()

        window._start_connect.assert_called_once_with(
            "Seoul", "Seoul", SEOUL, auto=True
        )

    def test_repeated_attempts_do_not_repeat_the_toast(self):
        window = _TickWindow([])
        window.watchdog.attempt_started(0.0)
        window._watchdog_reconnect(100.0)

        window._start_connect.assert_called_once()
        window.toast.assert_not_called()
        window._notify_hidden_error.assert_not_called()

    def test_missing_cli_starts_nothing(self):
        window = _TickWindow([])
        window.cli.available = False
        window._watchdog_reconnect(100.0)

        window._start_connect.assert_not_called()
        self.assertEqual(window.watchdog.attempts, 0)

    def test_no_location_schedules_a_retry(self):
        window = _TickWindow([])
        window.locations = []
        window.current_location.return_value = None
        window._watchdog_reconnect(100.0)

        window._start_connect.assert_not_called()
        self.assertFalse(window.watchdog.should_attempt(129, False))
        self.assertTrue(window.watchdog.should_attempt(130, False))

    def test_a_rejected_saved_location_falls_back_to_the_list(self):
        window = _TickWindow([])
        window.store.last_location = SEOUL.to_dict()
        window._watchdog_retry_fallback = True
        window.current_location.return_value = None
        window.locations = [SEOUL, TOKYO]
        window._watchdog_reconnect(100.0)

        window._start_connect.assert_called_once_with(
            "Tokyo", "Tokyo", TOKYO, auto=True
        )

    def test_no_alternative_location_disarms(self):
        window = _TickWindow([])
        window.store.last_location = SEOUL.to_dict()
        window._watchdog_retry_fallback = True
        window.current_location.return_value = None
        window.locations = [SEOUL]
        window._watchdog_reconnect(100.0)

        window._start_connect.assert_not_called()
        self.assertFalse(window.watchdog.armed)


class _DisconnectWindow:
    """Stub for the early disarm in a manual disconnect."""

    busy = False
    _excl_op = False

    def __init__(self) -> None:
        self.cli = types.SimpleNamespace(available=True)
        self.watchdog = mock.Mock()
        self.toast = mock.Mock()
        self._auto_connect_done = False
        self._pending_target = None
        self._switching = False
        self._previous_location = None
        self._rollback_attempted = False
        self._op_cancel = None
        self._next_op_id = mock.Mock(return_value=1)
        self.set_busy = mock.Mock()
        self.run_async = mock.Mock()
        self.disconnect = types.MethodType(MainWindow.disconnect, self)

    @property
    def busy_or_excl(self) -> bool:
        return MainWindow.busy_or_excl.fget(self)


class ManualDisconnectTests(unittest.TestCase):
    def test_disconnect_disarms_before_the_cli_runs(self):
        window = _DisconnectWindow()
        window.disconnect()

        window.watchdog.disarm.assert_called_once()
        window.run_async.assert_called_once()
        self.assertTrue(window._auto_connect_done)

    def test_busy_disconnect_does_not_disarm(self):
        window = _DisconnectWindow()
        window.busy = True
        window.disconnect()

        window.watchdog.disarm.assert_not_called()
        window.run_async.assert_not_called()
        window.toast.assert_called_once()


class _CancelWindow:
    """Stub for cancelling a connect/disconnect operation."""

    busy = True
    busy_kind = "connect"
    _shutting_down = False

    def __init__(self, status=None) -> None:
        self._switching = False
        self._previous_location = None
        self._op_id = 5
        self._op_cancel = None
        self._pending_target = None
        self.cli = types.SimpleNamespace(
            cancel=mock.Mock(),
            status=mock.Mock(return_value=status
                             if status is not None
                             else VpnStatus(state="connected")),
        )
        self.watchdog = mock.Mock()
        self.toast = mock.Mock()
        self.set_busy = mock.Mock()
        self.refresh_status = mock.Mock()
        self._cancel_pending = False
        self._after_cancel = None
        self.run_async = lambda job, done, *args: done(job())

        def clear_busy():
            self.busy = False

        self.clear_busy = clear_busy
        self.cancel_operation = types.MethodType(MainWindow.cancel_operation, self)
        self._finish_cancel = types.MethodType(MainWindow._finish_cancel, self)
        self._rearm_watchdog_if_connected = types.MethodType(
            MainWindow._rearm_watchdog_if_connected, self
        )


class CancelOperationTests(unittest.TestCase):
    def test_cancel_keeps_the_watchdog_armed_after_the_worker_stops(self):
        window = _CancelWindow()
        window.cancel_operation()

        # The old worker is still dying: no status decision yet.
        window.set_busy.assert_called_once()
        window.watchdog.connected.assert_not_called()
        window.watchdog.disarm.assert_not_called()

        window._finish_cancel()
        window.watchdog.connected.assert_called_once()
        window.watchdog.disarm.assert_not_called()
        window.refresh_status.assert_called_once()

    def test_cancel_with_the_tunnel_down_does_not_arm(self):
        window = _CancelWindow(VpnStatus(state="disconnected"))
        window.cancel_operation()
        window._finish_cancel()

        window.watchdog.connected.assert_not_called()
        window.watchdog.disarm.assert_not_called()

    def test_cancel_retries_once_when_the_status_call_fails(self):
        window = _CancelWindow()
        window.cli.status.side_effect = [
            CliError("busy", kind="busy"),
            VpnStatus(state="connected"),
        ]
        window.cancel_operation()
        window._finish_cancel()

        self.assertEqual(window.cli.status.call_count, 2)
        window.watchdog.connected.assert_called_once()


class _DisconnectResultWindow:
    """Stub for the failure branches of a disconnect operation."""

    busy = False
    _shutting_down = False

    def __init__(self) -> None:
        self._op_id = 3
        self._op_cancel = None
        self.status = VpnStatus(state="connected")
        self.watchdog = mock.Mock()
        self.cli = types.SimpleNamespace(
            status=mock.Mock(return_value=VpnStatus(state="connected"))
        )
        # The real run_async hops to the main loop; the stub runs it inline.
        self.run_async = lambda job, done, *args: done(job())
        self.apply_status = mock.Mock()
        self.clear_busy = mock.Mock()
        self.hide_banner = mock.Mock()
        self.toast = mock.Mock()
        self.show_error = mock.Mock()
        self._error_details = MainWindow._error_details
        self._notify_hidden_error = mock.Mock()
        self.refresh_status = mock.Mock()
        self._disconnect_done = types.MethodType(MainWindow._disconnect_done, self)
        self._disconnect_error = types.MethodType(
            MainWindow._disconnect_error, self
        )
        self._rearm_watchdog_if_connected = types.MethodType(
            MainWindow._rearm_watchdog_if_connected, self
        )


class FailedDisconnectTests(unittest.TestCase):
    def test_service_still_up_rearms_the_watchdog(self):
        window = _DisconnectResultWindow()
        window._disconnect_done(
            (result("still up"), VpnStatus(state="connected")), 3
        )

        window.watchdog.connected.assert_called_once()

    def test_failed_disconnect_rearms_when_the_fresh_status_is_connected(self):
        window = _DisconnectResultWindow()
        window._disconnect_error(
            CliError("no password", kind="auth_cancelled"), 3
        )

        window.watchdog.connected.assert_called_once()

    def test_successful_disconnect_is_not_undone_by_the_watchdog(self):
        window = _DisconnectResultWindow()
        window.cli.status.return_value = VpnStatus(state="disconnected")
        window._disconnect_error(CliError("timeout", kind="timeout"), 3)

        window.watchdog.connected.assert_not_called()


class _ConnectWindow:
    """Stub for the auto branches of ``_connect_done``/``_connect_error``."""

    busy = False
    busy_kind = None

    def __init__(self, status_state: str = "connected") -> None:
        self._op_id = 7
        self._op_cancel = None
        self.status = VpnStatus(state=status_state)
        self.status_loaded = True
        self._previous_location = None
        self._switching = False
        self._pending_target = None
        self._rollback_attempted = False
        self._watchdog_retry_fallback = False
        self.store = types.SimpleNamespace(
            set_last_location=mock.Mock(),
            add_activity=mock.Mock(),
        )
        self.endpoint_cache = types.SimpleNamespace(invalidate=mock.Mock())
        self.health_monitor = mock.Mock()
        self.watchdog = mock.Mock()
        self.watchdog.attempts = 1
        self.apply_status = mock.Mock()
        self.clear_busy = mock.Mock()
        self.hide_banner = mock.Mock()
        self.current_location = mock.Mock(return_value=SEOUL)
        self.toast = mock.Mock()
        self._notify_state = mock.Mock()
        self._notify_hidden_error = mock.Mock()
        self._remember_recent_location = mock.Mock()
        self.show_error = mock.Mock()
        self._rollback_to = mock.Mock()
        self.refresh_status = mock.Mock()
        self._location_name = MainWindow._location_name
        self._connect_done = types.MethodType(MainWindow._connect_done, self)
        self._connect_error = types.MethodType(MainWindow._connect_error, self)
        self._cli_missing = mock.Mock()


def result(text: str = ""):
    return types.SimpleNamespace(text=text)


class AutoConnectResultTests(unittest.TestCase):
    def test_auto_success_resets_health_and_reports_recovery(self):
        window = _ConnectWindow("connected")
        window._connect_done(
            (result(), VpnStatus(state="connected"), ""), 7, auto=True
        )

        window.health_monitor.reset.assert_called_once()
        window.watchdog.attempt_succeeded.assert_called_once()
        window.toast.assert_called_with(
            _("VPN восстановлен"), "🇰🇷 Seoul", error=False
        )
        window.store.add_activity.assert_called_with(
            "connect", "VPN восстановлен", "Seoul"
        )
        window._notify_state.assert_called_once()
        window.show_error.assert_not_called()
        window._rollback_to.assert_not_called()

    def test_auto_failure_schedules_a_retry_without_a_modal_error(self):
        window = _ConnectWindow("connected")
        window._connect_done(
            (result("boom"), VpnStatus(state="disconnected"), ""),
            7, auto=True,
        )

        window.watchdog.attempt_failed.assert_called_once()
        window.show_error.assert_not_called()
        window._rollback_to.assert_not_called()
        window.toast.assert_called_with(
            _("Не удалось восстановить VPN"),
            _("Повторим попытку автоматически."),
            error=True,
        )
        window.refresh_status.assert_called_once()

    def test_auto_still_connecting_schedules_a_retry(self):
        window = _ConnectWindow("connected")
        window._connect_done(
            (result(), VpnStatus(state="connecting"), ""), 7, auto=True
        )

        window.watchdog.attempt_failed.assert_called_once()
        window.show_error.assert_not_called()
        window.toast.assert_called_with(
            _("Восстановление продолжается"),
            _("Повторим попытку автоматически, если туннель не поднимется."),
            error=False,
        )

    def test_auto_auth_error_disarms_instead_of_looping(self):
        window = _ConnectWindow("disconnected")
        window._connect_error(
            CliError("no password", kind="auth_failed"), 7, auto=True
        )

        window.watchdog.disarm.assert_called_once()
        window.watchdog.attempt_failed.assert_not_called()
        window.toast.assert_called_with(
            _("Автовосстановление остановлено"),
            _("Подключитесь вручную, если VPN не восстановился."),
            error=True,
        )
        window.show_error.assert_not_called()

    def test_auto_unknown_location_retries_with_a_fallback_first(self):
        window = _ConnectWindow("disconnected")
        window._connect_error(
            CliError("no such location", kind="location"), 7, auto=True
        )

        window.watchdog.attempt_failed.assert_called_once()
        window.watchdog.disarm.assert_not_called()
        self.assertTrue(window._watchdog_retry_fallback)

    def test_auto_unknown_fallback_disarms(self):
        window = _ConnectWindow("disconnected")
        window._watchdog_retry_fallback = True
        window._connect_error(
            CliError("no such location", kind="location"), 7, auto=True
        )

        window.watchdog.disarm.assert_called_once()

    def test_manual_success_restarts_the_backoff(self):
        window = _ConnectWindow("connected")
        window._connect_done(
            (result(), VpnStatus(state="connected"), ""), 7, auto=False
        )

        window.watchdog.reset.assert_called_once()
        window.watchdog.attempt_succeeded.assert_not_called()

    def test_auto_service_error_retries_quietly(self):
        window = _ConnectWindow("connected")
        window._connect_error(
            CliError("service failed", kind="service"), 7, auto=True
        )

        window.watchdog.attempt_failed.assert_called_once()
        window.show_error.assert_not_called()
        window.refresh_status.assert_called_once()


if __name__ == "__main__":
    unittest.main()
