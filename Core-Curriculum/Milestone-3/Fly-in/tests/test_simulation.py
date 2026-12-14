"""Simulation rule tests (movement, capacities, restricted zones)."""

import unittest
from typing import Dict, List, Tuple

from src.connection import Connection
from src.graph import Graph
from src.simulation import Simulation
from src.zone import Zone


def build(
    nb: int,
    zones: List[Tuple[str, str, int]],
    links: List[Tuple[str, str, int]],
) -> Simulation:
    """Build a simulation; the first zone is start, the last is end."""
    graph = Graph()
    objs: Dict[str, Zone] = {}
    for index, (name, kind, cap) in enumerate(zones):
        edge = index in (0, len(zones) - 1)
        objs[name] = Zone(name, index, 0, kind, "none",
                          nb if edge else cap)
        graph.add_zone(objs[name])
    for a, b, cap in links:
        graph.add_connection(Connection(objs[a], objs[b], cap))
    return Simulation(graph, objs[zones[0][0]], objs[zones[-1][0]], nb)


def run(sim: Simulation) -> List[List[str]]:
    """Run a bounded simulation and return the moves of every turn."""
    return [line.split() for line in sim.run_simulation()]


class RestrictedTests(unittest.TestCase):
    """Restricted zones take exactly two turns."""

    def test_reversed_connection_and_both_directions(self) -> None:
        """Either direction uses a connection token, then arrives next turn."""
        for origin, destination in (("s", "r"), ("r", "s")):
            with self.subTest(origin=origin, destination=destination):
                sim = build(
                    1,
                    [(origin, "restricted", 1),
                     (destination, "restricted", 1), ("e", "normal", 1)],
                    [("r", "s", 1), (destination, "e", 1)],
                )
                drone = sim.drones[0]
                departure = sim.step()
                self.assertEqual(len(departure), 1)
                self.assertIn(departure[0], ("D1-r-s", "D1-s-r"))
                self.assertTrue(drone.in_flight)
                self.assertIs(drone.current_zone, sim.start)
                self.assertIs(drone.transit_to,
                              sim.graph.zones[destination])
                self.assertEqual(sim.step(), [f"D1-{destination}"])
                self.assertFalse(drone.in_flight)
                self.assertIs(drone.current_zone,
                              sim.graph.zones[destination])
                self.assertEqual(sim.run_simulation(), ["D1-e"])
                self.assertEqual(sim.turn, 3)
                self.assertTrue(sim.all_delivered())
                self.assertEqual(sim.active_drones, [])

    def test_two_turn_timing_and_output(self) -> None:
        """D1 is in flight one turn, then arrives."""
        sim = build(1, [("s", "normal", 1), ("r", "restricted", 1),
                        ("e", "normal", 1)],
                    [("s", "r", 1), ("r", "e", 1)])
        self.assertEqual(run(sim),
                         [["D1-s-r"], ["D1-r"], ["D1-e"]])

    def test_link_held_then_released(self) -> None:
        """A link is reusable on the turn its drone arrives (VII.3)."""
        sim = build(2, [("s", "normal", 1), ("r", "restricted", 2),
                        ("e", "normal", 1)],
                    [("s", "r", 1), ("r", "e", 2)])
        self.assertEqual(
            run(sim),
            [["D1-s-r"], ["D1-r", "D2-s-r"], ["D1-e", "D2-r"], ["D2-e"]],
        )


class MovementTests(unittest.TestCase):
    """Zone and link capacity rules."""

    def test_waiting_and_delivered_drones_are_omitted(self) -> None:
        """A valid intermediate wait and delivery never add movement tokens."""
        sim = build(
            2, [("s", "normal", 1), ("a", "normal", 2),
                ("e", "normal", 1)],
            [("s", "a", 2), ("a", "e", 1)],
        )
        # Supply a valid schedule that forces waiting at the output bottleneck.
        for drone, arrival in zip(sim.drones, (2, 3)):
            drone.set_path([sim.start, sim.graph.zones["a"], sim.end])
            drone.action_turns = {1, arrival}

        self.assertEqual(sim.step(), ["D1-a", "D2-a"])
        self.assertEqual(sim.step(), ["D1-e"])
        self.assertIs(sim.drones[1].current_zone, sim.graph.zones["a"])
        self.assertFalse(sim.drones[1].delivered)
        self.assertEqual(sim.graph.zones["a"].drones, [2])
        self.assertEqual(sim.active_drones, [sim.drones[1]])
        self.assertEqual(sim.run_simulation(), ["D2-e"])
        self.assertEqual(sim.turn, 3)
        self.assertTrue(sim.all_delivered())
        self.assertEqual(sim.active_drones, [])
        self.assertEqual(sim.run_simulation(), [])
        self.assertEqual(sim.turn, 3)

    def test_same_turn_vacate_and_enter(self) -> None:
        """A zone vacated this turn can be entered this turn."""
        sim = build(2, [("s", "normal", 1), ("a", "normal", 1),
                        ("b", "normal", 1), ("e", "normal", 1)],
                    [("s", "a", 1), ("a", "b", 1), ("b", "e", 1)])
        turns = run(sim)
        self.assertEqual(turns[1], ["D1-b", "D2-a"])
        self.assertEqual(sim.turn, 4)

    def test_unlimited_start_end(self) -> None:
        """All drones leave together and arrive together."""
        sim = build(5, [("s", "normal", 1), ("e", "normal", 1)],
                    [("s", "e", 5)])
        self.assertEqual(len(run(sim)), 1)

    def test_link_capacity(self) -> None:
        """No more drones than the link capacity move per turn."""
        sim = build(4, [("s", "normal", 1), ("e", "normal", 1)],
                    [("s", "e", 2)])
        self.assertEqual([len(t) for t in run(sim)], [2, 2])

    def test_zone_capacity_and_waiting(self) -> None:
        """Waiting drones never exceed a zone capacity."""
        sim = build(3, [("s", "normal", 1), ("a", "normal", 1),
                        ("e", "normal", 1)],
                    [("s", "a", 3), ("a", "e", 3)])
        while not sim.all_delivered():
            self.assertTrue(sim.step())
            self.assertLessEqual(len(sim.graph.zones["a"].drones), 1)
        self.assertEqual(sim.turn, 4)

    def test_delivered_once_and_tracking(self) -> None:
        """Each drone arrives exactly once and leaves active tracking."""
        sim = build(3, [("s", "normal", 1), ("a", "normal", 2),
                        ("e", "normal", 1)],
                    [("s", "a", 2), ("a", "e", 2)])
        arrivals = [m for t in run(sim) for m in t if m.endswith("-e")]
        self.assertEqual(sorted(arrivals), ["D1-e", "D2-e", "D3-e"])
        self.assertEqual(sim.active_drones, [])
        self.assertTrue(all(d.delivered for d in sim.drones))


class ImpossibleTests(unittest.TestCase):
    """Blocked zones, impossible routes and deadlock protection."""

    def test_blocked_zone_avoided(self) -> None:
        """The path goes around a blocked zone."""
        sim = build(1, [("s", "normal", 1), ("x", "blocked", 1),
                        ("a", "normal", 1), ("b", "normal", 1),
                        ("e", "normal", 1)],
                    [("s", "x", 1), ("x", "e", 1), ("s", "a", 1),
                     ("a", "b", 1), ("b", "e", 1)])
        self.assertEqual(run(sim),
                         [["D1-a"], ["D1-b"], ["D1-e"]])

    def test_blocked_only_route_rejected(self) -> None:
        """No route through blocked zones is reported."""
        with self.assertRaises(ValueError):
            build(1, [("s", "normal", 1), ("x", "blocked", 1),
                      ("e", "normal", 1)],
                  [("s", "x", 1), ("x", "e", 1)])

    def test_deadlock_stops(self) -> None:
        """A stuck simulation raises instead of looping forever."""
        sim = build(1, [("s", "normal", 1), ("a", "normal", 1),
                        ("e", "normal", 1)],
                    [("s", "a", 1), ("a", "e", 1)])
        for drone in sim.drones:
            drone.action_turns = set()
        with self.assertRaises(RuntimeError):
            run(sim)


if __name__ == "__main__":
    unittest.main()
