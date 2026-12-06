#!/usr/bin/python3
"""Tunnel health reader and reconnect policy tests.

Both pieces are pure Python: no GTK, no display, no real CLI.
Run:  python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agvpn import tunnel, watchdog  # noqa: E402


def line(text: str, stamp: str = "06.12.2026 18:49:08.000000") -> str:
    return f"{stamp} INFO [4085] {text}\n"


FAILURE = "VPNCORE pinger_handler: [0] Failed to ping location"
TIMEOUT = "VPNCLIENT vpn_upstream_handler: [0] Health check error: Health check has timed out (1)"
CANCEL = "VPNCLIENT vpn_upstream_handler: [0] Health check error: CANCEL (1)"
WAITING = "VPNCORE raise_state: [0] VPN_SS_WAITING_RECOVERY"
DISCONNECTED = "VPNCORE raise_state: [0] VPN_SS_DISCONNECTED"
CONNECTED = "VPNCORE raise_state: [0] VPN_SS_CONNECTED"


class HealthMonitorTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "tunnel.log"

    def monitor(self) -> tunnel.HealthMonitor:
        return tunnel.HealthMonitor(self.path)

    def append(self, *lines: str) -> None:
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write("".join(line(text) for text in lines))

    def test_existing_history_is_not_reported(self):
        self.path.write_text(line(FAILURE), encoding="utf-8")
        monitor = self.monitor()

        self.assertIsNone(monitor.poll())
        self.assertFalse(monitor.unhealthy)

        self.append(FAILURE)
        self.assertEqual(monitor.poll(), "failure")
        self.assertTrue(monitor.unhealthy)

    def test_connected_clears_failure(self):
        self.path.write_text(line(CONNECTED), encoding="utf-8")
        monitor = self.monitor()
        monitor.poll()

        self.append(FAILURE)
        self.assertEqual(monitor.poll(), "failure")
        self.append(CONNECTED)
        self.assertEqual(monitor.poll(), "recovered")
        self.assertFalse(monitor.unhealthy)

    def test_transient_failure_and_recovery_in_one_chunk_is_silent(self):
        self.path.write_text(line(CONNECTED), encoding="utf-8")
        monitor = self.monitor()
        monitor.poll()

        self.append(FAILURE, CONNECTED)
        self.assertIsNone(monitor.poll())
        self.assertFalse(monitor.unhealthy)

    def test_waiting_recovery_and_disconnected_are_failures(self):
        self.path.write_text(line(CONNECTED), encoding="utf-8")
        monitor = self.monitor()
        monitor.poll()

        self.append(WAITING)
        self.assertEqual(monitor.poll(), "failure")
        self.append(CONNECTED)
        self.assertEqual(monitor.poll(), "recovered")

        self.append(DISCONNECTED)
        self.assertEqual(monitor.poll(), "failure")

    def test_health_check_errors_are_failures(self):
        for text in (TIMEOUT, CANCEL):
            with self.subTest(text=text):
                self.path.write_text(line(CONNECTED), encoding="utf-8")
                monitor = self.monitor()
                monitor.poll()
                self.append(text)
                self.assertEqual(monitor.poll(), "failure")

    def test_unrelated_lines_are_ignored(self):
        self.path.write_text(line(CONNECTED), encoding="utf-8")
        monitor = self.monitor()
        monitor.poll()

        self.append(
            "VPNCORE pinger_handler: [0] Using endpoint: name=x, address=1.2.3.4:443, relay=none, ping=10ms",
            "UPSTREAM_MUX child_upstream_handler: [5] Error on upstream id=17 is non-fatal",
        )
        self.assertIsNone(monitor.poll())
        self.assertFalse(monitor.unhealthy)

    def test_partial_line_is_held_until_newline(self):
        self.path.write_text(line(CONNECTED), encoding="utf-8")
        monitor = self.monitor()
        monitor.poll()

        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line(FAILURE).rstrip("\n"))
        self.assertIsNone(monitor.poll())

        with self.path.open("a", encoding="utf-8") as handle:
            handle.write("\n")
        self.assertEqual(monitor.poll(), "failure")

    def test_file_created_after_start_is_read_from_beginning(self):
        monitor = self.monitor()
        self.assertIsNone(monitor.poll())

        self.path.write_text(line(FAILURE), encoding="utf-8")
        self.assertEqual(monitor.poll(), "failure")

    def test_reset_ignores_old_failures_but_watches_new_ones(self):
        self.path.write_text(line(CONNECTED), encoding="utf-8")
        monitor = self.monitor()
        monitor.poll()
        self.append(FAILURE)
        self.assertEqual(monitor.poll(), "failure")

        monitor.reset()
        self.assertFalse(monitor.unhealthy)
        self.assertIsNone(monitor.poll())

        self.append(FAILURE)
        self.assertEqual(monitor.poll(), "failure")

    def test_rotation_reports_recovery_from_a_fresh_file(self):
        self.path.write_text(line(CONNECTED), encoding="utf-8")
        monitor = self.monitor()
        monitor.poll()
        self.append(FAILURE)
        self.assertEqual(monitor.poll(), "failure")

        replacement = self.path.with_suffix(".new")
        replacement.write_text(line(CONNECTED), encoding="utf-8")
        replacement.replace(self.path)

        self.assertEqual(monitor.poll(), "recovered")
        self.assertFalse(monitor.unhealthy)

    def test_missing_file_is_not_an_error(self):
        monitor = self.monitor()
        self.path.unlink(missing_ok=True)
        self.assertIsNone(monitor.poll())
        self.assertFalse(monitor.unhealthy)


class ReconnectWatchdogTests(unittest.TestCase):
    def watch(self, **kwargs) -> watchdog.ReconnectWatchdog:
        return watchdog.ReconnectWatchdog(**kwargs)

    def test_disarmed_watchdog_never_fires(self):
        policy = self.watch()
        policy.note_health_failure(0)
        policy.disconnected(0)
        self.assertFalse(policy.should_attempt(1_000, False))

    def test_health_failure_waits_for_the_grace_period(self):
        policy = self.watch(grace_seconds=15)
        policy.connected()
        policy.note_health_failure(100)

        self.assertFalse(policy.should_attempt(114, False))
        self.assertTrue(policy.should_attempt(115, False))

    def test_busy_blocks_the_attempt(self):
        policy = self.watch(grace_seconds=15)
        policy.connected()
        policy.note_health_failure(0)

        self.assertFalse(policy.should_attempt(15, True))
        self.assertTrue(policy.should_attempt(15, False))

    def test_recovery_cancels_the_attempt(self):
        policy = self.watch(grace_seconds=15)
        policy.connected()
        policy.note_health_failure(0)
        policy.note_health_recovered(1)

        self.assertFalse(policy.should_attempt(1_000, False))

    def test_disconnected_status_uses_its_own_grace(self):
        policy = self.watch(grace_seconds=15)
        policy.connected()
        policy.disconnected(10)

        self.assertFalse(policy.should_attempt(24, False))
        self.assertTrue(policy.should_attempt(25, False))
        policy.other()
        self.assertFalse(policy.should_attempt(100, False))

    def test_manual_disconnect_disarms_until_reconnect(self):
        policy = self.watch(grace_seconds=15)
        policy.connected()
        policy.note_health_failure(0)
        policy.disarm()

        self.assertFalse(policy.should_attempt(1_000, False))

        policy.connected()
        policy.note_health_failure(2_000)
        self.assertTrue(policy.should_attempt(2_015, False))

    def test_retry_backoff_grows_through_failures(self):
        policy = self.watch(grace_seconds=15)
        policy.connected()
        policy.note_health_failure(0)
        self.assertTrue(policy.should_attempt(15, False))

        policy.attempt_started(15)
        self.assertEqual(policy.attempts, 1)
        policy.attempt_failed(20)
        self.assertFalse(policy.should_attempt(49, False))
        self.assertTrue(policy.should_attempt(50, False))

        policy.attempt_started(50)
        self.assertEqual(policy.attempts, 2)
        policy.attempt_failed(60)
        self.assertFalse(policy.should_attempt(119, False))
        self.assertTrue(policy.should_attempt(120, False))

    def test_status_connected_between_attempt_and_success_keeps_backoff(self):
        policy = self.watch(grace_seconds=15, stable_seconds=300)
        policy.connected()
        policy.note_health_failure(0)
        self.assertTrue(policy.should_attempt(15, False))
        policy.attempt_started(15)

        # _connect_done applies the final status before recording success.
        policy.connected()
        self.assertEqual(policy.attempts, 1)

        policy.attempt_succeeded(27)
        policy.note_health_recovered(30)
        policy.note_health_failure(40)
        self.assertFalse(policy.should_attempt(55, False))
        self.assertTrue(policy.should_attempt(57, False))

    def test_quick_success_keeps_spacing_retries(self):
        policy = self.watch(grace_seconds=15, stable_seconds=300)
        policy.connected()
        policy.note_health_failure(0)
        self.assertTrue(policy.should_attempt(15, False))
        policy.attempt_started(15)
        policy.attempt_succeeded(27)
        self.assertEqual(policy.attempts, 1)

        # The tunnel dies again at once: the retry waits the same backoff
        # instead of reconnecting every grace period.
        policy.note_health_failure(37)
        self.assertFalse(policy.should_attempt(52, False))
        self.assertTrue(policy.should_attempt(57, False))
        policy.attempt_started(57)
        self.assertEqual(policy.attempts, 2)
        policy.attempt_succeeded(69)
        policy.note_health_failure(80)
        self.assertFalse(policy.should_attempt(95, False))
        self.assertFalse(policy.should_attempt(128, False))
        self.assertTrue(policy.should_attempt(129, False))

    def test_a_stable_tunnel_resets_the_backoff(self):
        policy = self.watch(grace_seconds=15, stable_seconds=300)
        policy.connected()
        policy.note_health_failure(0)
        self.assertTrue(policy.should_attempt(15, False))
        policy.attempt_started(15)
        policy.attempt_succeeded(27)
        policy.note_health_failure(40)
        self.assertFalse(policy.should_attempt(55, False))
        self.assertTrue(policy.should_attempt(57, False))
        policy.attempt_started(57)
        policy.attempt_succeeded(69)

        # Five minutes without a new failure: the next incident starts over.
        self.assertFalse(policy.should_attempt(368, False))
        self.assertEqual(policy.attempts, 2)
        self.assertFalse(policy.should_attempt(369, False))
        self.assertEqual(policy.attempts, 0)
        policy.note_health_failure(400)
        self.assertTrue(policy.should_attempt(415, False))
        policy.attempt_started(415)
        self.assertEqual(policy.attempts, 1)

    def test_manual_connection_resets_the_backoff(self):
        policy = self.watch(grace_seconds=15)
        policy.connected()
        policy.note_health_failure(0)
        policy.attempt_started(15)
        policy.attempt_succeeded(27)
        self.assertEqual(policy.attempts, 1)

        policy.reset()
        self.assertEqual(policy.attempts, 0)
        self.assertTrue(policy.armed)
        policy.note_health_failure(100)
        self.assertTrue(policy.should_attempt(115, False))
        policy.attempt_started(115)
        self.assertEqual(policy.attempts, 1)

    def test_recovery_cancels_a_pending_retry(self):
        policy = self.watch(grace_seconds=15)
        policy.connected()
        policy.note_health_failure(0)
        policy.attempt_started(15)
        policy.attempt_failed(20)

        policy.note_health_recovered(21)
        self.assertFalse(policy.should_attempt(49, False))
        self.assertFalse(policy.should_attempt(1_000, False))

    def test_recovery_log_after_our_own_reconnect_keeps_the_backoff(self):
        policy = self.watch(grace_seconds=15, stable_seconds=300)
        policy.connected()
        policy.note_health_failure(0)
        policy.attempt_started(15)
        policy.attempt_succeeded(27)
        policy.note_health_recovered(30)

        self.assertEqual(policy.attempts, 1)
        policy.note_health_failure(40)
        self.assertFalse(policy.should_attempt(55, False))
        self.assertTrue(policy.should_attempt(57, False))

    def test_attempt_without_attempt_started_still_backs_off(self):
        policy = self.watch(grace_seconds=15)
        policy.connected()
        policy.attempt_failed(0)
        self.assertFalse(policy.should_attempt(29, False))
        self.assertTrue(policy.should_attempt(30, False))


if __name__ == "__main__":
    unittest.main()
