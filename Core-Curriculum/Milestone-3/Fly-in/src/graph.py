"""Graph representation for the Fly-in simulation."""

import heapq
from typing import Dict, List

from src.connection import Connection
from src.zone import Zone


class Graph:
    """Represent the drone network as a graph."""

    UNREACHABLE: int = 10**9

    def __init__(self) -> None:
        """Initialize an empty graph."""
        self.zones: Dict[str, Zone] = {}
        self.connections: List[Connection] = []

    def add_zone(self, zone: Zone) -> None:
        """Add a zone to the graph."""
        self.zones[zone.name] = zone

    def add_connection(self, connection: Connection) -> None:
        """Add a connection to the graph."""
        self.connections.append(connection)

    def get_zone(self, name: str) -> Zone:
        """Return a zone by its name."""
        return self.zones[name]

    def get_neighbors(self, zone: Zone) -> List[Zone]:
        """Return all zones directly connected to a zone."""
        neighbors: List[Zone] = []

        for connection in self.connections:
            if connection.zone_a == zone:
                neighbors.append(connection.zone_b)
            elif connection.zone_b == zone:
                neighbors.append(connection.zone_a)

        return neighbors

    def get_connection(
        self,
        zone_a: Zone,
        zone_b: Zone,
    ) -> Connection | None:
        """Return the connection between two zones."""
        for connection in self.connections:
            if (
                connection.zone_a == zone_a
                and connection.zone_b == zone_b
            ) or (
                connection.zone_a == zone_b
                and connection.zone_b == zone_a
            ):
                return connection

        return None

    def is_blocked(self, zone: Zone) -> bool:
        """Return whether a zone is blocked."""
        return zone.zone_type == "blocked"

    def get_zone_cost(self, zone: Zone) -> int:
        """Return the movement cost of a zone."""
        if zone.zone_type == "restricted":
            return 2

        return 1

    def get_priority_cost(self, zone: Zone) -> int:
        """Return the priority value used to prefer priority zones."""
        if zone.zone_type == "priority":
            return 0

        return 1

    def find_path(
        self,
        start: Zone,
        end: Zone,
    ) -> List[Zone]:
        """Find a lowest-cost path while preferring priority zones."""
        distances: Dict[str, tuple[int, int]] = {
            zone.name: (self.UNREACHABLE, self.UNREACHABLE)
            for zone in self.zones.values()
        }

        previous: Dict[str, str | None] = {
            zone.name: None
            for zone in self.zones.values()
        }

        distances[start.name] = (0, 0)

        queue: List[tuple[int, int, str]] = [
            (0, 0, start.name)
        ]

        while queue:
            current_cost, current_priority, current_name = (
                heapq.heappop(queue)
            )

            current_distance = (
                current_cost,
                current_priority,
            )

            if current_distance != distances[current_name]:
                continue

            if current_name == end.name:
                break

            current_zone = self.zones[current_name]

            for neighbor in self.get_neighbors(current_zone):
                if self.is_blocked(neighbor):
                    continue

                movement_cost = self.get_zone_cost(
                    neighbor
                )
                priority_cost = self.get_priority_cost(
                    neighbor
                )

                new_distance = (
                    current_cost + movement_cost,
                    current_priority + priority_cost,
                )

                if new_distance >= distances[neighbor.name]:
                    continue

                distances[neighbor.name] = new_distance
                previous[neighbor.name] = current_name

                heapq.heappush(
                    queue,
                    (
                        new_distance[0],
                        new_distance[1],
                        neighbor.name,
                    ),
                )

        if distances[end.name][0] == self.UNREACHABLE:
            return []

        path_names: List[str] = []
        step_name: str | None = end.name

        while step_name is not None:
            path_names.append(step_name)
            step_name = previous[step_name]

        path_names.reverse()

        return [
            self.zones[name]
            for name in path_names
        ]
