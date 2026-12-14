"""Parser for Fly-in map files."""

import re
from typing import Dict, List, Set, Tuple

from src.connection import Connection
from src.zone import Zone

HUB_KEYS = ("start_hub", "end_hub", "hub")
ZONE_METADATA_KEYS = {"zone", "color", "max_drones"}
CONNECTION_METADATA_KEYS = {"max_link_capacity"}
INLINE_COMMENT = re.compile(r"\s#.*$")


class ParseError(ValueError):
    """Error found while parsing a map file, with its line number."""

    def __init__(self, message: str, line_number: int | None = None) -> None:
        """Store the cause and the 1-based line number, if known."""
        self.cause: str = message
        self.line_number: int | None = line_number
        if line_number is None:
            super().__init__(message)
        else:
            super().__init__(f"line {line_number}: {message}")


class Parser:
    """Read and validate a Fly-in map file."""

    VALID_ZONE_TYPES = {"normal", "blocked", "restricted", "priority"}

    def __init__(self, filename: str) -> None:
        """Initialize the parser."""
        self.filename: str = filename
        self.nb_drones: int = 0
        self.zones: List[Zone] = []
        self.connections: List[Connection] = []
        self.start_zone: Zone | None = None
        self.end_zone: Zone | None = None
        self.line_numbers: List[int] = []
        self._zone_lines: Dict[str, int] = {}

    def read_lines(self) -> List[str]:
        """Read meaningful lines, skipping blanks and comments.

        The original 1-based line number of every returned line is kept
        in ``self.line_numbers`` for error reporting.

        Raises:
            OSError: If the file cannot be read.
            ParseError: If the file is not valid UTF-8 text.
        """
        lines: List[str] = []
        self.line_numbers = []

        try:
            with open(self.filename, "r", encoding="utf-8") as file:
                for number, raw in enumerate(file, start=1):
                    line = INLINE_COMMENT.sub("", raw).strip()

                    if not line or line.startswith("#"):
                        continue

                    lines.append(line)
                    self.line_numbers.append(number)
        except UnicodeDecodeError as error:
            raise ParseError("file is not valid UTF-8 text") from error

        return lines

    def _number(self, lines: List[str], index: int) -> int:
        """Return the original line number of lines[index]."""
        if len(self.line_numbers) == len(lines):
            return self.line_numbers[index]

        return index + 1

    @staticmethod
    def _split_key(line: str) -> Tuple[str, str]:
        """Split 'key: value' into its stripped parts."""
        key, separator, value = line.partition(":")

        if not separator:
            return "", line

        return key.strip(), value.strip()

    def parse_nb_drones(self, lines: List[str]) -> int:
        """Extract and validate the number of drones.

        nb_drones must be the first meaningful line of the file.
        """
        if not lines:
            raise ParseError(
                "map is empty, missing nb_drones definition",
                1,
            )

        number = self._number(lines, 0)
        key, value = self._split_key(lines[0])

        if key != "nb_drones":
            raise ParseError(
                "the first line must be 'nb_drones: <positive_integer>'",
                number,
            )

        if not re.fullmatch(r"[0-9]+", value):
            raise ParseError(
                "nb_drones must be a positive integer, "
                f"got '{value}'",
                number,
            )

        nb_drones = int(value)

        if nb_drones <= 0:
            raise ParseError("nb_drones must be a positive integer", number)

        for index, line in enumerate(lines[1:], start=1):
            if self._split_key(line)[0] == "nb_drones":
                raise ParseError(
                    "duplicate nb_drones definition",
                    self._number(lines, index),
                )

        self.nb_drones = nb_drones
        return self.nb_drones

    def parse_zones(self, lines: List[str]) -> None:
        """Extract and validate all zones from the map."""
        for index, line in enumerate(lines):
            key, content = self._split_key(line)
            number = self._number(lines, index)

            if key not in HUB_KEYS:
                continue

            zone = self._parse_zone(content, key, number)

            if key == "start_hub":
                if self.start_zone is not None:
                    raise ParseError("multiple start_hub definitions", number)
                self.start_zone = zone
            elif key == "end_hub":
                if self.end_zone is not None:
                    raise ParseError("multiple end_hub definitions", number)
                self.end_zone = zone

            self._add_zone(zone, number)

        if self.start_zone is None:
            raise ParseError("missing start_hub definition at end of file")

        if self.end_zone is None:
            raise ParseError("missing end_hub definition at end of file")

    def parse_connections(self, lines: List[str]) -> None:
        """Extract and validate all connections from the map.

        Every line must be a known definition; unknown line types are
        reported here as well, as this is the last parsing stage.
        """
        seen: Set[Tuple[str, str]] = set()

        for index, line in enumerate(lines):
            key, content = self._split_key(line)
            number = self._number(lines, index)

            if key in HUB_KEYS or key == "nb_drones":
                continue

            if key != "connection":
                raise ParseError(f"unknown definition '{line}'", number)

            text, metadata = self._split_metadata(
                content, CONNECTION_METADATA_KEYS, number
            )

            names = text.split("-")

            if len(names) != 2 or not names[0] or not names[1]:
                raise ParseError(
                    "invalid connection, expected '<zone1>-<zone2>'",
                    number,
                )

            zone_a = self._find_zone(names[0], number)
            zone_b = self._find_zone(names[1], number)

            pair = (min(names), max(names))

            if pair in seen:
                raise ParseError(
                    f"duplicate connection '{names[0]}-{names[1]}'",
                    number,
                )

            seen.add(pair)

            capacity = self._positive_int(
                metadata.get("max_link_capacity", "1"),
                "max_link_capacity",
                number,
            )

            self.connections.append(Connection(zone_a, zone_b, capacity))

    @staticmethod
    def _positive_int(value: str, name: str, number: int) -> int:
        """Convert a value to a strictly positive integer."""
        if not re.fullmatch(r"[0-9]+", value) or int(value) <= 0:
            raise ParseError(
                f"{name} must be a positive integer, got '{value}'",
                number,
            )

        return int(value)

    @staticmethod
    def _split_metadata(
        content: str,
        allowed: Set[str],
        number: int,
    ) -> Tuple[str, Dict[str, str]]:
        """Split 'text [k=v ...]' into the text and a metadata dict."""
        metadata: Dict[str, str] = {}
        text = content

        if "[" in content or "]" in content:
            if (
                content.count("[") != 1
                or content.count("]") != 1
                or not content.endswith("]")
                or content.index("[") > content.index("]")
            ):
                raise ParseError("malformed metadata block", number)

            text, _, block = content[:-1].partition("[")
            text = text.strip()

            for tag in block.split():
                name, separator, value = tag.partition("=")

                if not separator or not name or not value:
                    raise ParseError(
                        f"malformed metadata '{tag}', expected key=value",
                        number,
                    )

                if name not in allowed:
                    raise ParseError(
                        f"unknown metadata key '{name}'", number
                    )

                if name in metadata:
                    raise ParseError(
                        f"duplicate metadata key '{name}'", number
                    )

                metadata[name] = value

        return text, metadata

    def _parse_zone(self, content: str, key: str, number: int) -> Zone:
        """Create and validate a Zone from a map definition."""
        text, metadata = self._split_metadata(
            content, ZONE_METADATA_KEYS, number
        )

        parts = text.split()

        if len(parts) != 3:
            raise ParseError(
                f"invalid {key}, expected '<name> <x> <y> [metadata]'",
                number,
            )

        name = parts[0]

        if "-" in name:
            raise ParseError(
                f"zone name '{name}' must not contain dashes", number
            )

        if not all(re.fullmatch(r"[+-]?[0-9]+", c) for c in parts[1:]):
            raise ParseError(
                f"coordinates of zone '{name}' must be integers", number
            )

        zone_type = metadata.get("zone", "normal")

        if zone_type not in self.VALID_ZONE_TYPES:
            raise ParseError(f"invalid zone type '{zone_type}'", number)

        if key == "hub":
            max_drones = self._positive_int(
                metadata.get("max_drones", "1"), "max_drones", number
            )
        else:
            # max_drones is ignored on start and end zones.
            max_drones = max(self.nb_drones, 1)

        return Zone(
            name,
            int(parts[1]),
            int(parts[2]),
            zone_type,
            metadata.get("color", "none"),
            max_drones,
        )

    def _add_zone(self, zone: Zone, number: int) -> None:
        """Add a zone and reject duplicate names."""
        if any(existing.name == zone.name for existing in self.zones):
            raise ParseError(f"duplicate zone name '{zone.name}'", number)

        self.zones.append(zone)
        self._zone_lines[zone.name] = number

    def _find_zone(self, name: str, number: int) -> Zone:
        """Find a previously defined zone by its name."""
        for zone in self.zones:
            if zone.name == name:
                if self._zone_lines.get(name, 0) > number:
                    raise ParseError(
                        f"zone '{name}' is used before its definition",
                        number,
                    )
                return zone

        raise ParseError(f"unknown zone '{name}'", number)
