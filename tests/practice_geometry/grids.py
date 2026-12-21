"""Independent counts for the three non-attacking cell problems."""


def _max_by_rows(height, width):
    """Exact dynamic program over all allowed masks for the last row."""
    masks = [v for v in range(1 << width) if not v & (v << 1)]
    best = {0: 0}
    for _ in range(height):
        best = {v: v.bit_count() + max(score for u, score in best.items() if not u & v)
                for v in masks}
    return max(best.values())


def verify(rows):
    assert [r["level"] for r in rows] == [1, 3, 4]
    first, torus, last = (int(r["correct_answer"]) for r in rows)
    assert first == _max_by_rows(5, 7)

    # All legal cyclic columns of height nine. Two disjoint ones of maximum
    # size can be repeated five times, including across the horizontal seam.
    masks = [v for v in range(1 << 9) if not v & (v << 1) and not (v & 1 and v & 256)]
    max_pair = max((u | v).bit_count() for u in masks for v in masks if not u & v)
    assert torus == 5 * max_pair

    # Group the actual row/column indices by the forbidden strides.
    # No ceiling formula or assumed sizes are used for these components.
    total = 0
    for start_y in range(3):
        for start_x in range(4):
            total += _max_by_rows(len(range(start_y, 14, 3)), len(range(start_x, 14, 4)))
    assert last == total
