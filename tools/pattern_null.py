"""Conditional randomization of signed set memberships in measured universes.

A local analysis primitive. The caller supplies and documents the upstream
population and the statistical decisions. No statistical symbol is generated.
"""
from __future__ import annotations

import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile

import numpy as np


_MAX_BYTES = 64 * 1024**2


def schema():
    return {
        "type": "object",
        "properties": {
            "population": {"type": "string", "description":
                "Current _work TSV with unique item column then 2–10 source columns. Each cell is -1 or 1 "
                "if selected, 0 if eligible but unselected, NA if outside that source's universe."},
            "universe_basis": {"type": "string", "description":
                "Identify full preselection populations, mapping, exclusions and any approximation."},
            "min_sources": {"type": "integer", "minimum": 2, "maximum": 10},
            "sampling": {"type": "string", "enum": ["disjoint", "independent_rows"],
                         "description": "One shuffle per set, or independent signed samples using extra rows for ties."},
            "replicates": {"type": "integer", "minimum": 1, "maximum": 50000},
            "seed": {"type": "integer", "minimum": 0, "maximum": 2147483647},
        },
        "required": ["population", "universe_basis", "min_sources", "sampling", "replicates", "seed"],
        "additionalProperties": False,
    }


def _load(raw):
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig")), delimiter="\t", strict=True)
    header = next(reader, [])
    if (not 3 <= len(header) <= 11 or header[0] != "item" or len(set(header)) != len(header)
            or not all(0 < len(h) <= 100 and h == h.strip() and h.isprintable() for h in header)):
        raise ValueError("Use an item column followed by 2–10 distinct source names.")
    keys, rows = set(), []
    values = {"NA": -1, "0": 0, "1": 1, "-1": 2}
    for line, row in enumerate(reader, 2):
        if (len(row) != len(header) or not row[0] or row[0] != row[0].strip()
                or not row[0].isprintable() or row[0] in keys
                or not all(code in values for code in row[1:])):
            raise ValueError(f"Check unique IDs, population coverage and direction codes at line {line}.")
        keys.add(row[0])
        rows.append([values[code] for code in row[1:]])
        if len(rows) > 200000:
            raise ValueError("Too many background rows for this tool.")
    if not rows:
        raise ValueError("Empty background.")
    array = np.asarray(rows, dtype=np.int32)
    if np.any(np.all(array < 0, axis=1)):
        raise ValueError("Remove items outside all declared populations.")
    if np.any(np.sum(array == 0, axis=0) == 0):
        raise ValueError("Supply the complete eligible background for each source, not just selected rows.")
    if np.any(np.sum(array > 0, axis=0) == 0):
        raise ValueError("A source contains no selected observations.")
    return header[1:], array


def _one_draw(universes, n_items, rng, sampling):
    # The first digit is the first source. Leading zeroes encode the empty state.
    code = np.zeros(n_items, dtype=np.int32)
    extra = None
    if sampling == "independent_rows":
        extra = np.zeros_like(code)
        present = np.zeros(n_items, dtype=bool)
    for i, (index, pos, neg) in enumerate(universes):
        scale = 3 ** i
        if sampling == "disjoint":
            take = rng.choice(index, size=pos+neg, replace=False)
            code[take[:pos]] += scale
            code[take[pos:]] += 2 * scale
        else:
            first = rng.choice(index, size=pos, replace=False)
            second = rng.choice(index, size=neg, replace=False)
            present[first] = True
            shared = present[second]
            code[first] += scale
            code[second[~shared]] += 2 * scale
            extra[second[shared]] += 2 * scale
            present[first] = False
    return code, extra


def randomize(array, min_sources, sampling, replicates, seed):
    n, width = array.shape
    if (type(min_sources) is not int or not 2 <= min_sources <= width
            or type(replicates) is not int or not 1 <= replicates <= 50000
            or type(seed) is not int or not 0 <= seed < 2**31
            or sampling not in ("disjoint", "independent_rows")):
        raise ValueError("Invalid minimum count, sampling model, replicate count or seed.")
    if replicates * (n + 3**width) > 3_000_000_000:
        raise ValueError("Requested simulation exceeds the bounded work allowance.")
    universe = [(np.flatnonzero(col >= 0), int(np.sum(col == 1)), int(np.sum(col == 2))) for col in array.T]
    measured = np.maximum(array, 0)
    included = np.sum(measured > 0, axis=1) >= min_sources
    if np.all(included):
        raise ValueError("Every row is a displayed intersection. Verify and supply the unfiltered populations.")
    codes = measured[included] @ (3**np.arange(width, dtype=np.int32))
    patterns, observed = np.unique(codes, return_counts=True)
    if not len(patterns):
        raise ValueError("No observed intersections at this minimum. Check identities and direction mapping.")
    rng = np.random.Generator(np.random.PCG64(seed))
    result = np.zeros((4, len(patterns)), dtype=np.int64)
    for _ in range(replicates):
        base, extra = _one_draw(universe, n, rng, sampling)
        counts = np.bincount(base, minlength=3**width)[patterns]
        if extra is not None:
            counts += np.bincount(extra, minlength=3**width)[patterns]
        result[0] += counts
        result[1] += counts > 0
        result[2] += counts > observed
        result[3] += counts == observed
    table = []
    for j, pattern in enumerate(patterns):
        signs = [(0, 1, -1)[int(pattern // (3**k) % 3)] for k in range(width)]
        table.append(signs + [int(observed[j]), replicates, *map(int, result[:, j])])
    sizes = [(int(len(ix)), pos, neg) for ix, pos, neg in universe]
    return table, sizes


def analyze(work: Path, path: Path, *, universe_basis, min_sources, sampling, replicates, seed):
    root = work.resolve(strict=True)
    if (work.is_symlink() or root.name != "_work" or not path.is_relative_to(root)
            or path.suffix.lower() != ".tsv" or path.resolve(strict=True) != path
            or not path.is_file() or path.stat().st_nlink != 1 or not 0 < path.stat().st_size <= _MAX_BYTES):
        raise ValueError("Choose a regular population TSV inside this task's _work directory.")
    if not isinstance(universe_basis, str) or not 12 <= len(universe_basis.strip()) <= 1600:
        raise ValueError("Document each background, its provenance and any approximations.")
    raw = path.read_bytes()
    keys, array = _load(raw)
    columns = ["observed", "replicates", "null_sum", "null_nonzero", "null_greater", "null_equal"]
    if set(columns).intersection(keys):
        raise ValueError("Rename source columns that conflict with the output measures.")
    rows, sizes = randomize(array, min_sources, sampling, replicates, seed)
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter="\t", lineterminator="\n")
    writer.writerow(keys + columns)
    writer.writerows(rows)
    data = buf.getvalue().encode()
    info = dict(population=path.relative_to(root).as_posix(), input_sha256=sha256(raw).hexdigest(),
                universe_basis=universe_basis, source_order=keys, sizes=[
                    dict(source=key, eligible=n, positive=up, negative=down) for key, (n, up, down) in zip(keys, sizes)],
                sampling=sampling, seed=seed, min_sources=min_sources, replicates=replicates,
                rng="NumPy Generator PCG64", numpy=np.__version__, output_sha256=sha256(data).hexdigest())
    stamp = json.dumps(info, ensure_ascii=False, sort_keys=True, indent=2).encode()
    name = "null-" + sha256(stamp).hexdigest()[:16]
    dest = root / name
    if dest.is_symlink() or dest.resolve() != dest:
        raise ValueError("Unexpected output redirect.")
    if dest.exists():
        for filename, content in [("patterns.tsv", data), ("method.json", stamp)]:
            file = dest/filename
            if (not file.is_file() or file.resolve() != file or file.stat().st_nlink != 1 or
                    file.stat().st_size != len(content) or file.read_bytes() != content):
                raise ValueError("A previous result at this path changed. No files overwritten.")
    else:
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            folder = Path(tmp)/name
            folder.mkdir()
            (folder/"patterns.tsv").write_bytes(data)
            (folder/"method.json").write_bytes(stamp)
            folder.rename(dest)
    return dict(ok=True, patterns=len(rows), selected_items=int(sum(row[len(keys)] for row in rows)),
                sizes=info["sizes"], output=f"_work/{name}/patterns.tsv", method=f"_work/{name}/method.json",
                note="Independent Monte Carlo counts only. The caller must verify the population and method, "
                     "including the tail, equality convention and thresholds. No published probabilities inferred.")
