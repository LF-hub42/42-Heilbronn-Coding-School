"""Zone representation for the Fly-in simulation."""

from typing import List


class Zone:
    """Represent a zone in the drone network."""

    def __init__(
        self,
        name: str,
        x: int,
        y: int,
        zone_type: str = "normal",
        color: str = "none",
        max_drones: int = 1,
    ) -> None:
        """Initialize a zone."""
        self.name: str = name
        self.x: int = x
        self.y: int = y
        self.zone_type: str = zone_type
        self.color: str = color
        self.max_drones: int = max_drones
        self.drones: List[int] = []
