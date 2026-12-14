"""Connection representation for the Fly-in simulation."""

from src.zone import Zone


class Connection:
    """Represent a connection between two zones."""

    def __init__(
        self,
        zone_a: Zone,
        zone_b: Zone,
        max_link_capacity: int = 1,
    ) -> None:
        """Initialize a connection."""
        self.zone_a: Zone = zone_a
        self.zone_b: Zone = zone_b
        self.max_link_capacity: int = max_link_capacity
        self.active_drones: int = 0

    def get_other_zone(self, zone: Zone) -> Zone:
        """Return the zone on the other side of the connection."""
        if zone == self.zone_a:
            return self.zone_b

        if zone == self.zone_b:
            return self.zone_a

        raise ValueError("Zone is not part of this connection")

    def has_capacity(self) -> bool:
        """Return whether the connection can accept another drone."""
        return self.active_drones < self.max_link_capacity
