"""Colored terminal visualization for the Fly-in simulation."""

import os
from typing import Dict, List

from src.simulation import Simulation
from src.zone import Zone

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"

COLORS: Dict[str, str] = {
    "black": "\033[30m",
    "red": "\033[31m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "blue": "\033[34m",
    "magenta": "\033[35m",
    "purple": "\033[35m",
    "cyan": "\033[36m",
    "white": "\033[37m",
    "gray": "\033[90m",
    "grey": "\033[90m",
    "orange": "\033[38;5;208m",
    "brown": "\033[38;5;94m",
    "pink": "\033[38;5;213m",
    "gold": "\033[38;5;220m",
    "maroon": "\033[38;5;88m",
    "violet": "\033[38;5;135m",
    "crimson": "\033[38;5;161m",
    "lime": "\033[92m",
    "darkred": "\033[38;5;88m",
}

TYPE_MARKS: Dict[str, str] = {
    "restricted": " [restricted, 2 turns]",
    "priority": " [priority]",
    "blocked": " [blocked]",
}


class Visualizer:
    """Render each simulation turn as colored text."""

    @staticmethod
    def colorize(text: str, color: str, enabled: bool = True) -> str:
        """Wrap text in an ANSI color; unknown colors stay uncolored."""
        code = COLORS.get(color.lower())

        if not enabled or code is None:
            return text

        return f"{code}{text}{RESET}"

    def __init__(self, simulation: Simulation, color: bool | None = None):
        """Prepare the renderer; colors follow NO_COLOR by default."""
        self.simulation: Simulation = simulation
        self.color: bool = (
            "NO_COLOR" not in os.environ if color is None else color
        )
        self.zone_colors: Dict[str, str] = {
            zone.name: zone.color
            for zone in simulation.graph.zones.values()
        }

    def _zone(self, zone: Zone) -> str:
        """Return a zone name in its own color."""
        return self.colorize(zone.name, zone.color, self.color)

    def header(self) -> str:
        """Return the legend describing every zone."""
        lines = [f"{BOLD}Zones{RESET}" if self.color else "Zones"]

        for zone in self.simulation.graph.zones.values():
            role = ""
            if zone is self.simulation.start:
                role = " (start)"
            elif zone is self.simulation.end:
                role = " (end)"
            capacity = (
                "unlimited"
                if role
                else f"capacity {zone.max_drones}"
            )
            lines.append(
                f"  {self._zone(zone)}{role}: "
                f"{zone.zone_type}, {capacity}"
            )

        return "\n".join(lines)

    def token(self, move: str) -> str:
        """Color one movement token by its destination zone."""
        destination = move.split("-")[-1]
        zone = self.simulation.graph.zones.get(destination)

        if zone is None:
            return move

        return self.colorize(move, zone.color, self.color)

    def turn(self, number: int, moves: List[str]) -> str:
        """Return the colored description of one turn."""
        lines = [
            f"{BOLD}Turn {number}{RESET}" if self.color
            else f"Turn {number}",
            "  moves: " + " ".join(self.token(m) for m in moves),
        ]
        graph = self.simulation.graph

        for zone in graph.zones.values():
            if zone is self.simulation.start:
                continue
            if not zone.drones:
                continue
            ids = " ".join(f"D{i}" for i in zone.drones)
            limit = (
                "" if zone is self.simulation.end
                else f"/{zone.max_drones}"
            )
            lines.append(
                f"  {self._zone(zone)}{TYPE_MARKS.get(zone.zone_type, '')}"
                f" [{len(zone.drones)}{limit}]: {ids}"
            )

        waiting = self.simulation.start.drones
        if waiting:
            lines.append(
                f"  {self._zone(self.simulation.start)} (start): "
                + " ".join(f"D{i}" for i in waiting)
            )

        for drone in self.simulation.active_drones:
            if drone.transit_to is not None:
                lines.append(
                    f"  in flight: D{drone.drone_id} "
                    f"{self._zone(drone.current_zone)} -> "
                    f"{self._zone(drone.transit_to)} "
                    f"(arrives next turn)"
                )

        return "\n".join(lines)

    def observe(self, number: int, moves: List[str]) -> None:
        """Print one finished turn (usable as a simulation observer)."""
        print(self.turn(number, moves))

    def summary(self, turns: int) -> str:
        """Return the final summary line."""
        total = len(self.simulation.drones)
        return f"Done: {total} drones delivered in {turns} turns"
