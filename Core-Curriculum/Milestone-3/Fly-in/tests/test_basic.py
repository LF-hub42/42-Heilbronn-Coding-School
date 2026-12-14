"""Basic integration tests for Fly-in."""

from src.graph import Graph
from src.parser import Parser
from src.simulation import Simulation


def main() -> None:
    """Test multiple drones with zone and link capacities."""
    parser = Parser("maps/medium/03_priority_puzzle.txt")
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

    simulation = Simulation(
        graph,
        parser.start_zone,
        parser.end_zone,
        parser.nb_drones,
    )

    print("Number of drones:", len(simulation.drones))

    while not simulation.all_delivered():
        moves = simulation.step()

        print(
            f"Turn {simulation.turn}:",
            " ".join(moves),
        )


if __name__ == "__main__":
    main()
