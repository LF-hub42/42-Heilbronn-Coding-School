"""Fly-in entry point."""

import sys
from typing import List

from src.parser import ParseError
from src.simulation import Simulation
from src.visual import Visualizer


def main(argv: List[str] | None = None) -> int:
    """Run the Fly-in program.

    Args:
        argv: Command-line arguments without the program name.

    Returns:
        The process exit status (0 on success).
    """
    args = sys.argv[1:] if argv is None else argv

    visual = "--visual" in args
    args = [arg for arg in args if arg != "--visual"]

    if len(args) != 1:
        print(
            "Usage: python3 -m src.main [--visual] <map_file>",
            file=sys.stderr,
        )
        return 2

    try:
        simulation = Simulation.load_simulation(args[0])
        viewer = Visualizer(simulation) if visual else None
        observer = None
        if viewer is not None:
            print(viewer.header())
            observer = viewer.observe

        turns = simulation.run_simulation(observer)
    except OSError as error:
        print(f"Error: cannot read '{args[0]}': {error}", file=sys.stderr)
        return 1
    except ParseError as error:
        print(f"Error in '{args[0]}': {error}", file=sys.stderr)
        return 1
    except (ValueError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    if viewer is not None:
        print(viewer.summary(len(turns)))
        return 0

    for line in turns:
        print(line)

    return 0


if __name__ == "__main__":
    sys.exit(main())
