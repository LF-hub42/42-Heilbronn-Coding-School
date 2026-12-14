"""Simulation management for the Fly-in project."""

from typing import Callable, List

from src.drone import Drone
from src.graph import Graph
from src.parser import Parser
from src.scheduler import Scheduler
from src.zone import Zone


class Simulation:
    """Manage drones and their movement through the network."""

    def __init__(
        self,
        graph: Graph,
        start: Zone,
        end: Zone,
        nb_drones: int,
    ) -> None:
        """Initialize the simulation."""
        self.graph: Graph = graph
        self.start: Zone = start
        self.end: Zone = end
        self.drones: List[Drone] = []
        self.turn: int = 0
        self.active_drones: List[Drone] = []

        self._create_drones(nb_drones)
        self._assign_paths()

    @classmethod
    def load_simulation(cls, filename: str) -> "Simulation":
        """Parse a map file, build its graph, and create its simulation."""
        parser = Parser(filename)
        lines = parser.read_lines()

        parser.parse_nb_drones(lines)
        parser.parse_zones(lines)
        parser.parse_connections(lines)

        if parser.start_zone is None or parser.end_zone is None:
            raise ValueError("Start or end zone is missing")

        graph = Graph()

        for zone in parser.zones:
            graph.add_zone(zone)

        for connection in parser.connections:
            graph.add_connection(connection)

        return cls(
            graph,
            parser.start_zone,
            parser.end_zone,
            parser.nb_drones,
        )

    def _create_drones(self, nb_drones: int) -> None:
        """Create all drones at the starting zone."""
        for drone_id in range(1, nb_drones + 1):
            drone = Drone(
                drone_id,
                self.start,
                self.end,
            )
            self.drones.append(drone)
            self.start.drones.append(drone.drone_id)
            self.active_drones.append(drone)

    def _assign_paths(self) -> None:
        """Schedule every drone on a conflict-free route."""
        if not self.graph.find_path(self.start, self.end):
            raise ValueError("No path from start to end")

        scheduler = Scheduler(self.graph, self.start, self.end)
        plans = scheduler.plan_all(len(self.drones))

        for drone, plan in zip(self.drones, plans):
            drone.set_path(plan.path)
            drone.action_turns = plan.action_turns

    def run_simulation(
        self,
        observer: Callable[[int, List[str]], None] | None = None,
    ) -> List[str]:
        """Run until delivery and return one movement line per turn."""
        turns: List[str] = []

        while not self.all_delivered():
            moves = self.step()

            if not moves:
                raise RuntimeError(
                    "Simulation is stuck: no drone can move"
                )

            turns.append(" ".join(moves))

            if observer is not None:
                observer(self.turn, moves)

        return turns

    def step(self) -> List[str]:
        """Advance the simulation by one simultaneous turn.

        The scheduler already reserved zones and links for every turn,
        so each drone just executes its planned action for this turn.
        """
        self.turn += 1
        moves: List[str] = []

        for drone in self.active_drones:
            if self.turn not in drone.action_turns:
                continue

            origin = drone.current_zone

            if drone.in_flight:
                target = drone.transit_to
                connection = self.graph.get_connection(
                    origin, drone.get_next_zone() or origin
                )
                if connection is not None:
                    connection.active_drones -= 1
                drone.complete_transit()
                if target is not None:
                    target.drones.append(drone.drone_id)
                    moves.append(f"D{drone.drone_id}-{target.name}")
                continue

            next_zone = drone.get_next_zone()
            if next_zone is None:
                continue

            origin.drones.remove(drone.drone_id)

            if next_zone.zone_type == "restricted":
                connection = self.graph.get_connection(origin, next_zone)
                if connection is not None:
                    connection.active_drones += 1
                drone.begin_transit()
                moves.append(
                    f"D{drone.drone_id}-{origin.name}-{next_zone.name}"
                )
            else:
                drone.move_next()
                next_zone.drones.append(drone.drone_id)
                moves.append(f"D{drone.drone_id}-{next_zone.name}")

        self.active_drones = [
            d for d in self.active_drones if not d.delivered
        ]

        return moves

    def all_delivered(self) -> bool:
        """Return whether all drones reached the destination."""
        return all(
            drone.delivered
            for drone in self.drones
        )
