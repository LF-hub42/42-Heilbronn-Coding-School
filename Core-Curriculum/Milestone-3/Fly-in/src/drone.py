"""Drone representation for the Fly-in simulation."""

from typing import List, Set

from src.zone import Zone


class Drone:
    """Represent a drone in the simulation."""

    def __init__(self, drone_id: int, start: Zone, end: Zone) -> None:
        """Initialize a drone."""
        self.drone_id: int = drone_id
        self.current_zone: Zone = start
        self.end_zone: Zone = end
        self.path: List[Zone] = []
        self.path_index: int = 0
        self.delivered: bool = False
        self.in_restricted_zone: bool = False
        self.transit_to: Zone | None = None
        self.action_turns: Set[int] = set()

    @property
    def in_flight(self) -> bool:
        """Return whether the drone is on a restricted connection."""
        return self.transit_to is not None

    def begin_transit(self) -> None:
        """Leave the current zone towards the next (restricted) zone."""
        self.transit_to = self.get_next_zone()
        self.in_restricted_zone = self.transit_to is not None

    def complete_transit(self) -> None:
        """Finish a restricted traversal and arrive at the target."""
        self.transit_to = None
        self.move_next()

    def set_path(self, path: List[Zone]) -> None:
        """Assign a path to the drone."""
        if not path:
            raise ValueError("Drone path cannot be empty")

        self.path = path
        self.path_index = 0
        self.current_zone = path[0]
        self.delivered = self.current_zone == self.end_zone
        self.in_restricted_zone = (
            self.current_zone.zone_type == "restricted"
        )

    def get_next_zone(self) -> Zone | None:
        """Return the next zone on the assigned path."""
        if not self.path:
            return None

        if self.path_index >= len(self.path) - 1:
            return None

        return self.path[self.path_index + 1]

    def move_next(self) -> bool:
        """Move the drone to the next zone on its path."""
        next_zone = self.get_next_zone()

        if next_zone is None:
            return False

        self.path_index += 1
        self.current_zone = next_zone

        self.in_restricted_zone = (
            self.current_zone.zone_type == "restricted"
        )

        if self.current_zone == self.end_zone:
            self.delivered = True
            self.in_restricted_zone = False

        return True
