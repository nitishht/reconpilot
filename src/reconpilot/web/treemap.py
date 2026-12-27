"""Splits a rectangle into smaller ones whose areas match a list of values (a treemap)."""

from dataclasses import dataclass


@dataclass
class Box:
    x: float
    y: float
    w: float
    h: float


def worst_shape(row: list[float], side: float) -> float:
    """How long and thin the thinnest box in this row is. 1 is a perfect square."""
    depth = sum(row) / side
    return max(max(depth * depth / area, area / (depth * depth)) for area in row)


def split(values: list[float], box: Box) -> list[Box]:
    """One box per value, in the same order. Give the values largest first."""
    scale = box.w * box.h / sum(values)
    areas = [v * scale for v in values]
    boxes: list[Box] = []
    left = Box(box.x, box.y, box.w, box.h)  # the space that is still empty
    while areas:
        side = min(left.w, left.h)
        # Add boxes to the row for as long as that keeps them close to square.
        count = 1
        while count < len(areas) and (
            worst_shape(areas[: count + 1], side) <= worst_shape(areas[:count], side)
        ):
            count += 1
        row, areas = areas[:count], areas[count:]
        depth, at = sum(row) / side, 0.0
        for area in row:
            length = area / depth
            if left.w >= left.h:  # stack the row down the left side
                boxes.append(Box(left.x, left.y + at, depth, length))
            else:  # lay the row along the top
                boxes.append(Box(left.x + at, left.y, length, depth))
            at += length
        if left.w >= left.h:
            left = Box(left.x + depth, left.y, left.w - depth, left.h)
        else:
            left = Box(left.x, left.y + depth, left.w, left.h - depth)
    return boxes
