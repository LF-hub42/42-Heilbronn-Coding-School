"""Independent replay validator for Fly-in simulation output.

It re-reads the map with its own minimal reader and never imports the
simulation, parser or scheduler, so it cannot share their bugs.
"""

import re
from typing import Dict, List, Set, Tuple, cast

TOKEN = re.compile(r"D(\d+)-(.+)")


def read_map(path: str) -> Dict[str, object]:
    """Read the facts the validator needs from a map file."""
    zones: Dict[str, Tuple[str, int]] = {}
    links: Dict[frozenset[str], int] = {}
    info: Dict[str, object] = {"nb": 0, "start": "", "end": ""}

    with open(path, encoding="utf-8") as file:
        for raw in file:
            line = re.sub(r"\s#.*$", "", raw).strip()
            if not line or line.startswith("#"):
                continue
            key, _, rest = line.partition(":")
            meta = dict(re.findall(r"(\w+)=(\S+?)[\s\]]", rest + " "))
            body = rest.split("[")[0].split()
            if key == "nb_drones":
                info["nb"] = int(rest)
            elif key in ("start_hub", "end_hub", "hub"):
                zones[body[0]] = (
                    meta.get("zone", "normal"),
                    int(meta.get("max_drones", "1")),
                )
                if key != "hub":
                    info["start" if key == "start_hub" else "end"] = body[0]
            elif key == "connection":
                a, b = body[0].split("-")
                links[frozenset((a, b))] = int(
                    meta.get("max_link_capacity", "1")
                )

    info["zones"] = zones
    info["links"] = links
    return info


def validate(path: str, output: List[str]) -> Tuple[int, List[str]]:
    """Replay the output; return the number of turns and violations."""
    info = read_map(path)
    zones = cast(Dict[str, Tuple[str, int]], info["zones"])
    links = cast(Dict[frozenset[str], int], info["links"])
    start, end, nb = str(info["start"]), str(info["end"]), int(
        str(info["nb"])
    )
    errors: List[str] = []

    where: Dict[int, str] = {i: start for i in range(1, nb + 1)}
    flight: Dict[int, Tuple[str, int]] = {}
    delivered: Set[int] = set()

    for turn, line in enumerate(output, start=1):
        tokens = line.split()
        if not tokens:
            errors.append(f"turn {turn}: empty turn")
        seen: Set[int] = set()
        usage: Dict[frozenset[str], int] = {}
        moved_to: Dict[int, str] = {}
        departing: Dict[int, Tuple[str, int]] = {}
        arriving: Set[int] = set()
        pre_flight = dict(flight)

        for token in tokens:
            found = TOKEN.fullmatch(token)
            if not found:
                errors.append(f"turn {turn}: bad token {token}")
                continue
            drone, rest = int(found.group(1)), found.group(2)
            if drone in seen:
                errors.append(f"turn {turn}: D{drone} moves twice")
                continue
            seen.add(drone)
            if drone not in where or drone in delivered:
                errors.append(f"turn {turn}: D{drone} unknown/delivered")
                continue

            if drone in pre_flight:
                if rest != pre_flight[drone][0]:
                    errors.append(f"turn {turn}: D{drone} must arrive")
                    continue
                arriving.add(drone)
                moved_to[drone] = rest
                continue

            here = where[drone]
            if "-" in rest:
                origin, _, dest = rest.partition("-")
                if origin != here or dest not in zones:
                    errors.append(f"turn {turn}: bad departure {token}")
                    continue
                if zones[dest][0] != "restricted":
                    errors.append(f"turn {turn}: {token} not restricted")
                    continue
                departing[drone] = (dest, turn)
                link = frozenset((here, dest))
            else:
                dest = rest
                if dest not in zones:
                    errors.append(f"turn {turn}: unknown zone {dest}")
                    continue
                if zones[dest][0] == "restricted":
                    errors.append(f"turn {turn}: {token} skips transit")
                    continue
                moved_to[drone] = dest
                link = frozenset((here, dest))

            if zones[dest][0] == "blocked":
                errors.append(f"turn {turn}: {token} enters blocked zone")
            if link not in links:
                errors.append(f"turn {turn}: {token} no such connection")
                continue
            usage[link] = usage.get(link, 0) + 1
            if usage[link] > links[link]:
                errors.append(f"turn {turn}: link {sorted(link)} over cap")

        for drone in pre_flight:
            if drone not in arriving:
                errors.append(f"turn {turn}: D{drone} stuck in flight")

        for drone in arriving:
            del flight[drone]
        for drone, dest in moved_to.items():
            where[drone] = dest
        for drone, (dest, _) in departing.items():
            flight[drone] = (dest, turn)
            where[drone] = dest
        for drone in list(where):
            if where[drone] == end and drone not in flight:
                delivered.add(drone)

        count: Dict[str, int] = {}
        for drone, zone in where.items():
            if drone in delivered or drone in flight:
                continue
            count[zone] = count.get(zone, 0) + 1
        for zone, number in count.items():
            if zone not in (start, end) and number > zones[zone][1]:
                errors.append(f"turn {turn}: zone {zone} over capacity")

    if flight:
        errors.append("drones still in flight at the end")
    if len(delivered) != nb:
        errors.append(f"{len(delivered)}/{nb} drones delivered")

    return len(output), errors
