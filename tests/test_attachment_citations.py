import copy
import json
from pathlib import Path
import tempfile
import unittest

from agent.source_recovery import SourceRecovery
from tools.literature_resolver import _parse_epmc_xml


DOI = "10.1234/coast"
INDEX = "https://www.ebi.ac.uk/biostudies/api/v1/studies/S-EPMC567"
FILES = "https://www.ebi.ac.uk/biostudies/files/S-EPMC567/"
FTP = "https://ftp.ebi.ac.uk/pub/databases/biostudies/S-EPMC/one/S-EPMC567/Files/"
XML = """<article xmlns="urn:example" xmlns:xlink="http://www.w3.org/1999/xlink">
<front><article-meta><article-id pub-id-type="doi">10.1234/coast</article-id>
<article-id pub-id-type="pmcid">PMC567</article-id>
<article-id pub-id-type="pmcid-ver">PMC567.1</article-id></article-meta></front>
<body><p>Rates in WQ23 estuary station transects (<xref ref-type="fig" rid="F1">Fig. 1d</xref>).
See <xref ref-type="supplementary-material" rid="T2">Table S2</xref> for station values.</p>
<p>WQ23 estuary station transects in <xref ref-type="fig" rid="F6">Extended Data Fig. 1d</xref>,
<xref ref-type="supplementary-material" rid="T3">Table S3</xref>.</p>
<p>Unrelated summary results were shown for control samples in <xref rid="T4">Table S4</xref>.</p>
<fig id="F1"><label>Fig. 1</label><caption><p><bold>d</bold>, WQ23 estuary station transects.</p></caption></fig>
<fig id="F6"><label>Extended Data Fig. 1</label><caption><p><bold>c</bold>, WQ23 estuary station transects
(<xref rid="T1">Table S1</xref>). <bold>d</bold>, WQ23 estuary station transects summarized as quantiles.</p></caption></fig>
<fig id="S1"><label>Fig. S1</label><caption><p><bold>c</bold>, Station map.
<bold>d</bold>, Lagoon timeline (<xref rid="T4">Table S4</xref>).</p></caption></fig></body>
<back><supplementary-material id="T1"><media xlink:href="rates.tsv"/></supplementary-material>
<supplementary-material id="T2"><media xlink:href="site list.xlsx"/></supplementary-material>
<supplementary-material id="T3"><media xlink:href="summary.csv"/></supplementary-material>
<supplementary-material id="T4" xlink:href="points.xls"/></back></article>"""
FIG = "Extended Data Figure 1c"


def parse(xml=XML, label=FIG):
    data = _parse_epmc_xml(xml, label)
    return dict(data, pmcid="PMC567", figure_id=label)


def listing():
    return {"ok": True, "source_url": INDEX, "biostudies_accession": "S-EPMC567", "pmcid": "PMC567",
            "source_article_doi": DOI, "supplementary_files": [{
                "href": FILES + "site%20list.xlsx", "label": "site list.xlsx", "source_url": INDEX,
                "discovery_method": "biostudies_study_file", "matches_figure": False}]}


def observe(state, result):
    if "table_citations" in result:
        state.observe("extract_paper_sources", {"figure_id": result["figure_id"]}, json.dumps(result))
    else:
        state.observe("fetch_url", {"url": result.get("source_url")}, json.dumps(result))


class AttachmentCitationsTests(unittest.TestCase):
    def test_distinguish_siblings_figure_families_and_the_upstream_table(self):
        def labels(label):
            return [(row["xref"], row["basis"]) for row in parse(label=label).get("table_citations", [])]
        self.assertEqual(labels(FIG), [("T1", "panel_citation"), ("T2", "shared_terms")])
        self.assertEqual(labels("EDFig1d"), [("T3", "panel_citation"), ("T2", "shared_terms")])
        self.assertEqual(labels("Fig. 1d")[0], ("T2", "panel_citation"))
        self.assertEqual(labels("Fig. S1d"), [("T4", "panel_citation")])
        self.assertFalse(labels("Fig. S1c"))
        self.assertFalse(labels("Fig. 21c"))
        self.assertFalse(labels(""))
        parsed = parse()
        self.assertFalse(any(row["matches_figure"] for row in parsed["supplementary_files"]))
        self.assertNotIn("quantiles", parsed["table_citations"][0]["context"])
        self.assertTrue(all("url" not in row for row in parsed["table_citations"]))

    def test_nonlocal_ambiguous_and_untrusted_references_are_excluded(self):
        def no_upstream(xml):
            self.assertNotIn("T2", [c["xref"] for c in parse(xml).get("table_citations", [])])
        for part in ["../bad.xlsx", "link/other.csv", "link\\b.tsv", "site%20list.xlsx", "readme.pdf",
                     "https://example.org/sample.xls", "rates.tsv", "RaTeS.tsv"]:
            no_upstream(XML.replace("site list.xlsx", part))
        for tag in ["sub-article", "ref-list", "response", "fig", "table-wrap"]:
            no_upstream(XML.replace("<body>", "<body><"+tag+">", 1).replace("</p>", "</p></"+tag+">", 1))
        no_upstream(XML.replace("</back>", '<p id="T2">duplicate</p></back>'))
        no_upstream(XML.replace('href="site list.xlsx"/>','href="site list.xlsx"/><media href="two.xls"/>'))
        no_upstream(XML.replace("for station values", "of a previous publication"))
        no_upstream(XML.replace('ref-type="supplementary-material" rid="T2"', 'ref-type="bibr" rid="T2"'))
        no_upstream(XML.replace('rid="T2"', 'rid="T2 T3"'))
        no_upstream(XML.replace("</body>", '<fig id="F7"><label>Extended Data Fig. 1</label></fig></body>'))

    def test_match_catalogue_in_either_order_then_skip_received_aliases(self):
        location = {"ok": True, "source_url": INDEX+"/info", "biostudies_accession": "S-EPMC567",
                    "biostudies_file_directory": FTP}
        with tempfile.TemporaryDirectory() as tmp:
            for records in [(parse(), listing(), location), (location, listing(), parse())]:
                state = SourceRecovery(paper_query=DOI, figure_id=FIG)
                for entry in records:
                    observe(state, entry)
                work = Path(tmp)
                message = state.hint(work, False, "BLOCKER: MISSING_EVIDENCE")
                self.assertIn("同一比较的全量结果", message)
                self.assertIn(FTP+"site%20list.xlsx", message)
                self.assertNotIn("summary.csv", message)
                self.assertFalse(state.hint(work, False, "BLOCKER: PANEL_MISMATCH"))
                state.observe("download_to_job", {"url": FILES+"site%20list.xlsx"}, '{"ok": true}')
                self.assertNotIn("site list.xlsx", state.hint(work, False))
                self.assertIn("rates.tsv", state.hint(work, False))

    def test_mismatched_catalogue_never_creates_a_url(self):
        def candidates(index, doc=None):
            state = SourceRecovery(paper_query=DOI, figure_id=FIG)
            observe(state, doc or parse())
            observe(state, index)
            return state.cited_tables.outstanding(state.tried)
        index = listing()
        self.assertIn(FILES+"site%20list.xlsx", str(candidates(index)))
        for updates in ({"source_url": INDEX+"/fake"}, {"source_article_doi": "10.1234/other"},
                        {"pmcid": "PMC456"}, {"source_article_version": "2"}, {"ok": False},
                        {"biostudies_accession": "S-EPMC456"}):
            self.assertNotIn("url", str(candidates({**index, **updates})))
        for key, value in (("href", FILES+"wrong.xlsx"), ("source_url", INDEX+"/fake"),
                           ("discovery_method", "unverified"), ("label", "site list.XLSX")):
            bad = copy.deepcopy(index)
            bad["supplementary_files"][0][key] = value
            self.assertNotIn("url", str(candidates(bad)))
        self.assertNotIn("url", str(candidates(dict(index, supplementary_files=index["supplementary_files"]*2))))
        for new in ({"source_article_doi": "10.1234/other"}, {"pmcid": "PMC890"},
                    {"source_article_version": "2"}, {"figure_id": "Fig. 1c"}, {"table_citation_scope": {}}):
            self.assertFalse(candidates(index, dict(parse(), **new)))
        self.assertFalse(candidates(index, parse(XML.replace("PMC567.1", "PMC234.2"))))
        revised = parse(XML.replace("PMC567.1", "PMC567.2"))
        self.assertNotIn("url", str(candidates(index, revised)))
        self.assertIn(FILES+"site%20list.xlsx", str(candidates(dict(index, source_article_version="2"), revised)))

    def test_follow_same_article_only_with_no_speculative_directory(self):
        state = SourceRecovery(paper_query=DOI, figure_id=FIG)
        observe(state, parse())
        observe(state, {"ok": True, "source_url": INDEX+"/info", "biostudies_accession": "S-EPMC567",
                        "biostudies_file_directory": FTP.replace("/one/", "/../")})
        observe(state, listing())
        state.observe("download_to_job", {"url": FILES.replace("www.ebi.ac.uk", "example.org")+"site%20list.xlsx"},
                      '{"ok":true}')
        rows = state.cited_tables.outstanding(state.tried)
        self.assertEqual(rows[1]["url"], FILES+"site%20list.xlsx")
        state.observe("download_to_job", {"url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC567/bin/site%20list.xlsx"},
                      '{"ok":true}')
        self.assertEqual([r["name"] for r in state.cited_tables.outstanding(state.tried)], ["rates.tsv"])

    def test_ambiguous_captions_still_allow_unambiguous_body_links(self):
        xml = XML.replace("<bold>d</bold>, WQ23", "<bold>d</bold>, Signal. <bold>d</bold>, WQ23")
        data = parse(xml, "Extended Data Fig. 1d")
        self.assertEqual([(r["xref"], r["basis"]) for r in data["table_citations"]], [("T3", "panel_citation")])

    def test_standalone_source_data_link_belongs_to_the_figure_not_its_last_panel(self):
        for ref_type in ("media", "supplementary-material"):
            para = '<p><xref rid="U" ref-type="'+ref_type+'">Source data</xref></p>'
            file = '<media xlink:href="data.xlsx"><caption><p>Source Data Figs. 1–5</p></caption></media>'
            entry = '<supplementary-material id="U">'+file+'</supplementary-material>'
            xml = XML.replace("as quantiles.</p>", "as quantiles.</p>"+para).replace("</back>", entry+"</back>")
            for panel in (FIG, "Extended Data Fig. 1d", "EDFig1"):
                for duplicate in ("", entry.replace('id="U"', 'id="extra"')):
                    doc = parse(xml.replace("</back>", duplicate+"</back>"), panel)
                    refs = [z for z in doc["table_citations"] if z["name"] == "data.xlsx"]
                    self.assertEqual([x["basis"] for x in refs], ["figure_citation"])
                    state = SourceRecovery(paper_query=DOI, figure_id=panel)
                    observe(state, doc)
                    self.assertIn("figure_citation", str(state.cited_tables.outstanding(state.tried)))
            conflict = entry.replace('id="U"', 'id="extra"').replace("1–5", "7")
            self.assertNotIn("data.xlsx", str(parse(xml.replace("</back>", conflict+"</back>"))["table_citations"]))
            self.assertNotIn("data.xlsx", str(parse(xml, "Fig. 1d")["table_citations"]))

    def test_same_number_in_a_publisher_zip_is_a_lead_not_an_alias(self):
        source = "https://static-content.springer.com/esm/art%3A10.1234%2Fcoast/MediaObjects/tables.zip"
        name = "Data/Supplementary Information Table S2.xlsx"
        args = {"url": source, "rel_path": "trial/_work/tables.zip"}
        receipt = {"ok": True, "workbook_count": 1, "workbook_members": [name],
                   "workbook_names_truncated": False, "sha256": "e"*64}

        def check(data=receipt, url=source):
            state = SourceRecovery(paper_query=DOI, figure_id=FIG)
            state.observe("download_to_job", dict(args, url=url), json.dumps(data))
            observe(state, parse())
            observe(state, listing())
            rows = state.cited_tables.outstanding(state.tried)
            candidate, = [item for item in rows if item["name"] == "site list.xlsx"]
            self.assertEqual(candidate["url"], FILES+"site%20list.xlsx")
            self.assertEqual(candidate["basis"], "shared_terms")
            self.assertNotIn("possible_zip_member", next(r for r in rows if r["name"] == "rates.tsv"))
            return candidate.get("possible_zip_member")

        self.assertEqual(check(), {"file_path": args["rel_path"], "member": name})
        for url in [source.replace("coast", "other"), source.replace("springer.com", "springer.com.example.org")]:
            self.assertIsNone(check(url=url))
        for updates in [{"ok": False}, {"workbook_names_truncated": True}, {"sha256": None},
                        {"workbook_members": ["../Table S2.xlsx"]}, {"workbook_members": ["Table 2.xlsx"]},
                        {"workbook_members": [name, name], "workbook_count": 2},
                        {"workbook_members": [name, "Other/Table S2.xlsx"], "workbook_count": 2}]:
            self.assertIsNone(check({**receipt, **updates}))
