"""Test the supplied primitive with synthetic signed matrices and no paper data."""
from pathlib import Path
import json
import shutil
import subprocess
import tempfile
import unittest

from agent.react_tool_agent import build_default_registry


SKILL = Path(".agents/skills/paper-figure-reproduction-backend")
SOURCE = Path(__file__).resolve().parents[1] / SKILL / "references/signed-chords.R"


class SignedChordsTests(unittest.TestCase):
    def test_include_is_explicit_bounded_and_standalone(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            library = root / SKILL / "references"
            library.mkdir(parents=True)
            (library.parent / "SKILL.md").touch()
            registry = build_default_registry(root)
            registry.active_work = root / "jobs/c/_work"
            registry.active_work.mkdir(parents=True)
            dest = root / "jobs/c/package/plot.R"
            marker = "# @plotxy-include signed-chords"

            def write(content, name="plot.R"):
                return json.loads(registry.execute("write_job_file", {
                    "rel_path": "c/package/" + name, "content": content}))

            self.assertFalse(write(marker)["ok"])
            self.assertFalse(dest.exists())
            shutil.copyfile(SOURCE, library / SOURCE.name)
            self.assertNotIn("included", write(marker, "plot.py"))
            self.assertFalse(write(marker + "\n" + marker)["ok"])
            self.assertNotIn("included", write("x <- '" + marker + "'"))
            self.assertEqual(write(marker + "\r\n# backend")["included"], SOURCE.name)
            self.assertEqual(dest.read_text("utf8"), SOURCE.read_text("utf8").rstrip() + "\n# backend")

    @unittest.skipUnless(shutil.which("Rscript"), "Rscript unavailable")
    def test_signed_matrix_keeps_items_endpoints_widths_and_opposite_banks(self):
        text = SOURCE.read_text(encoding="utf8") + """
ordered <- rbind(c(0,-1,-1), c(-1,0,-1), c(-1,-1,0), c(1,1,1), c(1,0,1), c(1,1,0))
dimnames(ordered) <- list(letters[1:6], LETTERS[1:3])
stopifnot(all(signed_chord_layout(ordered)$items$item == c(4, 6, 5, 3, 2, 1)))
for (n in c(2, 3, 5)) {
  set.seed(n)
  x <- matrix(sample(-1:1, 24*n, replace=TRUE), 24, n)
  x[1,] <- 1
  x[2,] <- -1
  x[rowSums(abs(x)) == 0, 1] <- 1
  dimnames(x) <- list(paste0("i",1:24), paste0("c",1:n))
  l <- signed_chord_layout(x, c(24, 20), 1.1, .12, 27)
  e <- l$edge
  s <- l$sectors
  angles <- s$start[s$source > 0]
  stopifnot(all(sort(l$items$item) == seq_len(nrow(x))),
            all(s$source[s$source > 0] == c(seq_len(n), 2*n + 1L - seq_len(n))),
            abs(sum(s$width+s$gap) - 360) < 1e-7, abs(angles[1]-12 - (angles[n+1]-10) - 180) < 1e-7,
            nrow(e) == sum(abs(x)), all(abs(rowsum(e$to_width, e$item) - 1) < 1e-7),
            all(e$from >= 0), all(e$from + 1 <= s$extent[e$origin]),
            all(e$to + e$to_width <= s$extent[e$target] + 1e-7))
  actual <- matrix(0, nrow(x), n)
  actual[cbind(e$item, (e$source-1) %% n + 1)] <- ifelse(e$source > n, -1, 1)
  stopifnot(all(actual == x))
  # A single unit of angle covers the same count at every source. Weighted
  # marks with unequal memberships split only the occupied part of each slot.
  totals <- c(colSums(x == 1), colSums(x == -1)) + seq_len(2*n)
  w <- signed_chord_layout(x, c(30, 30), 1.1, .12, 27, totals, item_weight=8)
  src <- w$sectors$source > 0
  blocks <- length(w$groups)
  unit <- (360 - 1.1 * (blocks + 2) - .12 * (24 + 2*n - blocks - 2)) / (sum(totals) + 24 * 8)
  stopifnot(all(abs(w$sectors$width[src] / w$sectors$extent[src] - unit) < 1e-7),
            all(abs(w$items$width - 8 * unit) < 1e-7),
            abs(w$sectors$start[1] - w$source_degrees[1]/2 - 63) < 1e-7,
            all(abs(rowsum(w$edge$target_width_deg, w$edge$item) - 8 * unit) < 1e-7),
            all(w$edge$item == l$edge$item), all(w$edge$source == l$edge$source))
  for (i in seq_len(nrow(w$items))) {
    cells <- w$items[i, ]
    idx <- w$edge$item == cells$item
    a <- w$edge$target_start_deg[idx]
    b <- a + w$edge$target_width_deg[idx]
    stopifnot(abs(min(a) - (90 - cells$angle - 4 * unit)) < 1e-7,
              abs(max(b) - (90 - cells$angle + 4 * unit)) < 1e-7)
  }
  # A fixed start must survive changing item mass. Offsets move only
  # source endpoints, even after reversal of the second bank.
  pad <- seq_len(2*n) / 2
  for (mass in c(8,13)) {
    z <- signed_chord_layout(x, c(30,30), 1.1, .12, 27, totals, mass, pad, "start")
    z0 <- signed_chord_layout(x, c(30,30), 1.1, .12, 27, totals, mass, bearing_anchor="start")
    id <- z$edge$source
    stopifnot(abs(z$sectors$start[1] - 63) < 1e-7,
              all(abs(z$edge$from - z0$edge$from - pad[id]) < 1e-7),
              all(abs(z$edge$source_start_deg - z0$edge$source_start_deg -
                      pad[id] * z$edge$source_width_deg) < 1e-7),
              identical(z$edge$target_start_deg, z0$edge$target_start_deg),
              identical(z$sectors, z0$sectors))
  }
  priorities <- x * 0L
  priorities[x!=0] <- sample.int(sum(x!=0))
  z <- signed_chord_layout(x, source_totals=totals, source_offsets=pad,
                           item_weight=8, edge_rank=priorities)
  for (indices in list(split(seq_len(nrow(z$edge)),z$edge$item),
                       split(seq_len(nrow(z$edge)),z$edge$origin))) {
    by_source <- length(indices) <= 2*n
    for (ix in indices) {
      e <- z$edge[ix,]
      a <- if (by_source) e$from else e$to
      stopifnot(all(diff(e$placement_rank[order(a)])>0))
    }
  }
  for (v in list(abs(x), priorities*.5, priorities*-1, unname(priorities), priorities[-1,,drop=FALSE])) {
    stopifnot(inherits(try(signed_chord_layout(x,edge_rank=v),silent=TRUE),"try-error"))
  }
  for (v in list(0, -pad, 3 * pad, rep(Inf,2*n))) {
    stopifnot(inherits(try(signed_chord_layout(x, source_totals=totals, source_offsets=v),silent=TRUE),"try-error"))
  }
  for (v in list(-1, Inf, NA, c(3, 5))) {
    stopifnot(inherits(try(signed_chord_layout(x, item_weight=v), silent=TRUE), "try-error"))
  }
  stopifnot(inherits(try(signed_chord_layout(x, group_gap=180, item_weight=4),silent=TRUE),"try-error"))
  stopifnot(inherits(try(signed_chord_layout(x, source_totals=rep(0,2*n)),silent=TRUE),"try-error"))
  if (requireNamespace("circlize", quietly=TRUE)) {
    pdf("example.pdf", 10, 10)
    draw_signed_chords(l, rainbow(2*n), paste("set",1:(2*n)), label_rows=2L)
    draw_signed_chords(w, rainbow(2*n), paste("set",1:(2*n)), label_rows=2L)
    dev.off()
    stopifnot(file.size("example.pdf") > 1000)
  }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(["Rscript", "--vanilla", "-"], cwd=tmp, input=text, text=True,
                                    capture_output=True, encoding="utf-8", timeout=35)
            self.assertEqual(result.returncode, 0, result.stderr)
