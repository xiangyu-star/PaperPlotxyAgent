"""Offline comparisons. Never call or evaluate code from the research checkout."""
import json
from pathlib import Path
import tempfile
import unittest

from agent.react_tool_agent import build_default_registry
from tools.plot_calls import _bound_row_sort, _factor_pivot_sort, _calls, compare_calls


class PlotCallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        skill = self.root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        self.work = self.root / "jobs/test/_work"
        self.repo = self.work / "repo"
        self.repo.mkdir(parents=True)
        self.registry = build_default_registry(self.root)
        self.registry.active_work = self.work

    def read(self, path, **args):
        return json.loads(self.registry.execute("read_local_file", {"file_path": str(path), **args}))

    def write(self, code, name="plot.R", **args):
        result = json.loads(self.registry.execute("write_job_file", {
            "rel_path": "test/package/" + name, "content": code, **args}))
        self.assertTrue(result.get("ok"), result)
        return result

    def test_opposite_candidate_filters_must_share_names_signs_and_the_colour_in_a_live_source(self):
        path = self.repo / "styles.R"
        check = self.registry.plot_calls.paired_exclusions
        source = (
            'if (z %in% candidates & !str_detect(phase, "negative")) { shade <- "firebrick" }\n'
            'else if (z %in% candidates & !str_detect(phase, "positive")) { shade <- "navy" }\n'
            'else { shade <- "grey" }\n'
            'circlize::circos.text(mean(pos), y, z, col = shade, font = face)\n')
        path.write_text(source)
        self.assertFalse(check(self.work))
        self.read(path)
        self.assertTrue(check(self.work))
        self.assertFalse(check(self.work.parent / "other"))
        path.write_text(source + "# modified outside the observed excerpt")
        self.assertFalse(check(self.work))
        for value in (source.replace("positive", "negative"), source.replace("phase", "other", 1),
                      source.replace(" %in% candidates", " %in% obsolete", 1),
                      source.replace("col = shade", "col = fixed"),
                      source.replace("else if", "if"), source.replace("!str_detect", "str_detect", 1),
                      source.replace("!str_detect", "other | !str_detect", 1),
                      "\n".join("# " + line for line in source.splitlines()), repr(source)):
            path.write_text(value)
            self.read(path)
            self.assertFalse(check(self.work), value)
        outside = self.work / "local.R"
        outside.write_text(source)
        self.read(outside)
        self.assertFalse(check(self.work))

    def test_advises_before_render_only_after_inspection_and_tracks_repairs(self):
        source = self.repo / "figure.R"
        source.write_text('chordDiagram(m, group=g, order=ord, link.visible=keep, col=rep("x", times=3))\n'
                          'circos.axis()\nhighlight.sector(a)\n')
        code = 'circlize::chordDiagram(m, order=z, col="blue")'
        self.assertNotIn("plot_call_check", self.write(code))
        hint = self.read(source)["plot_call_check"]
        self.assertEqual(hint["check_calls"], ["circos.axis", "highlight.sector"])
        self.assertEqual(hint["check_arguments"], {"chordDiagram": ["group", "link.visible"]})
        self.assertNotIn("plot_call_check", self.write(code, "main.R"))
        self.assertEqual(hint, self.write(code)["plot_call_check"])
        self.assertNotIn("plot_call_check", self.write(source.read_text(), replace_once=code))

    def test_ordered_sampling_option_requires_a_complete_loop_and_is_offered_once(self):
        source = self.repo / "sets.R"
        loop = ("sim <- replicate(draws, {\n"
                "  a <- sample(pool, nA, replace = FALSE)\n"
                "  b <- sample(pool, nB, replace = FALSE)\n"
                "  combine(a, b) |> group_by(id) |> pivot_wider(names_from = layer)\n"
                "}, simplify = FALSE)\n")
        source.write_text(loop)
        self.assertNotIn("sampling_review", self.read(source, end_line=4))
        hint = self.read(source)["sampling_review"]
        self.assertIn("# @plotxy-include signed-draws", hint)
        self.assertIn("逐次比较", hint)
        self.assertNotIn("sampling_review", self.read(source))
        source.write_text(loop + "print(summary(sim))\n")
        self.assertIn("sampling_review", self.read(source))
        for other in (self.work / "local.R", self.repo / "other.py"):
            other.write_text(loop)
            self.assertNotIn("sampling_review", self.read(other))

    def test_sampling_does_not_infer_a_null_from_unrelated_or_weighted_calls(self):
        from tools.plot_calls import _repeated_draws

        reshape = "group_by(x, id) |> pivot_wider(names_from = source)"
        calls = "sample(a,n)\nsample(b,m)"
        self.assertTrue(_repeated_draws(f"replicate(r, {{ {calls}\n {reshape} }})"))
        for code in (f"replicate(r, {{ {calls} }})\n{reshape}",
                     f"replicate(r, {{ sample(a,n)\n {reshape} }})\nsample(b,m)",
                     f"replicate(r, {{ {calls}\n # {reshape}\n }})",
                     f'replicate(r, {{ {calls}\n "{reshape}" }})',
                     f"replicate(r, {{ sample(a,n,prob=w)\n sample(b,m)\n {reshape} }})",
                     f"replicate(r, {{ sample(a,n)\n sample(b,m,replace=TRUE)\n {reshape} }})"):
            self.assertFalse(_repeated_draws(code), code)

    def test_group_levels_can_change_actual_order_even_with_identical_argument_names(self):
        source = self.repo / "grouped.R"
        call = "chordDiagram(d, order=keys, group=classes)"
        source.write_text("classes <- structure(factor(tag, unique(tag)), names=keys)\n" + call)
        code = '# factor(g, unique(g))\nnote <- "factor(x, unique(x))"\n' + call
        self.assertNotIn("sector_order_check", self.write(code))
        result = self.read(source)
        self.assertNotIn("plot_call_check", result)
        self.assertIn("get.all.sector.index()", result["sector_order_check"]["advice"])
        corrected = "classes <- factor(classes, levels=unique(classes))\n" + call
        self.assertNotIn("sector_order_check", self.write(corrected, replace_once=code))
        self.assertIn("sector_order_check", self.write(code, replace_once=corrected))
        source.write_text("# factor(tag, unique(tag))\n" + call)
        self.assertNotIn("sector_order_check", self.read(source))
        source.write_text("factor(tag, unique(other))\n" + call)
        self.assertNotIn("sector_order_check", self.read(source))

    def test_named_arguments_ignore_strings_nested_calls_comments_and_equality(self):
        source = '''# geom_violin(ignored=x)
ggplot(df, aes(x=x, y=y)) + geom_point() + facet_wrap(~ f)
a <- "geom_boxplot(args=x)"
chordDiagram(tab, group=g, flag = list(secret=z), x==1, link.visible=ok)'''
        calls = _calls(source, ".r")
        self.assertEqual(calls["ggplot"], set())
        self.assertEqual(calls["chordDiagram"], {"group", "flag", "link.visible"})
        self.assertNotIn("geom_boxplot", calls)
        self.assertNotIn("geom_violin", calls)
        self.assertEqual(compare_calls(calls, _calls("ggplot(x) + geom_point()", ".r"))["check_calls"],
                         ["facet_wrap"])

    def test_native_order_offer_requires_a_current_read_with_both_explicit_sort_arguments(self):
        path = self.repo / "chords.R"
        path.write_text("chordDiagram(m, link.sort=TRUE, a=list(link.decreasing=FALSE))\n"
                        "chordDiagram(edges, link.sort=flag, link.decreasing=direction)")
        check = self.registry.plot_calls.chord_order_check
        self.read(path, end_line=1)
        self.assertFalse(check(self.work))
        self.read(path, start_line=2)
        advisory = check(self.work)["order_check"]
        self.assertIn("native_chord_order", advisory["advice"])
        self.assertEqual(advisory["excerpt_start_line"], 2)
        self.assertNotIn("flag", str(advisory))
        evidence = dict(source_arcs_with_links=6, item_slots=20, declared_layout={"item_slots": 20},
                        unlinked_space={"trailing_only": 6})
        check_ends = self.registry.plot_calls.endpoint_advice
        facts = {"membership_coverage": {"endpoint_allocation": evidence}}
        self.assertIn("native_order", str(check_ends(self.work, facts)))
        self.assertFalse(check_ends(self.work, {}))
        evidence["source_arcs_in_supplied_order"] = 6
        self.assertFalse(check_ends(self.work, facts))
        self.assertFalse(check(self.root / "jobs/elsewhere/_work"))
        path.write_text("chordDiagram(m)")
        self.assertFalse(check(self.work))

    def test_character_sort_is_not_the_same_as_track_order(self):
        path = self.repo / "plot.R"
        source = ('x <- rbindlist(rows, idcol="study") %>%\n'
                  '    mutate(state=factor(state, levels)) %>%\n'
                  '    arrange(study, state)\n'
                  'chordDiagram(x,link.sort=TRUE,link.decreasing=TRUE)')
        path.write_text(source)
        check = self.registry.plot_calls.row_sort_check
        levels = ["South", "East", "North"]
        self.read(path, end_line=3)
        self.assertFalse(check(self.work, levels, [0, 1, 2]))
        self.read(path, start_line=4)
        note = check(self.work, levels, [0, 1, 2])["input_order_review"]
        self.assertEqual(note["arrange_line"], 3)
        self.assertEqual(note["character_sort_1based"], [2, 3, 1])
        self.assertNotIn("South", str(note))
        self.assertNotIn("study", str(note))
        for order in ([1, 2, 0], [2, 0, 2], [0, 1], None, [0, 1, True]):
            self.assertFalse(check(self.work, levels, order))
        self.assertFalse(check(self.work, ["甲", "乙", "丙"], [0, 1, 2]))
        self.assertFalse(check(self.root / "other", levels, [0, 1, 2]))
        path.write_text(source + "\n# changed")
        self.assertFalse(check(self.work, levels, [0, 1, 2]))

    def test_separate_factor_order_is_only_a_hint_for_a_matching_read_pipeline(self):
        line = "mutate(field = factor(field, banks)) %>%\n  arrange(field)"
        wide = " |> dplyr::mutate(rank=as.numeric(field)) |> select(id, rank) |> tidyr::pivot_wider(id)"
        self.assertEqual(_factor_pivot_sort(line + wide, 33), 34)
        for text in (line + "\nx |> pivot_wider(id)", line + " |> arrange(x)" + wide,
                     line.replace("arrange(field)", "arrange(key)") + wide,
                     line.replace("factor(field", "factor(other") + wide,
                     (line + wide).replace("select(id, rank)", "sample_n(42)"),
                     '"' + line + wide + '"', "# " + (line + wide).replace("\n", " ")):
            self.assertIsNone(_factor_pivot_sort(text, 1), text)
        path = self.repo / "plot.R"
        path.write_text('x <- rbindlist(rows, idcol="site") |> arrange(site)\n'
                        'chordDiagram(x,link.sort=TRUE,link.decreasing=TRUE)\n' + line + wide)
        history = self.registry.plot_calls
        self.read(path, end_line=2)
        self.assertNotIn("tie_check", history.chord_order_check(self.work)["order_check"])
        self.read(path, start_line=3)
        clue = history.row_sort_check(self.work, ["West", "East"], [0, 1])["input_order_review"]
        self.assertEqual(clue["factor_sort_before_pivot_line"], 4)
        self.assertIn("direction_then_source", clue["tie_check"])
        self.assertNotIn("banks", str(clue))
        path.write_text("chordDiagram(x)")
        self.assertFalse(history.chord_order_check(self.work))

    def test_unrelated_or_recoded_bind_does_not_establish_sort_order(self):
        binding = "rbindlist(groups, idcol='site')"
        self.assertEqual(_bound_row_sort(binding + " |> arrange(site)", 11), 11)
        self.assertEqual(_bound_row_sort(binding + " %>% dplyr::arrange(site, group)", 5), 5)
        for text in ("# " + binding + " |> arrange(site)", '"' + binding + ' |> arrange(site)"',
                     binding + " %>% mutate(site=factor(site)) %>% arrange(site)",
                     binding + " |> arrange(group, site)", binding + " |> arrange(desc(site))",
                     binding + "; other |> arrange(site)", binding + "\ny <- other |> arrange(site)",
                     binding + "\nother |> arrange(site)", binding + " |> f() |> arrange(site)",
                     binding + " |> mutate(x=f(y))\nother |> arrange(site)",
                     "rbindlist(groups, idcol=TRUE) |> arrange(site)"):
            self.assertIsNone(_bound_row_sort(text, 1), text)

    def test_emphasis_advice_requires_observed_mixed_style_and_a_live_guard_in_the_read_excerpt(self):
        path = self.repo / "plot.R"
        cond = 'if (x %in% candidates & !str_detect(signs, "private")) col <- 2'
        body = "chordDiagram(x)\ncircos.text(a, b, x)\n"
        check = self.registry.plot_calls.emphasis_advice
        counts = {"positive": 9}
        facts = {"membership_coverage": {"pdf_label_styles": {"checked_by_class": counts}}}
        path.write_text(body + cond)
        self.read(path)
        self.assertFalse(check(self.work, facts))
        counts["mixed"] = 2
        advice = check(self.work, facts)["emphasis_review"]
        self.assertEqual(advice["mixed_sign_emphasis"], 2)
        self.assertNotIn("private", str(advice))
        self.assertFalse(check(self.root / "other", facts))
        for code in (body + "# " + cond, body + "'" + cond + "'", body + "if (x %in% candidates) k <- 4",
                     body + "if (!any(x)) q <- 2", "chordDiagram(x)\n" + cond):
            path.write_text(code)
            self.read(path)
            self.assertFalse(check(self.work, facts))
        path.write_text(body + cond)
        self.read(path, end_line=2)
        self.assertFalse(check(self.work, facts))
        self.read(path)
        self.assertTrue(check(self.work, facts))
        path.write_text(body)
        self.assertFalse(check(self.work, facts))

    def test_python_no_execution_and_no_cross_family_or_stale_hints(self):
        source = self.repo / "panels.py"
        source.write_text('raise RuntimeError()\nax.scatter(x,y, alpha=.5, s=4)\nax.set_yscale("log")\n')
        self.read(source)
        self.assertNotIn("plot_call_check", self.write("ax.bar(x,y)", "plot.py"))
        self.assertNotIn("plot_call_check", self.write("ax.scatter(", "plot.py"))
        hint = self.write("ax.scatter(x,y,s=4)", "plot.py")["plot_call_check"]
        self.assertEqual(hint["check_arguments"], {"scatter": ["alpha"]})
        self.assertEqual(hint["check_calls"], ["set_yscale"])
        self.assertNotIn("plot_call_check", self.write("ggplot(x)", "plot.R"))
        source.write_text("pass")
        self.assertNotIn("plot_call_check", self.write("ax.scatter(x,y)", "plot.py"))

    def test_row_selection_order_is_separate_from_rendering_and_uses_only_seen_lines(self):
        author = self.repo / "analysis.R"
        author.write_text('unused <- "rowSums(fit)"\n# not evidence\n'
                          'fit <- libraryName::DESeq(obj)\n'
                          'selected <- rowSums(counts(fit)) >= threshold\n'
                          'fit <- fit[selected, ]\n')
        script = ('m <- m[rowSums(m) >= 6,,drop=FALSE]\n'
                  'v <- DESeqDataSetFromMatrix(countData=m, meta, formula)\n'
                  'out <- DESeq(v)\n')
        def write(text):
            result = json.loads(self.registry.execute("write_job_file", {
                "rel_path": "test/_work/rebuild.R", "content": text}))
            self.assertTrue(result["ok"])
            self.assertEqual((self.work / "rebuild.R").read_text(), text)
            return result.get("calculation_order_check")
        self.assertFalse(write(script))
        self.read(author, end_line=3)
        self.assertFalse(write(script))
        self.read(author, start_line=3)
        note = write(script)
        self.assertEqual(note["observed"], dict(method="DESeq", summary="rowSums", method_line=3,
                                                 filter_line=5, filter_order="after"))
        self.assertEqual(note["current"]["filter_order"], "before")
        self.assertEqual(note["current"]["filter_line"], 1)
        self.assertNotIn("threshold", str(note))
        self.assertNotIn("calculation_order_check", self.write(script))
        self.assertFalse(write("f <- DESeq(x)\nf <- f[rowSums(counts(f)) > 1,]\n"))
        author.write_text("no_longer_current <- TRUE\n")
        self.assertFalse(write(script))

    def test_row_order_tracks_inline_containers_without_guessing_transformed_inputs(self):
        author = self.repo / "analysis.R"
        author.write_text("fit <- DESeq(obj)\nmask <- rowSums(counts(fit)) >= minimum\nfit <- fit[mask, ]\n")
        self.read(author)
        def note(rhs):
            source = "d <- d[rowSums(d)>=10,,drop=FALSE]\nf <- " + rhs + "\n"
            return self.registry.plot_calls.method_order(self.work, self.work / "script.R", source)
        for call in ("DESeq(DESeqDataSetFromMatrix(d, meta, ~group))",
                     "pkg::DESeq(object = lib::DESeqDataSetFromMatrix(countData = d, meta, ~batch), quiet = TRUE)"):
            msg = note(call)["calculation_order_check"]
            self.assertEqual(msg["current"]["filter_order"], "before")
            self.assertEqual(msg["current"]["method_line"], 2)
            self.assertEqual(msg["observed"]["filter_order"], "after")
        for call in ("DESeq(f(d))", "DESeq(DESeqDataSetFromMatrix(other, meta, ~group))",
                     "DESeq(DESeqDataSetFromMatrix(d[keep,], meta, ~group))",
                     "DESeq(DESeqDataSetFromMatrix(d, meta, ~group) + delta)",
                     "DESeq(d) + adjust(d)", "DESeq(d) |> subset(ok)",
                     "DESeq(DESeqDataSetFromMatrix(d, meta, ~group)", "DESeq(counts = d * 2)"):
            with self.subTest(rhs=call):
                self.assertFalse(note(call))

    def test_order_evidence_tracks_sliced_constructor_and_same_line_statements(self):
        author = self.repo / "preprocess.R"
        author.write_text("res <- DESeq(input)\nres <- res[rowSums(counts(res)) >= min_n,]\n")
        self.read(author)
        def check(code):
            return self.registry.plot_calls.method_order(self.work, self.work / "local.R", code)
        call = "obj <- pkg::DESeqDataSetFromMatrix(countData=mat[rowSums(mat)>=6,,drop=FALSE], meta, ~group)"
        fit = "res <- lib::DESeq(obj); notes <- 'a; b' # ; res <- DESeq(other)"
        for sep, expected in [("\n", 3), ("; ", 2)]:
            msg = check("a <- 'v;w'\n" + call + sep + fit)["calculation_order_check"]
            self.assertEqual(msg["current"], dict(method="DESeq", summary="rowSums", method_line=expected,
                                                   filter_line=2, filter_order="before"))
            self.assertEqual(msg["observed"]["filter_order"], "after")
            self.assertNotIn("min_n", str(msg))
        for invalid in (call.replace("rowSums(mat)", "rowSums(other)"), call.replace("mat[", "other["),
                        call.replace("rowSums(mat)>=6", "keep"), call.replace(">=6", ">=6 & active"),
                        call.replace(",,drop=FALSE]", ",2]"), call.replace("mat[", "log(mat[").replace("],", "]),"),
                        call.replace("countData=", "unrelated="), call.replace("obj <-", "wrong <-"),
                        call.replace("mat[", "another, mat["), call + " + delta", call + "; obj <- transform(obj)",
                        call + "; second <- DESeq(x)", "f <- function(){ " + call + "; x <- obj }",
                        "x <- '" + call + "'", "# unused; " + call):
            with self.subTest(invalid=invalid):
                self.assertFalse(check(invalid + "\n" + fit))

    def test_row_filter_with_two_different_operation_families(self):
        from tools.row_selection import filter_order
        from tools.plot_calls import _R_TOKEN
        source = ("# private; x <- scale(data)\n"
                  "s <- as.matrix(x=d[rowMeans(d) > threshold,]); y <- scale(s)\n")
        self.assertEqual(filter_order(source, _R_TOKEN, 14),
                         dict(method="scale", summary="rowMeans", method_line=15,
                              filter_line=15, filter_order="before"))
        self.assertFalse(filter_order(source + "y <- y[rowMeans(y)>0,]\n", _R_TOKEN))
        self.assertFalse(filter_order(source + "v <- vst(mat)\n", _R_TOKEN))
        self.assertFalse(filter_order(source.replace("scale(s)", "scale(t(s))"), _R_TOKEN))
        self.assertFalse(filter_order(source.replace("x=d[", "x=d[,").replace("threshold,]", "threshold]"), _R_TOKEN))

    def test_row_order_requires_one_direct_chain_and_same_live_method(self):
        author = self.repo / "matrix.R"
        original = "sub <- x[rowMeans(x) > 2,]\nx <- scale(sub)\n"
        author.write_text(original)
        self.read(author)
        check = self.registry.plot_calls.method_order
        local = self.work / "run.R"
        def hint(code):
            return check(self.work, local, code)
        valid = "y <- scale(data)\nkeep <- rowMeans(y) > 0\ny <- y[keep,]\n"
        self.assertTrue(hint(valid))
        for text in (original, valid.replace("Means", "Sums"), valid.replace("rowMeans(y)", "rowMeans(x)"),
                     valid.replace("scale", "vst"), valid.replace("keep,]", "other,]"),
                     valid.replace("y[keep", "z[keep"), valid.replace("y[keep,]", "y[,keep]"),
                     valid.replace("keep <-", "unrelated <- 1\nkeep <-"), valid + "a <- scale(v)\n",
                     'x <- "' + valid + '"', "# " + valid, "if (test) " + valid,
                     "data <- data[rowMeans(data)>2,]\n" + valid):
            with self.subTest(text=text):
                self.assertFalse(hint(text))
        self.assertFalse(check(self.work, author, valid))
        self.assertFalse(check(self.work, self.work / "run.py", valid))
        self.assertFalse(check(self.root, local, valid))
        other = self.repo / "other.R"
        other.write_text(original)
        self.read(other)
        self.assertFalse(hint(valid))

    def test_matching_table_and_consumer_preserve_the_source_unit_before_ranking(self):
        author = self.repo / "counts.R"
        author.write_text('signals <- load_data("private-source") %>%\n'
                          '  subset(active) %>%\n'
                          '  dplyr::distinct(sample, category, .keep_all = TRUE)\n'
                          '# used for both the list and the background\n'
                          'top <- rank_rows(signals, cutoff = .2)\n')
        data = ('records <- distinct(other, category, .keep_all = TRUE)\n'
                'signals <- prepare(records)\n'
                '# signals <- unique(signals)\n'
                'note <- "signals <- distinct(signals, sample, category, .keep_all = TRUE)"\n'
                'chosen <- rank_rows(signals, cutoff = .2)\n')
        def check(code):
            result = json.loads(self.registry.execute("write_job_file", {
                "rel_path": "test/_work/prep.R", "content": code}))
            self.assertTrue(result["ok"])
            return result.get("row_key_check")
        self.assertFalse(check(data))
        self.read(author, end_line=3)
        self.assertFalse(check(data))
        self.read(author)
        self.read(author)
        hit = check(data)
        self.assertEqual(hit["observed"], dict(table="signals", keys=["sample", "category"],
                         source_lines=[1, 3], consumer="rank_rows", consumer_line=5))
        self.assertEqual(hit["current_line"], 5)
        self.assertNotIn("private-source", str(hit))
        self.assertNotIn("cutoff", str(hit))
        for change in ("signals <- dplyr::distinct(signals, sample, category, .keep_all=TRUE)",
                       "signals <- signals |> distinct(sample, category, .keep_all=TRUE)",
                       "signals <- signals[!duplicated(signals[c(1,2)]),]"):
            self.assertFalse(check(data.replace("chosen <-", change + "\nchosen <-")))
        self.assertTrue(check(data + "signals <- unique(signals)\n"))
        self.assertFalse(check(data.replace("rank_rows", "inspect_rows")))
        self.assertFalse(check(data.replace("signals", "other_data")))
        self.assertFalse(check(data.replace("rank_rows(signals", "rank_rows(transformed(signals)")))
        self.assertNotIn("row_key_check", self.write(data))
        author.write_text("x <- invisible(NULL)\n")
        self.assertFalse(check(data))

    def test_key_evidence_is_specific_to_one_unambiguous_live_source(self):
        from tools.row_selection import distinct_steps
        from tools.plot_calls import _R_TOKEN
        direct = "tbl <- distinct(tbl, batch, id, .keep_all = TRUE)\nres <- select_rows(tbl)\n"
        native = ("tbl <- read_data() |>\n  dplyr::distinct(batch,\n"
                  "    id, .keep_all = TRUE)\nres <- select_rows(tbl)\n")
        for code in (direct, native):
            self.assertEqual(distinct_steps(code, _R_TOKEN, 12)[0]["keys"], ["batch", "id"])
        for code in (direct.replace("TRUE", "FALSE"), direct.replace("batch, id", "everything()"),
                     direct.replace("distinct(tbl", "distinct(another"), native.replace("read_data()", "group_by(x)"),
                     native.replace("res <-", "tbl <- fresh()\nres <-"), "# "+direct, '"'+direct+'"'):
            self.assertEqual(distinct_steps(code, _R_TOKEN), [])
        paths = [self.repo / name for name in ("one.R", "two.R")]
        for p in paths:
            p.write_text(direct)
            self.read(p)
        review = self.registry.plot_calls.method_order
        check = "tbl <- raw_data()\nres <- select_rows(tbl)\n"
        self.assertFalse(review(self.work, self.work / "local.R", check))
        paths[1].unlink()
        self.assertTrue(review(self.work, self.work / "local.R", check))
        self.assertFalse(review(self.work, self.work / "local.py", check))
        self.assertFalse(review(self.work, paths[0], check))
        self.assertFalse(review(self.work, self.work / "visual_audit/trial.R", check))

    def test_only_reads_the_requested_excerpt_of_the_current_checkout(self):
        other = self.root / "jobs/elsewhere/_work/repo"
        other.mkdir(parents=True)
        for folder in (other, self.work, self.repo):
            path = folder / "old.R"
            path.write_text("ggplot(df)\ngeom_violin()\n")
            self.read(path, end_line=1 if folder == self.repo else 2)
        self.assertNotIn("plot_call_check", self.write("ggplot(df)"))
        self.assertIn("plot_call_check", self.read(self.repo / "old.R"))
        self.registry.active_work = other.parent
        result = json.loads(self.registry.execute("write_job_file", {
            "rel_path": "elsewhere/package/plot.R", "content": "ggplot(df)"}))
        self.assertTrue(result["ok"])
        self.assertNotIn("plot_call_check", result)
