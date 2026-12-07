#!/usr/bin/python3
"""Unexpected worker errors must keep their traceback in the details dialog."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agvpn.app import MainWindow  # noqa: E402
from agvpn.cli import CliError, CliResult  # noqa: E402


class ErrorDetailsTests(unittest.TestCase):
    def test_non_cli_exception_keeps_its_traceback(self):
        try:
            raise ValueError("boom")
        except ValueError as exc:
            details = MainWindow._error_details(exc)

        self.assertIn("ValueError: boom", details)
        self.assertIn("Traceback", details)
        self.assertNotIn("NoneType: None", details)

    def test_cli_error_uses_the_cli_output(self):
        result = CliResult(
            argv=["adguardvpn-cli"], code=1, stdout="", stderr="service failed")
        err = CliError("failed", result=result)
        self.assertEqual(MainWindow._error_details(err), "service failed")


if __name__ == "__main__":
    unittest.main()
