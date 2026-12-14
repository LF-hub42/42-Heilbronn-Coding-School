"""File and CLI tests."""

import os
import re
import subprocess
import sys
import tempfile
import unittest

from src.main import main
from src.parser import Parser
from src.simulation import Simulation


class FileAndCliTests(unittest.TestCase):
    """File errors, disconnected graphs and the CLI."""

    def test_restricted_plain_output_and_visual_tokens(self) -> None:
        """Three exact turn lines survive reversed links and ANSI rendering."""
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "restricted.txt")
            with open(path, "w", encoding="utf-8") as file:
                file.write(
                    "nb_drones: 1\n"
                    "start_hub: s 0 0 [color=green]\n"
                    "hub: r 1 0 [zone=restricted color=red]\n"
                    "end_hub: e 2 0 [color=blue]\n"
                    "connection: r-s\n"
                    "connection: r-e\n"
                )
            plain = subprocess.run(
                [sys.executable, "-m", "src.main", path],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(plain.returncode, 0, plain.stderr)
            self.assertEqual(plain.stderr, "")
            self.assertIn(
                plain.stdout,
                ("D1-r-s\nD1-r\nD1-e\n", "D1-s-r\nD1-r\nD1-e\n"),
            )
            self.assertEqual(len(plain.stdout.splitlines()), 3)

            env = os.environ.copy()
            env.pop("NO_COLOR", None)
            visual = subprocess.run(
                [sys.executable, "-m", "src.main", "--visual", path],
                capture_output=True, text=True, timeout=60, env=env,
            )
            self.assertEqual(visual.returncode, 0, visual.stderr)
            self.assertEqual(visual.stderr, "")
            self.assertIn("\x1b[", visual.stdout)
            stripped = re.sub(r"\x1b\[[0-9;]*m", "", visual.stdout)
            moves = [
                line.removeprefix("  moves: ")
                for line in stripped.splitlines()
                if line.startswith("  moves: ")
            ]
            self.assertEqual(moves, plain.stdout.splitlines())

    def test_missing_file(self) -> None:
        """A missing file raises OSError and the CLI exits with 1."""
        with self.assertRaises(OSError):
            Parser("/nonexistent/map.txt").read_lines()
        self.assertEqual(main(["/nonexistent/map.txt"]), 1)

    def test_directory_and_binary_file(self) -> None:
        """Unreadable files never leak exceptions out of the CLI."""
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(main([folder]), 1)
            path = os.path.join(folder, "bin.txt")
            with open(path, "wb") as file:
                file.write(b"\xff\xfe\x00\x80")
            self.assertEqual(main([path]), 1)

    def test_disconnected_graph(self) -> None:
        """No start-to-end path is reported clearly, without hanging."""
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "m.txt")
            with open(path, "w", encoding="utf-8") as file:
                file.write("nb_drones: 1\nstart_hub: s 0 0\n"
                           "end_hub: e 1 0\nhub: a 2 0\nconnection: s-a\n")
            with self.assertRaises(ValueError) as context:
                Simulation.load_simulation(path)
            self.assertIn("No path", str(context.exception))
            self.assertEqual(main([path]), 1)

    def test_cli_subprocess(self) -> None:
        """The CLI prints movements for a valid map and fails otherwise."""
        run = subprocess.run(
            [sys.executable, "-m", "src.main",
             "maps/easy/01_linear_path.txt"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(run.returncode, 0)
        self.assertTrue(run.stdout.startswith("D1-"))
        bad = subprocess.run(
            [sys.executable, "-m", "src.main", "missing.txt"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(bad.returncode, 1)
        self.assertNotIn("Traceback", bad.stderr)


if __name__ == "__main__":
    unittest.main()
