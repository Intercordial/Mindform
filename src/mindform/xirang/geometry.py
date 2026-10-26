"""Plot geometry ([X-5], [X-6]): the grid of plots, columns, floors and boxes.

Plot (i, j) is the column x in [128 i, 128 i + 128), z in [128 j, 128 j + 128)
of world space (metres, y up), unbounded in y. Positions inside a plot are
local coordinates with x, z in [0, 128).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import Any

PLOT_EDGE = 128
PLOT_LIMIT = 2**31  # |i|, |j| < PLOT_LIMIT
Plot = tuple[int, int]
SIDES = {"east": (1, 0), "west": (-1, 0), "south": (0, 1), "north": (0, -1)}  # +x east, +z south


def is_plot(value: Any) -> bool:
    """A plot index: a pair of integers (not bools) within the grid's bounds."""
    return (
        isinstance(value, list | tuple)
        and len(value) == 2
        and all(isinstance(v, int) and not isinstance(v, bool) and -PLOT_LIMIT < v < PLOT_LIMIT for v in value)
    )


def as_plot(value: Any) -> Plot:
    if not is_plot(value):
        raise ValueError(f"not a plot index: {value!r}")
    return (int(value[0]), int(value[1]))


def plot_key(plot: Sequence[int]) -> str:
    """'i,j' (for file names and dictionary keys)."""
    return f"{int(plot[0])},{int(plot[1])}"


def parse_plot(text: str) -> Plot:
    """'3,-2' or '(3, -2)' -> (3, -2)."""
    parts = text.strip().strip("()[]").split(",")
    if len(parts) != 2:
        raise ValueError(f"not a plot: {text!r} (expected 'i,j')")
    return as_plot((int(parts[0]), int(parts[1])))


def plot_of(x: float, z: float) -> Plot:
    """The plot containing world position (x, z)."""
    return (math.floor(x / PLOT_EDGE), math.floor(z / PLOT_EDGE))


def origin(plot: Sequence[int]) -> tuple[int, int]:
    """World (x, z) of the plot's corner with the smallest coordinates."""
    return (plot[0] * PLOT_EDGE, plot[1] * PLOT_EDGE)


def to_world(plot: Sequence[int], pos: Sequence[float]) -> list[float]:
    x0, z0 = origin(plot)
    return [pos[0] + x0, pos[1], pos[2] + z0]


def to_local(plot: Sequence[int], pos: Sequence[float]) -> list[float]:
    x0, z0 = origin(plot)
    return [pos[0] - x0, pos[1], pos[2] - z0]


def neighbours(plot: Sequence[int]) -> list[Plot]:
    """The four edge-adjacent plots (east, west, south, north)."""
    return [(plot[0] + dx, plot[1] + dz) for dx, dz in SIDES.values()]


def side_of(plot: Sequence[int], other: Sequence[int]) -> str | None:
    """Which side of `plot` the edge-adjacent `other` is on (None if not adjacent)."""
    d = (other[0] - plot[0], other[1] - plot[1])
    return next((s for s, v in SIDES.items() if v == d), None)


def ring(plot: Sequence[int], radius: int = 1) -> list[Plot]:
    """The (2r+1)^2 neighbourhood of a plot, the plot itself first, then row by row."""
    out = [(plot[0], plot[1])]
    for dz in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx or dz:
                out.append((plot[0] + dx, plot[1] + dz))
    return out


def in_column(x: float, z: float) -> bool:
    """Is local (x, z) inside the plot's column?"""
    return 0 <= x < PLOT_EDGE and 0 <= z < PLOT_EDGE


def on_edge(x: float, z: float, tolerance: float = 1.0) -> str | None:
    """The side of the plot a local position lies on (within `tolerance` metres of the edge), if any."""
    if x >= PLOT_EDGE - tolerance:
        return "east"
    if x < tolerance:
        return "west"
    if z >= PLOT_EDGE - tolerance:
        return "south"
    if z < tolerance:
        return "north"
    return None


def point_in_polygon(x: float, z: float, polygon: Sequence[Sequence[float]]) -> bool:
    """Even-odd rule; points on an edge count as inside."""
    n = len(polygon)
    if n < 3:
        return False
    inside = False
    for k in range(n):
        x1, z1 = polygon[k][0], polygon[k][1]
        x2, z2 = polygon[(k + 1) % n][0], polygon[(k + 1) % n][1]
        # on the segment?
        cross = (x - x1) * (z2 - z1) - (z - z1) * (x2 - x1)
        if (
            abs(cross) < 1e-9
            and min(x1, x2) - 1e-9 <= x <= max(x1, x2) + 1e-9
            and min(z1, z2) - 1e-9 <= z <= max(z1, z2) + 1e-9
        ):
            return True
        if (z1 > z) != (z2 > z):
            xi = x1 + (z - z1) * (x2 - x1) / (z2 - z1)
            if x < xi:
                inside = not inside
    return inside


def footprint(pos: Sequence[float], yaw_deg: float, size: Sequence[float]) -> list[tuple[float, float]]:
    """The four (x, z) corners of a box of `size` (sx, sy, sz) centred at `pos` and turned by `yaw` degrees
    about y (counter-clockwise seen from above, as three.js rotation.y)."""
    hx, hz = size[0] / 2, size[2] / 2
    c, s = math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg))
    out = []
    for dx, dz in ((-hx, -hz), (hx, -hz), (hx, hz), (-hx, hz)):
        # three.js: x' = x cos + z sin, z' = -x sin + z cos
        out.append((pos[0] + dx * c + dz * s, pos[2] - dx * s + dz * c))
    return out


def box_in_column(pos: Sequence[float], yaw_deg: float, size: Sequence[float], eps: float = 1e-6) -> bool:
    """Does the turned box lie inside the plot's column (on the edge counts as inside)?"""
    return all(-eps <= x <= PLOT_EDGE + eps and -eps <= z <= PLOT_EDGE + eps for x, z in footprint(pos, yaw_deg, size))


def bounds(points: Iterable[Sequence[float]]) -> tuple[float, float, float, float]:
    """(min x, min z, max x, max z) of (x, z) points."""
    xs, zs = zip(*((p[0], p[1]) for p in points), strict=True)
    return min(xs), min(zs), max(xs), max(zs)


def in_rect(x: float, z: float, rect: Sequence[float]) -> bool:
    """Is (x, z) inside the rectangle [x0, z0, x1, z1] (edges included)?"""
    x0, z0, x1, z1 = rect
    return min(x0, x1) <= x <= max(x0, x1) and min(z0, z1) <= z <= max(z0, z1)
