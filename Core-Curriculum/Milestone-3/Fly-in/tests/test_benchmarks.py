"""Independent validation and benchmark checks on the official maps."""

import subprocess
import sys
import unittest
from typing import List, Tuple

from tests.validator import read_map, validate

# These maxima are locally derived from the supplied maps, not verified
# official 42 evaluation limits.
# map, subject drone count, subject optimum, local maximum turns
BENCHMARKS: List[Tuple[str, int, int, int]] = [
    ("easy/01_linear_path", 2, 4, 5),
    ("easy/02_simple_fork", 4, 4, 6),
    ("easy/03_basic_capacity", 4, 4, 6),
    ("medium/01_dead_end_trap", 5, 8, 10),
    ("medium/02_circular_loop", 6, 10, 12),
    ("medium/03_priority_puzzle", 5, 6, 8),
    ("hard/01_maze_nightmare", 8, 13, 16),
    ("hard/02_capacity_hell", 12, 16, 20),
    ("hard/03_ultimate_challenge", 15, 26, 32),
]


def run_cli(path: str) -> List[str]:
    """Run the CLI with a timeout and return its output lines."""
    result = subprocess.run(
        [sys.executable, "-m", "src.main", path],
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()


class ValidatorSelfTests(unittest.TestCase):
    """The validator must catch deliberately broken output."""

    MAP = "maps/easy/01_linear_path.txt"

    def errors(self, lines: List[str]) -> List[str]:
        """Return the violations found in a hand-written output."""
        return validate(self.MAP, lines)[1]

    def test_good_output(self) -> None:
        """The real CLI output is accepted."""
        self.assertEqual(self.errors(run_cli(self.MAP)), [])

    def test_catches_violations(self) -> None:
        """Teleporting, overfull zones and missing drones are caught."""
        self.assertTrue(self.errors(["D1-goal"]))
        self.assertTrue(any(
            "over capacity" in e for e in self.errors(
                ["D1-waypoint1 D2-waypoint1"]
            )
        ))
        self.assertTrue(self.errors(["D1-waypoint1"]))


class BenchmarkTests(unittest.TestCase):
    """Validate drone counts, replay rules and subject turn limits."""

    def test_mandatory_maps_valid(self) -> None:
        """Check each mandatory map against all benchmark requirements."""
        for name, drones, optimum, maximum in BENCHMARKS:
            path = f"maps/{name}.txt"
            with self.subTest(map=name):
                actual_drones = read_map(path)["nb"]
                turns, errors = validate(path, run_cli(path))
                with self.subTest(check="drone_count"):
                    self.assertEqual(
                        actual_drones, drones,
                        f"{name}: drones expected {drones}, "
                        f"actual {actual_drones}",
                    )
                with self.subTest(check="replay"):
                    self.assertEqual(
                        errors, [],
                        f"{name}: expected no replay violations, "
                        f"actual {errors}",
                    )
                with self.subTest(check="turn_limit"):
                    self.assertLessEqual(
                        turns, maximum,
                        f"{name}: turns expected at most {maximum}, "
                        f"actual {turns}",
                    )
                print(
                    f"{name}: {actual_drones}/{drones} drones, "
                    f"{turns} turns (optimum {optimum}, max {maximum})"
                )

    def test_challenger(self) -> None:
        """The optional Challenger map is valid."""
        path = "maps/challenger/01_the_impossible_dream.txt"
        turns, errors = validate(path, run_cli(path))
        self.assertEqual(errors, [])
        self.assertLessEqual(turns, 43)


if __name__ == "__main__":
    unittest.main()
