#!/usr/bin/python3
"""Restoring vpn.pid after an NTP clock step made it look pre-boot stale.

No display, no real CLI and no real /proc paths are needed.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agvpn import cli as cli_mod  # noqa: E402
from agvpn.cli import (  # noqa: E402
    AdGuardCLI, CliResult, ensure_systemd_pidfile,
)


class PidfileRepairTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.proc = self.root / "proc"
        self.proc.mkdir()
        self.stat = self.root / "stat"
        self.pidfile = self.root / "data" / "vpn.pid"
        self.pidfile.parent.mkdir()

    def set_boot_time(self, value: int) -> None:
        self.stat.write_text(f"cpu 0 0 0 0\nbtime {value}\n", encoding="ascii")

    def add_process(self, pid: int, argv: list[str]) -> None:
        directory = self.proc / str(pid)
        directory.mkdir()
        raw = b"\0".join(os.fsencode(arg) for arg in argv) + b"\0"
        (directory / "cmdline").write_bytes(raw)

    def add_service(self, pid: int = 2123) -> None:
        self.add_process(pid, [
            "/opt/adguardvpn_cli/adguardvpn-cli", "connect", "--boot",
            "--no-fork", "--pid-file", str(self.pidfile),
        ])

    def repair(self) -> bool:
        return ensure_systemd_pidfile(
            self.pidfile, proc_dir=self.proc, stat_path=self.stat,
        )

    def test_missing_pidfile_is_restored_for_matching_service(self):
        self.set_boot_time(1000)
        self.add_service()
        self.assertTrue(self.repair())
        self.assertEqual(self.pidfile.read_text(encoding="ascii"), "2123\n")
        self.assertEqual(list(self.pidfile.parent.glob("*.tmp")), [])

    def test_pidfile_older_than_boot_time_is_rewritten_after_ntp_step(self):
        self.pidfile.write_text("1\n", encoding="ascii")
        os.utime(self.pidfile, (1100, 1100))
        self.set_boot_time(1200)
        self.add_service()
        self.assertTrue(self.repair())
        self.assertEqual(self.pidfile.read_text(encoding="ascii"), "2123\n")
        self.assertGreater(self.pidfile.stat().st_mtime, 1200)

    def test_fresh_pidfile_is_left_untouched(self):
        self.pidfile.write_text("777\n", encoding="ascii")
        os.utime(self.pidfile, (1300, 1300))
        self.set_boot_time(1200)
        self.add_service()
        self.assertFalse(self.repair())
        self.assertEqual(self.pidfile.read_text(encoding="ascii"), "777\n")
        self.assertEqual(int(self.pidfile.stat().st_mtime), 1300)

    def test_equals_form_of_pid_file_argument_is_accepted(self):
        self.set_boot_time(1000)
        self.add_process(2222, [
            "/usr/local/bin/adguardvpn-cli", "connect", "--no-fork",
            f"--pid-file={self.pidfile}",
        ])
        self.assertTrue(self.repair())
        self.assertEqual(self.pidfile.read_text(encoding="ascii"), "2222\n")

    def test_unrelated_processes_are_ignored(self):
        self.set_boot_time(1000)
        self.add_process(101, ["/usr/bin/other", "connect", "--pid-file",
                               str(self.pidfile)])
        self.add_process(102, ["/opt/adguardvpn_cli/adguardvpn-cli",
                               "disconnect", "--pid-file", str(self.pidfile)])
        self.add_process(103, [
            "/opt/adguardvpn_cli/adguardvpn-cli", "connect", "--no-fork",
            "--ppid-file", str(self.pidfile),
        ])
        self.add_process(104, [
            "/opt/adguardvpn_cli/adguardvpn-cli", "connect", "--pid-file",
            str(self.pidfile.parent / "other.pid"),
        ])
        self.assertFalse(self.repair())
        self.assertFalse(self.pidfile.exists())

    def test_missing_proc_or_btime_is_tolerated(self):
        missing_proc = self.root / "missing-proc"
        self.assertFalse(ensure_systemd_pidfile(
            self.pidfile, proc_dir=missing_proc, stat_path=self.stat,
        ))
        self.set_boot_time(1000)
        self.add_service()
        self.stat.write_text("cpu 0 0 0 0\n", encoding="ascii")
        self.assertTrue(self.repair())
        self.assertTrue(self.pidfile.exists())
        self.assertFalse(self.repair())


class StatusPidfileHookTests(unittest.TestCase):
    @staticmethod
    def _cli() -> AdGuardCLI:
        cli = AdGuardCLI.__new__(AdGuardCLI)
        cli.binary = sys.executable
        cli._version = None
        cli._heal_systemd_pidfile = True
        cli._run = mock.Mock(return_value=CliResult(
            argv=[], code=0, stdout="VPN is disconnected\n", stderr=""))
        return cli

    def test_status_repairs_pidfile_before_running_cli(self):
        cli = self._cli()
        calls = []
        with mock.patch.object(cli_mod, "ensure_systemd_pidfile",
                               side_effect=lambda: calls.append("repair")):
            original = cli._run
            cli._run = mock.Mock(side_effect=lambda *a, **kw: (
                calls.append("status"),
                original(*a, **kw))[1])
            status = cli.status()
        self.assertEqual(calls, ["repair", "status"])
        self.assertEqual(status.state, "disconnected")

    def test_status_still_runs_when_repair_fails(self):
        cli = self._cli()
        with mock.patch.object(cli_mod, "ensure_systemd_pidfile",
                               side_effect=OSError("permission denied")):
            status = cli.status()
        self.assertEqual(status.state, "disconnected")
        cli._run.assert_called_once()

    def test_status_skips_repair_when_cancelled(self):
        cli = self._cli()
        event = mock.Mock()
        event.is_set.return_value = True
        with mock.patch.object(cli_mod, "ensure_systemd_pidfile") as heal:
            with mock.patch.object(cli_mod, "raise_if_cancelled"):
                status = cli.status(cancel_event=event)
        heal.assert_not_called()
        self.assertEqual(status.state, "disconnected")

    def test_bare_test_cli_without_init_does_not_repair_real_pidfile(self):
        cli = AdGuardCLI.__new__(AdGuardCLI)
        cli.binary = sys.executable
        cli._version = None
        cli._run = mock.Mock(return_value=CliResult(
            argv=[], code=0, stdout="VPN is disconnected\n", stderr=""))
        with mock.patch.object(cli_mod, "ensure_systemd_pidfile") as heal:
            cli.status()
        heal.assert_not_called()

    def test_init_enables_repair(self):
        with mock.patch.object(AdGuardCLI, "_make_env", return_value={}):
            cli = AdGuardCLI(binary="/bin/true")
        self.assertTrue(cli._heal_systemd_pidfile)


if __name__ == "__main__":
    unittest.main()
