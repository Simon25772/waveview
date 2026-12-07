def hit_cursor(timestamps, x, left, right, position, active):
    """Return a visible marker near the mouse, preferring the active one on a tie."""
    candidates = [(abs(position(t) - x), i != active, i) for i, t in enumerate(timestamps)
                  if t is not None and left <= t <= right]
    if candidates:
        distance, _, index = min(candidates)
        if distance <= 7:
            return index
    return None
