from __future__ import annotations

import unittest
import contextlib
import io
from pathlib import Path
from unittest.mock import patch

from asusbatt.cli import build_parser, main


class CliTests(unittest.TestCase):
    def test_help_renders_without_argparse_format_errors(self) -> None:
        help_text = build_parser().format_help()
        self.assertIn("limit", help_text)
        self.assertIn("percent", help_text)
        self.assertIn("enable-boot", help_text)

    @patch("asusbatt.cli.subprocess.run")
    @patch("asusbatt.cli.system_backend", return_value=Path("/usr/local/bin/asusbatt"))
    def test_limit_delegates_to_shared_root_state(self, _backend, run_mock) -> None:
        run_mock.return_value.returncode = 0
        self.assertEqual(0, main(["limit", "75"]))
        run_mock.assert_called_once_with(["/usr/local/bin/asusbatt", "default", "75"], check=False)

    @patch("asusbatt.cli.subprocess.run")
    @patch("asusbatt.cli.system_backend", return_value=Path("/usr/local/bin/asusbatt"))
    def test_cancel_temp_uses_backend_restore(self, _backend, run_mock) -> None:
        run_mock.return_value.returncode = 0
        self.assertEqual(0, main(["cancel-temp"]))
        run_mock.assert_called_once_with(["/usr/local/bin/asusbatt", "restore"], check=False)

    @patch("asusbatt.cli.subprocess.run")
    @patch("asusbatt.cli.system_backend", side_effect=FileNotFoundError("missing"))
    def test_missing_backend_does_not_start_legacy_scheduler(self, _backend, run_mock) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as exc:
            main(["temp"])
        self.assertEqual(1, exc.exception.code)
        self.assertIn("Install it with", stderr.getvalue())
        run_mock.assert_not_called()

    @patch("asusbatt.cli.system_backend")
    def test_nonpositive_temp_duration_is_rejected(self, backend) -> None:
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
            main(["temp", "--hours", "0"])
        self.assertEqual(2, exc.exception.code)
        backend.assert_not_called()


if __name__ == "__main__":
    unittest.main()
