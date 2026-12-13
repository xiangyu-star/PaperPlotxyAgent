"""Measure long, thin neutral rules on a comparison canvas without inferring axis roles."""
from __future__ import annotations

import numpy as np


def _horizontal_rules(gray: np.ndarray, ink: np.ndarray) -> list[list[int]]:
    """Return [row, first column, last column] in inclusive pixel coordinates."""
    minimum = max(24, round(ink.shape[1] * 0.10))
    # Close isolated one-pixel holes but keep adjacent panels and dashes separate.
    runs = ink.copy()
    runs[:, 1:-1] |= ink[:, :-2] & ink[:, 2:]
    padded = np.pad(gray, ((3, 3), (0, 0)), constant_values=255)
    candidates = []
    for row in np.flatnonzero(runs.sum(axis=1) >= minimum):
        edges = np.flatnonzero(np.diff(runs[row], prepend=False, append=False))
        for start, stop in edges.reshape(-1, 2):
            length = stop - start
            if length < minimum:
                continue
            # Both sides must be lighter along most of the stroke. This excludes
            # broad solid fills and their edges while allowing ticks to cross it.
            center = gray[row, start:stop]
            flanks = np.minimum(padded[row, start:stop], padded[row + 6, start:stop])
            if np.count_nonzero(flanks - center >= 32) < 0.80 * length:
                continue
            candidates.append((-length, center.mean(), row, start, stop))

    selected = []
    for _, _, row, start, stop in sorted(candidates):
        # The same antialiased stroke can appear in several neighboring rows.
        if any(abs(row - y) <= 2 and min(stop, x1 + 1) - max(start, x0) >= 0.8 * (stop - start)
               for y, x0, x1 in selected):
            continue
        selected.append([int(row), int(start), int(stop - 1)])
        if len(selected) == 8:
            break
    return sorted(selected)


def rule_geometry(rgb: np.ndarray) -> dict[str, list[list[int]]]:
    """Locate rule endpoints on one H×W RGB canvas, from the top-left pixel (0, 0)."""
    gray = rgb.mean(axis=2)
    ink = (gray <= 205) & (np.ptp(rgb, axis=2) <= 24)
    return {
        "horizontal_y_x0_x1": _horizontal_rules(gray, ink),
        "vertical_x_y0_y1": _horizontal_rules(gray.T, ink.T),
    }
