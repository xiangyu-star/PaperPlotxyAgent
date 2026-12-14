"""Flag likely color-tile encodings for inspection, without rejecting genuine data grids."""
from __future__ import annotations

from collections import Counter
import csv
import gzip
import io
import itertools
import math
from pathlib import Path
import re
import zlib


def _pair(fields, pairs):
    for first, last in pairs:
        for name, index in fields.items():
            if name.endswith(first) and name[:-len(first)] + last in fields:
                return index, fields[name[:-len(first)] + last]
    return None


def _tiles(rows):
    header = next(rows)
    if not 5 <= len(header) <= 64:
        return None
    fields = {re.sub(r"[^a-z0-9]", "", name.casefold()).removesuffix("pt").removesuffix("px"): i
              for i, name in enumerate(header)}
    x = _pair(fields, (("left", "right"), ("xmin", "xmax"), ("x0", "x1")))
    y = _pair(fields, (("top", "bottom"), ("ymin", "ymax"), ("y0", "y1")))
    paint = next((fields[k] for k in ("rgb", "rgba", "hex", "fill", "color", "colour") if k in fields), None)
    if not x or not y or paint is None:
        return None
    colors, widths, heights = set(), Counter(), Counter()
    for i, row in enumerate(itertools.islice(rows, 4096), 1):
        if len(row) != len(header) or not re.fullmatch(r"#[a-fA-F0-9]{6}(?:[a-fA-F0-9]{2})?", row[paint]):
            return None
        colors.add(row[paint].lower())
        for axis, sizes in ((x, widths), (y, heights)):
            delta = abs(float(row[axis[0]]) - float(row[axis[1]]))
            if not math.isfinite(delta) or not delta:
                return None
            sizes[format(delta, ".2g")] += 1
        if i == 4096 and len(colors) >= 32 and all(z.most_common(1)[0][1] >= 0.8 * i for z in (widths, heights)):
            return {"sampled_rectangles": i, "distinct_colors": len(colors),
                    "hint": "Mostly equal-sized colored rectangles. Check for encoded image pixels. If present, "
                            "keep the tiles in _work only. Use grouped contours or measure_published_panel with "
                            "profile_bins to summarize coverage. Document calibration and uncertainty. "
                            "A real data grid should retain its row, column and measured value."}


def geometry_hint(package: Path):
    """Bound the sampled files and the decompressed prefix. Return no raw fields or file names."""
    folder = package / "example_input"
    if not folder.is_dir() or folder.resolve() != folder.absolute():
        return None
    for path in itertools.islice(folder.iterdir(), 16):
        name = path.name.lower()
        if not name.endswith((".csv", ".tsv", ".csv.gz", ".tsv.gz")) or path.is_symlink() or not path.is_file():
            continue
        try:
            opener = gzip.open if name.endswith(".gz") else open
            with opener(path, "rb") as stream:
                prefix = stream.read(1 << 20)
            lines = io.StringIO(prefix.decode("utf-8-sig", errors="replace"), newline="")
            result = _tiles(csv.reader(lines, delimiter="\t" if name.removesuffix(".gz").endswith(".tsv") else ","))
            if result:
                return result
        except (ValueError, OSError, StopIteration, EOFError, csv.Error, zlib.error):
            continue
    return None
