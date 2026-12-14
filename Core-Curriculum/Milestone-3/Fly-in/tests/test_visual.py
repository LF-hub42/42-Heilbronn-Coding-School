"""Visualization tests: colors must never corrupt movement tokens."""

import re
import subprocess
import sys
import unittest
from typing import List

from src.visual import COLORS, RESET, Visualizer
from tests.validator import validate

ANSI = re.compile(r"\x1b\[[0-9;]*m")
MAP = "maps/medium/02_circular_loop.txt"


def cli(*args: str) -> subprocess.CompletedProcess[str]:
    """Run the CLI with a timeout."""
    return subprocess.run(
        [sys.executable, "-m", "src.main", *args],
        capture_output=True, text=True, timeout=120,
    )


class ColorTests(unittest.TestCase):
    """Color helper behavior."""

    def test_known_and_unknown_colors(self) -> None:
        """Known colors wrap the text; unknown ones are left plain."""
        self.assertEqual(
            Visualizer.colorize("x", "red"), f"{COLORS['red']}x{RESET}"
        )
        self.assertEqual(Visualizer.colorize("x", "nonexistent"), "x")
        self.assertEqual(Visualizer.colorize("x", "none"), "x")
        self.assertEqual(
            Visualizer.colorize("x", "red", enabled=False), "x"
        )


class CliTests(unittest.TestCase):
    """Plain and visual CLI modes."""

    def test_plain_output_has_no_ansi(self) -> None:
        """Without --visual the output is machine-readable."""
        run = cli(MAP)
        self.assertEqual(run.returncode, 0)
        self.assertIsNone(ANSI.search(run.stdout))
        self.assertNotIn("Turn", run.stdout)

    def test_visual_tokens_match_plain(self) -> None:
        """Stripped visual moves equal the plain output and validate."""
        plain = cli(MAP).stdout.splitlines()
        visual = cli("--visual", MAP)
        self.assertEqual(visual.returncode, 0)
        self.assertIn("\x1b[", visual.stdout)
        moves: List[str] = [
            ANSI.sub("", line).split("moves:", 1)[1].strip()
            for line in visual.stdout.splitlines()
            if "moves:" in line
        ]
        self.assertEqual(moves, plain)
        self.assertEqual(validate(MAP, moves)[1], [])

    def test_no_color_env(self) -> None:
        """NO_COLOR disables escape codes in visual mode."""
        run = subprocess.run(
            [sys.executable, "-m", "src.main", "--visual", MAP],
            capture_output=True, text=True, timeout=120,
            env={"NO_COLOR": "1", "PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(run.returncode, 0)
        self.assertIsNone(ANSI.search(run.stdout))

    def test_visual_errors(self) -> None:
        """Errors still exit nonzero with the flag."""
        self.assertEqual(cli("--visual", "missing.txt").returncode, 1)
        self.assertEqual(cli("--visual").returncode, 2)


if __name__ == "__main__":
    unittest.main()
