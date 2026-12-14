"""Parser compliance tests (Chapter VII.4 of the subject)."""

import glob
import os
import tempfile
import unittest
from itertools import permutations
from typing import List

from src.graph import Graph
from src.parser import ParseError, Parser

VALID = [
    "nb_drones: 2",
    "start_hub: s 0 0",
    "hub: a 1 0 [max_drones=2 color=red zone=priority]",
    "end_hub: e 2 0",
    "connection: s-a",
    "connection: a-e [max_link_capacity=2]",
]


def parse(lines: List[str]) -> Parser:
    """Write a map to a temporary file and fully parse it."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "map.txt")
        with open(path, "w", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n")
        parser = Parser(path)
        content = parser.read_lines()
        parser.parse_nb_drones(content)
        parser.parse_zones(content)
        parser.parse_connections(content)
        return parser


class ValidMapTests(unittest.TestCase):
    """Maps that must be accepted."""

    def test_valid_map(self) -> None:
        """A complete map is parsed with its metadata."""
        parser = parse(VALID)
        self.assertEqual(parser.nb_drones, 2)
        self.assertEqual(len(parser.zones), 3)
        self.assertEqual(parser.connections[1].max_link_capacity, 2)
        zone = parser.zones[1]
        self.assertEqual(
            (zone.zone_type, zone.color, zone.max_drones),
            ("priority", "red", 2),
        )

    def test_comments_blank_lines_and_metadata_order(self) -> None:
        """Comments and blanks are ignored; metadata order is free."""
        parser = parse([
            "# comment", "", "nb_drones: 1  # inline",
            "start_hub: s -1 -2 [zone=restricted color=blue]",
            "end_hub: e 2 0 [color=blue zone=normal]",
            "connection: s-e",
        ])
        self.assertEqual(parser.zones[0].x, -1)
        self.assertEqual(parser.zones[0].zone_type, "restricted")

    def test_start_end_ignore_max_drones(self) -> None:
        """Start and end zones can hold every drone."""
        parser = parse([
            "nb_drones: 5", "start_hub: s 0 0 [max_drones=1]",
            "end_hub: e 1 0 [max_drones=1]", "connection: s-e",
        ])
        self.assertEqual(parser.zones[0].max_drones, 5)
        self.assertEqual(parser.zones[1].max_drones, 5)

    def test_optional_metadata_and_all_orders(self) -> None:
        """Optional blocks and every zone metadata order stay valid."""
        tags = ("zone=priority", "color=red", "max_drones=2")
        cases = [
            ("", ("normal", "none", 1)),
            (" []", ("normal", "none", 1)),
            (" [color=red]", ("normal", "red", 1)),
        ]
        cases.extend(
            (" [" + " ".join(order) + "]", ("priority", "red", 2))
            for order in permutations(tags)
        )
        for suffix, expected in cases:
            for link_suffix, capacity in (
                ("", 1), (" []", 1), (" [max_link_capacity=2]", 2),
            ):
                with self.subTest(zone=suffix, connection=link_suffix):
                    lines = VALID.copy()
                    lines[2] = f"hub: a 1 0{suffix}"
                    lines[5] = f"connection: a-e{link_suffix}"
                    parser = parse(lines)
                    zone = parser.zones[1]
                    self.assertEqual(
                        (zone.zone_type, zone.color, zone.max_drones),
                        expected,
                    )
                    self.assertEqual(
                        parser.connections[1].max_link_capacity, capacity,
                    )

    def test_official_maps_parse(self) -> None:
        """Every provided map is accepted."""
        maps = glob.glob("maps/*/*.txt")
        self.assertTrue(maps)
        for path in maps:
            with self.subTest(path=path):
                parser = Parser(path)
                lines = parser.read_lines()
                parser.parse_nb_drones(lines)
                parser.parse_zones(lines)
                parser.parse_connections(lines)


class InvalidMapTests(unittest.TestCase):
    """Maps that must be rejected with a line number and a cause."""

    def check(self, lines: List[str], line: int | None, text: str) -> None:
        """Assert the parse error line number and message."""
        with self.assertRaises(ParseError) as context:
            parse(lines)
        self.assertEqual(context.exception.line_number, line)
        self.assertIn(text, str(context.exception))

    def test_malformed_metadata_brackets(self) -> None:
        """Bad bracket counts and placement report the original line."""
        templates = (
            "[{tag}]]", "[[{tag}]", "[[{tag}]]",
            "[{tag}", "{tag}]", "] [{tag}]", "] {tag} [",
            "[{tag}] trailing", "[{tag}] []", "[{tag}][{tag}]",
            "[{tag}] ]", "[{tag}] [",
        )
        definitions = (
            (1, "start_hub: s 0 0", "color=red"),
            (2, "hub: a 1 0", "color=red"),
            (3, "end_hub: e 2 0", "color=red"),
            (5, "connection: a-e", "max_link_capacity=2"),
        )
        for index, definition, tag in definitions:
            for template in templates:
                block = template.format(tag=tag)
                with self.subTest(definition=definition, block=block):
                    lines = VALID.copy()
                    lines[index] = f"{definition} {block}"
                    self.check(
                        ["# original line numbering", ""] + lines,
                        index + 3, "malformed metadata block",
                    )

    def test_invalid_maps(self) -> None:
        """Each malformed map reports the right line and cause."""
        h = VALID[1:]
        cases = [
            (["# c", "start_hub: s 0 0"] + VALID[2:], 2, "first line"),
            (["nb_drones: 0"] + h, 1, "positive"),
            (["nb_drones: x"] + h, 1, "positive"),
            (["nb_drones: -3"] + h, 1, "positive"),
            (["nb_drones: 1", "nb_drones: 2"] + h, 2, "duplicate nb_drones"),
            ([], 1, "empty"),
            (VALID[:1] + VALID[2:], None, "at end of file"),
            (VALID[:3] + VALID[4:], None, "at end of file"),
            (VALID + ["start_hub: t 5 5"], 7, "multiple start_hub"),
            (VALID + ["end_hub: t 5 5"], 7, "multiple end_hub"),
            (VALID + ["hub: a 5 5"], 7, "duplicate zone"),
            (VALID + ["hub: b-c 5 5"], 7, "dashes"),
            (VALID + ["hub: b 5"], 7, "invalid hub"),
            (VALID + ["hub: b 1.5 2"], 7, "integers"),
            (VALID + ["hub: b x 2"], 7, "integers"),
            (VALID + ["hub: b 5 5 [zone=lava]"], 7, "zone type"),
            (VALID + ["hub: b 5 5 [speed=1]"], 7, "unknown metadata"),
            (VALID + ["hub: b 5 5 [color]"], 7, "malformed metadata"),
            (VALID + ["hub: b 5 5 [color=red"], 7, "malformed metadata"),
            (VALID + ["hub: b 5 5 [max_drones=0]"], 7, "positive"),
            (VALID + ["hub: b 5 5 [max_drones=-1]"], 7, "positive"),
            (VALID + ["hub: b 5 5 [max_drones=x]"], 7, "positive"),
            (VALID + ["connection: s-z"], 7, "unknown zone"),
            (VALID + ["connection: s-a"], 7, "duplicate connection"),
            (VALID + ["connection: a-s"], 7, "duplicate connection"),
            (VALID + ["connection: s"], 7, "invalid connection"),
            (VALID + ["connection: s-a-e"], 7, "invalid connection"),
            (VALID + ["hub: b 5 5", "connection: s-b [max_link_capacity=0]"],
             8, "positive"),
            (VALID + ["hub: b 5 5", "connection: s-b [color=red]"],
             8, "unknown metadata"),
            (VALID + ["bogus line"], 7, "unknown definition"),
            (VALID[:5] + ["connection: a-late", "hub: late 9 9"],
             6, "before its definition"),
            (VALID[:2] + ["connection: s-e", "end_hub: e 2 0"],
             3, "before its definition"),
        ]
        for lines, number, text in cases:
            with self.subTest(lines=lines[-2:]):
                self.check(lines, number, text)

    def test_connection_before_definition(self) -> None:
        """A connection may not use a zone defined further down."""
        self.check(
            ["nb_drones: 1", "start_hub: s 0 0", "connection: s-e",
             "end_hub: e 1 0"],
            3, "before its definition",
        )


class FileAndCliTests(unittest.TestCase):
    """Graph integration with parsed data."""

    def test_graph_import(self) -> None:
        """Graph stays constructible from parsed data."""
        parser = parse(VALID)
        graph = Graph()
        for zone in parser.zones:
            graph.add_zone(zone)
        self.assertEqual(len(graph.zones), 3)


if __name__ == "__main__":
    unittest.main()
