"""Time-expanded reservation scheduler for the Fly-in drones."""

from typing import Dict, List, Set, Tuple

from src.connection import Connection
from src.graph import Graph
from src.zone import Zone

Score = Tuple[int, int]
Parent = Tuple[str, int] | None


class DronePlan:
    """A conflict-free plan: visited zones and the turns it acts on."""

    def __init__(self, path: List[Zone], action_turns: Set[int]) -> None:
        """Store the zones to visit and the turns the drone moves."""
        self.path: List[Zone] = path
        self.action_turns: Set[int] = action_turns


class Scheduler:
    """Plan drones one after another against shared reservation tables.

    Every drone gets the earliest-arriving route (preferring priority
    zones, then fewer waits in ordinary zones) that does not conflict
    with the reservations of the drones already planned. Capacities are
    therefore respected at every turn by construction, and no deadlock
    can occur.
    """

    def __init__(self, graph: Graph, start: Zone, end: Zone) -> None:
        """Build the adjacency used by the planner."""
        self.graph: Graph = graph
        self.start: Zone = start
        self.end: Zone = end
        self.adjacent: Dict[str, List[Tuple[Zone, Connection]]] = {
            name: [] for name in graph.zones
        }
        for connection in graph.connections:
            a, b = connection.zone_a, connection.zone_b
            self.adjacent[a.name].append((b, connection))
            self.adjacent[b.name].append((a, connection))
        self.occupancy: Dict[Tuple[int, str], int] = {}
        self.link_usage: Dict[Tuple[int, int], int] = {}

    def _unlimited(self, zone: Zone) -> bool:
        """Return whether a zone is the start or the end hub."""
        return zone is self.start or zone is self.end

    def _zone_free(self, zone: Zone, turn: int) -> bool:
        """Return whether a zone has room at the end of a turn."""
        if self._unlimited(zone):
            return True

        used = self.occupancy.get((turn, zone.name), 0)
        return used < zone.max_drones

    def _link_free(self, connection: Connection, turn: int) -> bool:
        """Return whether a link can be started on a turn."""
        used = self.link_usage.get((turn, id(connection)), 0)
        return used < connection.max_link_capacity

    def _reserve_zone(self, zone: Zone, turn: int) -> None:
        """Reserve a zone slot at the end of a turn."""
        if not self._unlimited(zone):
            key = (turn, zone.name)
            self.occupancy[key] = self.occupancy.get(key, 0) + 1

    def _reserve_link(self, connection: Connection, turn: int) -> None:
        """Reserve a link slot for a turn."""
        key = (turn, id(connection))
        self.link_usage[key] = self.link_usage.get(key, 0) + 1

    def horizon(self, nb_drones: int) -> int:
        """Return an upper bound on the turns worth planning."""
        return 3 * (len(self.graph.zones) + nb_drones) + 20

    def plan_all(self, nb_drones: int) -> List[DronePlan]:
        """Plan every drone in order.

        Raises:
            ValueError: If a drone cannot be scheduled.
        """
        limit = self.horizon(nb_drones)
        return [self._plan_one(limit) for _ in range(nb_drones)]

    def _plan_one(self, limit: int) -> DronePlan:
        """Plan one drone with a layered search over time."""
        layers: Dict[int, Dict[str, Tuple[Score, Parent]]] = {
            turn: {} for turn in range(limit + 3)
        }
        layers[0][self.start.name] = ((0, 0), None)
        final = -1

        for turn in range(limit + 1):
            states = layers[turn]
            if self.end.name in states:
                final = turn
                break

            for name, (score, _) in list(states.items()):
                self._expand(layers, self.graph.zones[name], turn, score)

        if final < 0:
            raise ValueError("No schedule found for all drones")

        return self._commit(layers, final)

    def _offer(
        self,
        layers: Dict[int, Dict[str, Tuple[Score, Parent]]],
        zone: Zone,
        turn: int,
        score: Score,
        parent: Parent,
    ) -> None:
        """Record a state if it improves the best score known."""
        known = layers[turn].get(zone.name)
        if known is None or score > known[0]:
            layers[turn][zone.name] = (score, parent)

    def _expand(
        self,
        layers: Dict[int, Dict[str, Tuple[Score, Parent]]],
        zone: Zone,
        turn: int,
        score: Score,
    ) -> None:
        """Add every state reachable from a zone at a turn."""
        origin = (zone.name, turn)
        priority, waits = score

        if self._zone_free(zone, turn + 1):
            penalty = 0 if self._unlimited(zone) else 1
            self._offer(
                layers, zone, turn + 1, (priority, waits - penalty), origin
            )

        for target, connection in self.adjacent[zone.name]:
            if target.zone_type == "blocked":
                continue
            if not self._link_free(connection, turn + 1):
                continue

            if target.zone_type == "restricted":
                if self._zone_free(target, turn + 2):
                    self._offer(
                        layers, target, turn + 2, score, origin
                    )
            elif self._zone_free(target, turn + 1):
                bonus = 1 if target.zone_type == "priority" else 0
                self._offer(
                    layers,
                    target,
                    turn + 1,
                    (priority + bonus, waits),
                    origin,
                )

    def _commit(
        self,
        layers: Dict[int, Dict[str, Tuple[Score, Parent]]],
        final: int,
    ) -> DronePlan:
        """Walk the best route back, reserve it and build the plan."""
        steps: List[Tuple[str, int, str, int]] = []
        name, turn = self.end.name, final

        while True:
            parent = layers[turn][name][1]
            if parent is None:
                break
            steps.append((parent[0], parent[1], name, turn))
            name, turn = parent

        steps.reverse()
        path: List[Zone] = [self.start]
        actions: Set[int] = set()

        for from_name, t_from, to_name, t_to in steps:
            source = self.graph.zones[from_name]
            target = self.graph.zones[to_name]

            if source is target:
                self._reserve_zone(source, t_to)
                continue

            connection = self._connection(source, target)
            self._reserve_link(connection, t_from + 1)
            self._reserve_zone(target, t_to)
            actions.update(range(t_from + 1, t_to + 1))
            path.append(target)

        return DronePlan(path, actions)

    def _connection(self, source: Zone, target: Zone) -> Connection:
        """Return the connection linking two adjacent zones."""
        for neighbor, connection in self.adjacent[source.name]:
            if neighbor is target:
                return connection

        raise ValueError("Zones are not connected")
