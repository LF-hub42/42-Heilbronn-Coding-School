*This project has been created as part of the 42 curriculum by ekypraio.*

# Fly-in

## Description

Fly-in routes a fleet of drones from a start hub to an end hub through a
network of zones and connections, in as few simulation turns as possible.
The program reads a map file, validates it, schedules every drone and prints
one line per turn listing the drone movements of that turn.

Rules implemented (from the Fly-in v3.0 subject):

- Zones have a type (`normal`, `priority`, `restricted`, `blocked`) and a
  capacity (`max_drones`, default 1). The start and end hubs have unlimited
  capacity.
- Connections are bidirectional and have a capacity (`max_link_capacity`,
  default 1).
- All drones move simultaneously. A space vacated in a turn can be used by
  another drone in that same turn.
- Entering a `restricted` zone takes exactly two turns. The drone is on the
  connection for one turn and must arrive on the next one.
- `blocked` zones can never be entered.

Python 3.10+ is required. No graph library is used. All algorithms are
written in the project (`heapq`, `re`, `os`, `sys` and `typing` only).

## Instructions

### Installation

```
make install     # installs flake8 and mypy (requirements.txt)
```

### Usage

```
python3 -m src.main <map_file>
python3 -m src.main --visual <map_file>
```

Or through the Makefile:

```
make run MAP=maps/easy/01_linear_path.txt
make run ARGS=--visual MAP=maps/medium/03_priority_puzzle.txt
```

Exit status: `0` on success, `1` on a missing/unreadable file, an invalid map
or an unreachable end hub, `2` on wrong command-line usage. Errors are printed
to stderr, never as a traceback.

### Makefile targets

| Target        | Action                                                       |
|---------------|--------------------------------------------------------------|
| `install`     | Install the dependencies with pip                            |
| `run`         | Run the program (`MAP=` map file, `ARGS=` extra options)     |
| `debug`       | Run the program under `pdb`                                  |
| `clean`       | Remove `__pycache__`, `.mypy_cache`, `.pytest_cache`         |
| `lint`        | `flake8 .` and `mypy .` with the flags required by the subject |
| `lint-strict` | `flake8 .` and `mypy . --strict` (optional)                  |
| `test`        | Run all automated tests                                      |

## Input format

```
nb_drones: 2
start_hub: start 0 0 [color=green]
hub: corridor 1 0 [zone=priority color=blue max_drones=2]
hub: roof 2 1 [zone=restricted color=red]
end_hub: goal 3 0 [color=green]
connection: start-corridor
connection: corridor-goal [max_link_capacity=2]
connection: corridor-roof
connection: roof-goal
```

The parser (`src/parser.py`) enforces: `nb_drones` first and positive, exactly
one `start_hub` and one `end_hub`, unique zone names without dashes or
spaces, integer coordinates, connections only between previously defined
zones, no duplicate connections (including reversed ones), only the known
metadata keys (`zone`, `color`, `max_drones` for zones, `max_link_capacity`
for connections) in any order, valid zone types and positive capacities.
`max_drones` on the start and end hubs is ignored. Blank lines and `#`
comments (full-line, or inline after whitespace) are ignored. Line-specific
parser errors report the line number and cause, for example
`Error in 'map.txt': line 7: duplicate connection 'a-s'`.
An empty input is reported at line 1. Missing `start_hub` or `end_hub`
definitions are whole-file errors and are reported at end of file without a
line number.

A map whose end hub cannot be reached from the start hub is not a parsing
error. It is reported as `Error: No path from start to end`.

## Output format

One line per turn, space-separated movements:

- `D<ID>-<zone>`: the drone moves to (or arrives in) that zone.
- `D<ID>-<origin>-<destination>`: the drone starts crossing the connection
  towards a restricted zone and is in flight during that turn. On the next
  turn it appears as `D<ID>-<destination>`.

Drones that do not move are omitted. Example (`maps/easy/01_linear_path.txt`):

```
D1-waypoint1
D1-waypoint2 D2-waypoint1
D1-goal D2-waypoint2
D2-goal
```

## Algorithms

- **Reachability** (`Graph.find_path`): Dijkstra with `heapq` over the zones
  (restricted cost 2, others 1, blocked excluded, with priority zones preferred on
  ties). It is used to detect an unreachable end hub before scheduling.
- **Scheduling** (`src/scheduler.py`): a time-expanded reservation scheduler.
  Drones are planned one after another. For each drone, a search over
  (zone, turn) states finds the route that arrives earliest without
  conflicting with the zone occupancy and connection usage already reserved
  by previous drones. Ties are broken in favor of more priority zones, then
  fewer waits in non-hub zones. Waiting is always allowed. Because every plan
  is conflict-free by construction, capacities are respected at every turn
  and the schedule cannot deadlock. The search horizon is bounded, so an
  impossible schedule raises an error instead of looping.
- **Restricted zones**: the connection is reserved for the departure turn and
  the destination zone for the arrival turn. The connection is free again on
  the arrival turn (as in the subject's example), so another drone may start
  crossing it in that turn.
- **Execution** (`Simulation.step`): replays each drone's precomputed action
  turns and produces the output lines.
- The planner is greedy: it does not guarantee the optimal number of turns.
  A planned move can occasionally look odd, for instance on
  `medium/03_priority_puzzle` drone 4 enters a restricted zone and then
  returns to the start hub. It is legal (the start hub is unlimited) and does
  not add turns there: the priority route is limited to one drone per turn,
  and the slow route would need 8 turns.

Structure: `Zone`, `Connection`, `Graph`, `Parser` (+ `ParseError`), `Drone`,
`Scheduler` (+ `DronePlan`), `Simulation`, `Visualizer`, and `main`.

## Terminal visualization

`--visual` replaces the plain output with a readable colored view (the plain
mode is unchanged and has no escape codes, so it stays machine-readable):

- a legend of all zones (color, type, capacity, start/end)
- for each turn, the movement tokens colored with the color of their
  destination zone, the occupied zones with `[count/capacity]` and drone IDs,
  restricted and priority zones tagged, the drones still at the start, and the
  drones in flight on a restricted connection
- a final line with the number of drones and turns.

Known color names (red, green, yellow, blue, magenta, purple, cyan, white,
gray/grey, orange, brown, pink, gold, ...) are mapped to ANSI colors. Unknown
names and `none` are shown uncolored. Setting `NO_COLOR` disables colors.

## Testing

```
make test        # python3 -m unittest discover -s tests -t .
make lint
```

- `tests/test_parser.py`: valid and invalid maps (temporary files), line
  numbers, missing/unreadable files, disconnected graph, CLI errors.
- `tests/test_simulation.py`: restricted two-turn timing, link release,
  same-turn vacate/enter, unlimited hubs, capacities, blocked zones, deadlock
  guard.
- `tests/validator.py`: an independent replay validator that reads the map
  itself and checks the printed output against the movement and capacity
  rules. `tests/test_benchmarks.py` runs it on all maps and checks that it
  rejects broken output.
- `tests/test_visual.py`: ANSI colors never alter the movement tokens.
- `tests/test_basic.py` and `tests/test_capacity.py` are small scripts
  (`python3 -m tests.test_basic`).

## Results and benchmarks

Turns obtained from the local benchmark map files and validated by the
independent validator (no violations on any map), compared with the optimum
stated in the subject:

The local files have not been verified against official subject fixtures.
The repository contains no official archive provenance or checksums. These
results describe only the files currently present under `maps/easy`,
`maps/medium`, and `maps/hard`.

| Map                        | Drones (map / subject) | Turns | Subject optimum | Max (1.25x) |
|----------------------------|------------------------|-------|-----------------|-------------|
| easy/01_linear_path        | 2 / 2                  | 4     | 4               | 5           |
| easy/02_simple_fork        | 4 / 4                  | 5     | 4               | 5           |
| easy/03_basic_capacity     | 4 / 4                  | 6     | 4               | 5           |
| medium/01_dead_end_trap    | 5 / 5                  | 8     | 8               | 10          |
| medium/02_circular_loop    | 6 / 6                  | 11    | 10              | 12          |
| medium/03_priority_puzzle  | 5 / 5                  | 7     | 6               | 7           |
| hard/01_maze_nightmare     | 8 / 8                  | 14    | 13              | 16          |
| hard/02_capacity_hell      | 12 / 12                | 18    | 16              | 20          |
| hard/03_ultimate_challenge | 15 / 15                | 26    | 26              | 32          |

## Known limitations and discrepancies

- The local `03_basic_capacity` map has all links at the default capacity of
  1, so one drone leaves the start per turn and 4 drones need at least 6
  turns, not the stated optimum of 4. With this local map, 6 turns exceeds
  the 1.25x limit (5) derived from that optimum. This appears to be a
  discrepancy in the map data, not the algorithm, and should be confirmed
  against the original intranet archive.
- The planner is greedy and its optimality is not proven. Results on other
  maps are validated for correctness but not for minimality.
- Performance was checked only informally (a 300-drone variant of
  `hard/03_ultimate_challenge` completed in under a second).

## Resources

- Fly-in v3.0 subject (42 curriculum).
- Python documentation: `heapq`, `typing`, `unittest`, `re`.
- PEP 8, PEP 257, PEP 484, flake8 and mypy documentation.
- Dijkstra's algorithm, time-expanded graphs and reservation tables
  (prioritized planning) in multi-agent path finding.
- ANSI escape codes (SGR) and the `NO_COLOR` convention (no-color.org).

### Use of AI

The project was developed through independent work, research and peer learning.
AI was used afterwards as a supporting tool for final review and README preparation. The implementation and project logic were written and understood by me.
