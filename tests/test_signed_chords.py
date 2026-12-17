"""Test the supplied primitive with synthetic signed matrices and no paper data."""
from pathlib import Path
import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest

from agent.react_tool_agent import build_default_registry
from tools.membership_plot import radial_label_source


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
            radial = "# @plotxy-include radial-labels"
            self.assertFalse(write(radial)["ok"])
            for name in ("radial-labels.R", "signed-profile.R"):
                shutil.copyfile(SOURCE.with_name(name), library / name)
            added = write(radial)
            self.assertEqual(added["included"], "radial-labels.R")
            self.assertIn("mathematical degrees", added["radial_units"])
            self.assertIn("unchanged", added["radial_units"])
            self.assertIn("circos_label_row", added["radial_units"])
            code = dest.read_text("utf8")
            self.assertIn("pack_item_rays <- function", code)
            self.assertIn("radial_labels <- function", code)
            self.assertIn("circos_label_row <- function", code)
            self.assertNotIn("plot_signed_layout <-", code)
            self.assertNotIn("read_membership <-", code)
            self.assertNotIn("render_membership <-", code)
            self.assertFalse(write(radial + "\n" + radial)["ok"])
            self.assertNotIn("included", write(radial, "main.py"))
            self.assertEqual(write(marker + "\n" + radial)["included"], "signed-chords.R, radial-labels.R")
            (library / "signed-profile.R").write_text("unrelated")
            self.assertFalse(write(radial)["ok"])
            preparation = "# @plotxy-include chord-endpoints"
            shutil.copyfile(SOURCE.with_name("chord-endpoints.R"), library / "chord-endpoints.R")
            old = dest.read_bytes()
            self.assertFalse(write(preparation)["ok"])
            self.assertEqual(old, dest.read_bytes())
            task = {"rel_path": "c/_work/prepare.R", "content": preparation}
            report = json.loads(registry.execute("write_job_file", task))
            self.assertEqual(report["included"], "chord-endpoints.R")
            self.assertIn("native_chord_order <- function", (registry.active_work / "prepare.R").read_text())
            draws = "# @plotxy-include signed-draws"
            shutil.copyfile(SOURCE.with_name("signed-draws.R"), library / "signed-draws.R")
            self.assertFalse(write(draws)["ok"])
            self.assertEqual(old, dest.read_bytes())
            task["content"] = draws
            report = json.loads(registry.execute("write_job_file", task))
            self.assertEqual(report["included"], "signed-draws.R")
            self.assertIn("signed_draw_counts <- function", (registry.active_work / "prepare.R").read_text())

    @unittest.skipUnless(shutil.which("Rscript"), "Rscript unavailable")
    def test_signed_draws_preserve_order_repeated_rows_and_next_rng_state(self):
        script = SOURCE.with_name("signed-draws.R").read_text("utf8") + """
pools <- list(z = c("x", "x", "a", "x", "q"), a = c("a", "b", "x", "x"),
              b = c("x", "a", "q", "q", "x", "x"))
s <- matrix(c(2L, 3L, 1L, 0L, 0L, 4L), 3, 2, dimnames = list(names(pools), c("positive","negative")))
patterns <- as.matrix(expand.grid(z = -1:1, a = -1:1, b = -1:1))
patterns <- patterns[rowSums(abs(patterns)) > 0, ]
reference <- function(sizes, method) {
  names.drawn <- signs <- vector("list", length(pools))
  for (j in seq_along(pools)) {
    m <- sizes[j, ]
    a <- pools[[j]]
    hit <- if (method == "separate") c(sample(a, m[1]), sample(a, m[2])) else sample(a, sum(m))
    names.drawn[[j]] <- paste(hit, ave(seq_along(hit), hit, FUN = seq_along), sep = "|")
    signs[[j]] <- rep(ifelse(names(m) == "positive", 1L, -1L), m)
  }
  rows <- unique(unlist(names.drawn))
  matrix <- sapply(seq_along(pools), function(j) signs[[j]][match(rows, names.drawn[[j]])])
  matrix[is.na(matrix)] <- 0L
  keys <- function(mat) apply(mat, 1L, paste, collapse = ",")
  tabulate(match(keys(matrix), keys(patterns)), nrow(patterns))
}
for (method in c("separate", "disjoint")) for (sizes in list(s, s[, 2:1])) {
  set.seed(346)
  expected <- t(replicate(60L, reference(sizes, method)))
  next_expected <- runif(4)
  set.seed(346)
  got <- signed_draw_counts(pools, sizes, patterns, 60L, method)
  stopifnot(identical(unname(got), unname(expected)), identical(runif(4), next_expected))
}
fails <- function(x = pools, m = s, p = patterns, n = 2L, method = "separate")
  inherits(try(signed_draw_counts(x, m, p, n, method), silent = TRUE), "try-error")
bad <- pools
bad$b[3] <- NA_character_
too_many <- s
too_many[1, ] <- 4L
stopifnot(fails(x = bad), fails(x = rev(pools)), fails(m = s[3:1, ]),
          fails(m = too_many, method = "disjoint"), fails(n = 1.5), fails(n = Inf),
          fails(method = "replace"), fails(p = rbind(patterns, patterns[1, ])),
          fails(p = patterns[, 3:1]), fails(p = patterns + 1L), fails(p = rbind(patterns, 0)))
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "draw.R"
            path.write_text(script, encoding="utf8")
            result = subprocess.run(["Rscript", "--vanilla", path.name], cwd=tmp, timeout=40,
                                    capture_output=True, text=True, encoding="utf8")
            self.assertEqual(result.returncode, 0, result.stderr[:600])
            self.assertEqual(list(path.parent.iterdir()), [path])

    @unittest.skipUnless(shutil.which("Rscript"), "Rscript unavailable")
    def test_native_ties_and_unconnected_weights_are_measured_on_both_ends(self):
        script = SOURCE.with_name("chord-endpoints.R").read_text("utf8") + """
if (!requireNamespace("circlize", quietly = TRUE)) quit(status = 77)
edges <- data.frame(from = c("p","q","q","p","p","q"), to = c("m","n","m","n","p","q"),
                    value = c(1,1,1,1,4,3), value2 = c(5,5,5,5,4,3))
old <- dev.cur()
down <- native_chord_order(edges, TRUE, TRUE)
up <- native_chord_order(edges, TRUE, FALSE)
stopifnot(identical(old, dev.cur()), down$input_paint_order == "reverse_rank",
          identical(down$links$placement_rank, 4:1), all(down$leading_offsets == c(4,3)),
          all(down$links$target_fraction == c(.5,.5,0,0)),
          all(down$links$source_start == c(5,4,3,4)), up$input_paint_order == "rank",
          identical(up$links$placement_rank, 1:4), all(up$leading_offsets == 0),
          all(up$links$target_fraction == c(0,0,.5,.5)))
fails <- function(...) inherits(try(native_chord_order(...), silent = TRUE), "try-error")
stopifnot(fails(edges, TRUE, c(TRUE, FALSE)), fails(edges, "default", FALSE),
          fails(rbind(edges, edges[1,]), TRUE, TRUE), fails(edges, TRUE, TRUE, 1L))
edges$value[2] <- 7
stopifnot(fails(edges, TRUE, TRUE), identical(old, dev.cur()))
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "order.R"
            path.write_text(script, encoding="utf8")
            result = subprocess.run(["Rscript", "--vanilla", "order.R"], cwd=tmp, timeout=30,
                                    capture_output=True, text=True, encoding="utf8")
            if result.returncode == 77:
                self.skipTest("circlize unavailable")
            self.assertEqual(result.returncode, 0, result.stderr[:600])
            self.assertEqual(list(path.parent.iterdir()), [path])

    @unittest.skipUnless(shutil.which("Rscript"), "Rscript unavailable")
    def test_tracking_keeps_radial_anchors_kerning_and_selectable_identifiers(self):
        script = radial_label_source(SOURCE.parents[1]) + r"""
stopifnot(name_tracking("Ab-2.x", 5) == .15, name_tracking("T3", 12) == .18,
          name_tracking("X", 5) == 0, name_tracking("two words", 5) == 0,
          name_tracking("\u4e2d\u6587", 5) == 0, name_tracking("Ae\u0301", 5) == 0)
if (!capabilities("cairo")) quit(status=77)
cairo_pdf("names.pdf", width=4, height=4, family="Helvetica", pointsize=10, onefile=TRUE)
par(mar=rep(0,4), xaxs="i", yaxs="i")
for (tracked in c(FALSE, TRUE)) {
  plot.new()
  plot.window(c(0,288), c(0,288))
  words <- c("Ta7gj", "Tox12", "Yp-39", "AV4.T", "A")
  for (i in seq_along(words)) {
    step <- if (tracked) name_tracking(words[i], 5) else 0
    paint_name(144, i * 47, words[i], c(32, -47, 83, -11, 0)[i],
               i %% 2L == 0L, 5, 3L + i %% 2L, "black", step)
  }
}
dev.off()
"""
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(["Rscript", "--vanilla", "-"], input=script, cwd=tmp,
                                    capture_output=True, encoding="utf8", timeout=30)
            if result.returncode == 77:
                self.skipTest("Cairo unavailable")
            self.assertEqual(result.returncode, 0, result.stderr[:900])
            if not importlib.util.find_spec("pymupdf"):
                self.skipTest("PyMuPDF unavailable")
            import pymupdf
            with pymupdf.open(Path(tmp) / "names.pdf") as doc:
                def runs(page):
                    return {"".join(chr(c[0]) for c in t["chars"]): t for t in page.get_texttrace()}
                first, last = map(runs, doc)
                self.assertEqual(set(first), {"Ta7gj", "Tox12", "Yp-39", "AV4.T", "A"})
                self.assertEqual(first.keys(), last.keys())
                for word, before in first.items():
                    after = last[word]
                    for k in ("dir", "size", "font", "flags", "color"):
                        self.assertEqual(before[k], after[k])
                    dx, dy = before["dir"]
                    shifts = []
                    for a, b in zip(before["chars"], after["chars"]):
                        x, y = b[2][0] - a[2][0], b[2][1] - a[2][1]
                        self.assertAlmostEqual(x * dy - y * dx, 0, delta=.015)
                        shifts.append(x * dx + y * dy)
                    inner = -1 if word in ("Tox12", "AV4.T") else 0
                    self.assertAlmostEqual(shifts[inner], 0, delta=.015)
                    for a, b in zip(shifts, shifts[1:]):
                        self.assertAlmostEqual(b - a, .15, delta=.015)

    @unittest.skipUnless(shutil.which("Rscript"), "Rscript unavailable")
    def test_tracking_on_projected_coordinates_preserves_device_advances_and_whole_words(self):
        code = radial_label_source(SOURCE.parents[1]) + r"""
if (!capabilities("cairo")) quit(status=77)
cairo_pdf("projected.pdf", width=5, height=4, family="Helvetica", pointsize=10, onefile=TRUE)
par(mar=rep(0,4), xaxs="i", yaxs="i")
for (advance in c(0,.03)) {
  plot.new()
  plot.window(c(-1,1),c(-1.4,1.4))
  radial_labels(c(32, 128, 242, 320), c("Ta7gj","AV2r","Ta9","800"), .7, 5,
                face=c(3L,4L,3L,1L), projected=TRUE, tracking_em=advance)
}
dev.off()
"""
        with tempfile.TemporaryDirectory() as tmp:
            run = subprocess.run(["Rscript", "--vanilla", "-"], cwd=tmp, input=code,
                                 capture_output=True, encoding="utf8", timeout=30)
            if run.returncode == 77 or not importlib.util.find_spec("pymupdf"):
                self.skipTest("Cairo or PyMuPDF unavailable")
            self.assertEqual(run.returncode, 0, run.stderr[:900])
            import pymupdf
            with pymupdf.open(Path(tmp) / "projected.pdf") as doc:
                def runs(page):
                    return {"".join(chr(c[0]) for c in x["chars"]): x for x in page.get_texttrace()}
                old, new = map(runs, doc)
                self.assertEqual(set(old), {"Ta7gj", "AV2r", "Ta9", "800"})
                self.assertEqual(set(old), set(new))
                for key, t in old.items():
                    dx, dy = t["dir"]
                    shifts = []
                    for a, b in zip(t["chars"], new[key]["chars"]):
                        x, y = b[2][0] - a[2][0], b[2][1] - a[2][1]
                        shifts.append(x * dx + y * dy)
                        self.assertAlmostEqual(x * dy - y * dx, 0, delta=.018)
                    self.assertAlmostEqual(shifts[-1 if key in ("AV2r", "Ta9") else 0], 0, delta=.018)
                    for a, b in zip(shifts, shifts[1:]):
                        self.assertAlmostEqual(b - a, 0 if key == "800" else .15, delta=.018)

    @unittest.skipUnless(shutil.which("Rscript"), "Rscript unavailable")
    def test_native_radial_text_preserves_angles_groups_counts_and_page_limits(self):
        text = radial_label_source(SOURCE.parents[1]) + """
pdf("radial.pdf", width=7.2, height=7.5, family="Helvetica")
par(mar=rep(0,4), xaxs="i", yaxs="i")
plot.new()
plot.window(c(-1,1), c(-1,1), asp=1)
# Two independently measured label styles, with the first group crossing north.
theta <- (94 - (0:299) * 1.2) %% 360
keys <- sprintf("Marker%03d", 1:300)
group <- rep(LETTERS[1:20],each=15)
stars <- rep(c("NS","***"),each=15,length.out=300)
emphasis <- (1:300) %% 8 == 0
before <- par(c("cex", "family", "xpd"))
single <- radial_labels(theta, keys, .73, ifelse(emphasis,6.3,5.2), face=ifelse(emphasis,4,3),
                        group=group, mark=stars, mark_pt=5.2, draw=FALSE)
stopifnot(max(abs(single$radius - .73)) < 1e-8, all(abs(single$tangent_pt) <= .18*6.3),
          identical(single$theta, theta), length(single$mark_theta) == 20)
# Italic descenders in these synthetic labels face different parts of the
# next word. Turn the sequence across the seam without changing its fit.
if (capabilities("cairo") && requireNamespace("pdftools", quietly=TRUE)) {
  lettering <- rep(c("Tpy13", "Mlx", "Tgj2", "Ibp", "Hta5"), 60)
  narrow <- radial_labels(theta, lettering, .73, 5.2, face=3L, draw=FALSE)
  swap <- c(3:300,1:2)
  moved <- radial_labels(theta[swap], lettering[swap], .73, 5.2, face=3L, draw=FALSE)
  stopifnot(isTRUE(all.equal(narrow$tangent_pt[swap], moved$tangent_pt, tolerance=.001)),
            all(is.finite(narrow$tangent_pt)), max(abs(narrow$tangent_pt)) < .8,
            any(abs(narrow$tangent_pt) > .01), max(abs(narrow$radius - .73)) < 1e-8)
}
fit <- radial_labels(theta, keys, .73, ifelse(emphasis,6.3,5.2), face=ifelse(emphasis,4,3), paired=TRUE,
                     col=ifelse(emphasis,"red","grey30"), group=group, mark=stars, mark_pt=5.2)
stopifnot(identical(fit$theta,theta), all(fit$radius >= .73 - 1e-7), diff(range(fit$radius)) > .01,
          !any(fit$overflow_pt > 0), length(fit$mark_theta) == 20, fit$outer < 1,
          identical(before,par(c("cex", "family", "xpd"))))
for (key in names(fit$mark_theta)) {
  d <- abs((theta[group == key] - fit$mark_theta[[key]] + 180) %% 360 - 180)
  stopifnot(min(d) < 1e-7)
}
ticks <- radial_labels(c(90,89.9,89,88.9), c("0","500","0","500"), .4, 4.5, paired=FALSE,
                       upright=FALSE, draw=FALSE)
stopifnot(all(ticks$radius[c(1,3)] != ticks$radius[c(2,4)]))
heading <- radial_labels(c(85,90), expression(italic(A)^"+", plain(B)), .6, 6, draw=FALSE)
stopifnot(heading$outer < .75)
heads <- list(parse_heading("High {Symbol}^+", 1L), "Direction", expression(italic(Marker)^"-"))
rendered <- radial_labels(c(80,90,100), heads, .4, 7, upright=FALSE)
stopifnot(all(rendered$end > .45))
bad <- function(...) inherits(try(radial_labels(..., draw=FALSE),silent=TRUE),"try-error")
stopifnot(bad(theta,keys,.7,5,group=group,mark=c("*", stars[-1])),
          bad(theta,keys,.7,5,group=rep(c("A","B"),150),mark=rep("*",300)),
          bad(c(1,2),keys,.7,5), bad(theta,keys,.7,NA_real_))
stopifnot(bad(theta,keys,.7,5,group=group,mark=stars,mark_pt=c(5,rep(6,299))),
          bad(theta,keys,.7,5,group=group,mark=stars,mark_col=c("black","red")))
tiny <- function(...) radial_labels(c(170,165,30,25), paste0("N",1:4), .65, 5,
                                    group=c("a","a","b","b"), mark=c("*","*","NS","NS"),
                                    draw=FALSE, ...)
one <- tiny(mark_pt=c(b=9,a=6), mark_face=c(b=1L,a=2L), mark_col=c(a="red",b="black"))
two <- tiny(mark_pt=c(6,6,9,9), mark_face=c(2L,2L,1L,1L), mark_col=c("red","red","black","black"))
stopifnot(identical(one,two), one$outer > tiny(mark_pt=6)$outer)
dev.off()
"""
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(["Rscript", "--vanilla", "-"], input=text, cwd=tmp,
                                    capture_output=True, encoding="utf8", timeout=35)
            self.assertEqual(result.returncode, 0, result.stderr[:1000])
            if importlib.util.find_spec("pymupdf"):
                import pymupdf
                from tools.pdf_text_audit import audit_pdf_text_collisions
                pdf = Path(tmp) / "radial.pdf"
                with pymupdf.open(pdf) as doc:
                    text = doc[0].get_text()
                    for title in ("Symbol", "Direction", "Marker"):
                        self.assertIn(title, text)
                check = audit_pdf_text_collisions(pdf)
                self.assertGreaterEqual(check["total_labels"], 323)
                self.assertEqual((check["collision_count"], check["clipped_count"]), (0, 0))
                self.assertEqual(check["radial_capacity"]["ink"]["contact_count"], 0)

    @unittest.skipUnless(shutil.which("Rscript"), "Rscript unavailable")
    def test_circlize_label_row_uses_cell_centres_and_physical_page_angles(self):
        text = radial_label_source(SOURCE.parents[1]) + """
if (!requireNamespace("circlize", quietly=TRUE)) quit(status=77)
draw <- function(device, projected) {
  path <- paste0(device, projected, ".pdf")
  if (device == "cairo") cairo_pdf(path, width=7.4, height=7.4) else pdf(path, width=7.4, height=7.4)
  on.exit(dev.off())
  par(mar=rep(0,4), xaxs="i", yaxs="i")
  keys <- sprintf("id%02d",1:36)
  left <- seq_along(keys) - 30
  lim <- cbind(left, left + rep(2:5,9))
  circlize::circos.clear()
  on.exit(circlize::circos.clear(), add=TRUE, after=FALSE)
  circlize::circos.par(start.degree=104, gap.degree=.8, canvas.xlim=c(-1.1,1.2),
                       canvas.ylim=c(-1.2,1.1), cell.padding=rep(0,4))
  circlize::circos.initialize(factors=keys, xlim=lim)
  circlize::circos.track(ylim=c(-1,1), track.height=.25, bg.border=NA)
  if (projected) par(usr=par("usr") * c(1,1,1.14,1.14))
  state <- par(c("usr","family","xpd","cex"))
  scale <- par("pin") * 72 / c(diff(state$usr[1:2]),diff(state$usr[3:4]))
  index <- c(9:36,1:8)
  key <- keys[index]
  names <- paste0("Word",index)
  expected <- vapply(index, function(i) {
    circlize::circlize(mean(lim[i,]),0,sector.index=keys[i],track.index=1L)[1,]
  },numeric(2))
  deg <- expected[1,] * pi/180
  angle <- atan2(sin(deg)*scale[2],cos(deg)*scale[1]) * 180/pi
  z <- circos_label_row(key,names,1,0,5,face=rep(1:2,18),col=rep(c("blue","black"),18))
  natural <- circos_label_row(key,names,1,0,5,face=rep(1:2,18),draw=FALSE,tracking_em=0)
  advance <- if (device == "cairo") .15 else 0
  delta <- (z$end-natural$end)*z$pt_per_unit
  stopifnot(max(abs(delta-advance*(nchar(names)-1))) < 1e-6)
  special <- rep(c("23", "two words", "X"),12)
  unchanged <- circos_label_row(key,special,1,0,5,draw=FALSE,tracking_em=0)
  automatic <- circos_label_row(key,special,1,0,5,draw=FALSE)
  stopifnot(identical(unchanged$end,automatic$end))
  stopifnot(identical(z$sectors,key), max(abs(z$theta-expected[1,]))<1e-6,
            max(abs(z$radius-expected[2,]))<1e-7,
            max(abs((z$page_theta-angle+180)%%360-180))<1e-6,
            !any(z$overflow_pt>0), identical(state,par(c("usr","family","xpd","cex"))))
  if (projected) {
    stopifnot(diff(range(z$pt_per_unit))>1,
              inherits(try(radial_labels(z$theta,names,.8,5,draw=FALSE),silent=TRUE),"try-error"),
              inherits(try(radial_labels(z$theta,names,.8,5,paired=TRUE,projected=TRUE,
                                         draw=FALSE),silent=TRUE),"try-error"))
  }
  bad <- function(...) inherits(try(circos_label_row(...,draw=FALSE),silent=TRUE),"try-error")
  stopifnot(bad(key,names[-1],1,0,5),bad(c(key[-1],key[2]),names,1,0,5),
            bad(key,names,2,0,5),bad("unlisted","X",1,0,5),bad(key,names,1,c(0,1),5),
            bad(key,names,1,0,NaN),bad(key,names,1,0,5,space_pt=-1),
            bad(key,names,1,0,5,tracking_em=-.01),bad(key,names,1,0,5,tracking_em=NaN))
}
draw("pdf",FALSE)
draw("pdf",TRUE)
if (capabilities("cairo")) {
  draw("cairo",FALSE)
  draw("cairo",TRUE)
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            run = subprocess.run(["Rscript", "--vanilla", "-"], input=text, cwd=tmp,
                                 capture_output=True, encoding="utf8", timeout=35)
            if run.returncode == 77:
                self.skipTest("circlize unavailable")
            self.assertEqual(run.returncode, 0, run.stderr[:900])
            if importlib.util.find_spec("pymupdf"):
                import pymupdf
                from tools.pdf_text_audit import audit_pdf_text_collisions
                for path in Path(tmp).glob("*.pdf"):
                    with pymupdf.open(path) as doc:
                        names = sorted(doc[0].get_text().split())
                        self.assertEqual(names, sorted("Word" + str(i) for i in range(1, 37)))
                    audit = audit_pdf_text_collisions(path)
                    self.assertEqual((audit["collision_count"], audit["clipped_count"]), (0, 0))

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
