from __future__ import annotations

import unittest

from asusbatt.cli import build_parser


class CliTests(unittest.TestCase):
    def test_help_renders_without_argparse_format_errors(self) -> None:
        help_text = build_parser().format_help()
        self.assertIn("limit", help_text)
        self.assertIn("percent", help_text)
        self.assertIn("enable-boot", help_text)


if __name__ == "__main__":
    unittest.main()
