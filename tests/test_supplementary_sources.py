"""Offline tests of the public article resource routes used by ReAct."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.parse import quote

from agent.react_tool_agent import build_default_registry
from tools.literature_resolver import (
    extract_paper_sources, fetch_url, resolve_paper_metadata, search_preprint_and_oa,
)


PII = "S123456782601234X"
CELL_PII = "S1234-5678(26)01234-X"
CELL_ARTICLE = f"https://www.cell.com/example-journal/fulltext/{CELL_PII}"
CELL_INDEX = f"https://www.cell.com/example-journal/supplemental/{CELL_PII}"
PUBLISHER_FILE = f"https://ars.els-cdn.com/content/image/1-s2.0-{PII}-mmc6.xlsx"


def response(url, text, content_type="text/html", status=200):
    mock = Mock(status_code=status, url=url, encoding="utf-8", text=text, content=text.encode("utf-8"))
    mock.headers = {"Content-Type": content_type}
    mock.iter_content.side_effect = lambda size: iter([mock.content])
    client = Mock()
    client.__enter__ = Mock(return_value=mock)
    client.__exit__ = Mock()
    return client


class SupplementarySourcesTests(unittest.TestCase):
    def test_failed_pmc_download_rechecks_same_publication_and_exact_attachment_once(self):
        import hashlib
        import io
        import zipfile
        from contextlib import nullcontext
        from tools.literature_resolver import listed_pmc_attachment
        pmc, doi, filename = "PMC70983", "10.1234/ABC", "Table 2.xlsx"
        source = "https://pmc.ncbi.nlm.nih.gov/articles/instance/70983/bin/Table%202.xlsx"
        index = "https://www.ebi.ac.uk/biostudies/api/v1/studies/S-EPMC70983"
        url = "https://www.ebi.ac.uk/biostudies/files/S-EPMC70983/Table%202.xlsx"
        item = dict(href=url, label=filename, discovery_method="biostudies_study_file", source_url=index)
        public = dict(ok=True, pmcid=pmc, biostudies_accession="S-E"+pmc, source_article_doi=doi.lower(),
                      supplementary_files=[item])
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            work = root / "jobs/test/_work"
            (work / "paper").mkdir(parents=True)
            path = work / "paper/read.xml"
            path.write_text('<article><front><article-meta><article-id pub-id-type="pmcid">PMC70983'
                            '</article-id></article-meta></front></article>')
            evidence = dict(pmcid=pmc, source_article_doi=doi,
                            saved_xml=dict(file_path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest()),
                            supplementary_files=[dict(href=filename, discovery_method="xml_supplement")])
            skill = root / ".agents/skills/paper-figure-reproduction-backend"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").touch()
            reg = build_default_registry(root)
            reg.active_work = work
            reg._paper_evidence[("case",)] = evidence
            def request(index_row, body, *, first=403):
                def context(href, status, payload):
                    stream = Mock(status_code=status, url=href, headers={})
                    stream.iter_content.return_value = [payload]
                    return nullcontext(stream)
                with patch("requests.get", side_effect=[context(source, first, b"unavailable"),
                                                       context(url, 200, body)]) as http, \
                        patch("agent.react_tool_agent.fetch_url", return_value=index_row) as metadata:
                    result = json.loads(reg.execute("download_to_job", dict(
                        url=source, rel_path="test/_work/paper/local.xlsx", max_mb=3)))
                    return result, http, metadata
            dest = work / "paper/local.xlsx"
            dest.write_bytes(b"existing")
            for mismatch in (dict(source_article_doi="10.1234/other"), dict(pmcid="PMC123"),
                             dict(biostudies_accession="S-EPMC1980"), dict(supplementary_files=[]),
                             dict(supplementary_files=[dict(item, href="https://other.test/table.xlsx")]),
                             dict(supplementary_files=[dict(item, label="other.xlsx")])):
                result, http, _ = request({**public, **mismatch}, b"ignored")
                self.assertFalse(result["ok"])
                self.assertEqual(http.call_count, 1)
                self.assertEqual(dest.read_bytes(), b"existing")
            result, http, metadata = request(public, b"not an xlsx file")
            self.assertFalse(result["ok"])
            self.assertEqual(http.call_count, 2)
            self.assertEqual(dest.read_bytes(), b"existing")
            self.assertEqual([entry.args[0] for entry in metadata.call_args_list], [index, index + "/info"])
            location = "https://ftp.ebi.ac.uk/pub/databases/biostudies/S-EPMC/983/S-EPMC70983/Files/"
            for test, expected in ((location, location + "Table%202.xlsx"), (location.replace("70983", "1234"), url),
                                   (location.replace("ftp.ebi.ac.uk", "elsewhere.test"), url)):
                def lookup(link, **kwargs):
                    return public if link == index else dict(ok=True, biostudies_accession="S-EPMC70983",
                                                             biostudies_file_directory=test)
                self.assertEqual(listed_pmc_attachment(source, [evidence], work, lookup)["url"], expected)
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                for entry in ["[Content_Types].xml", "xl/workbook.xml"]:
                    zf.writestr(entry, "<example/>")
            result, http, _ = request(public, buf.getvalue(), first=200)
            self.assertTrue(result["ok"])
            self.assertEqual(result["url"], url)
            self.assertEqual(result["archive_match"]["doi"], doi.lower())
            self.assertEqual(dest.read_bytes(), buf.getvalue())
            self.assertEqual(http.call_args_list[-1].args[0], url)
            import requests
            listing = dict(ok=True, biostudies_accession="S-EPMC70983", biostudies_file_directory=location)
            denied = nullcontext(Mock(status_code=404, url=source))
            good = Mock(status_code=200, url=url, headers={})
            good.iter_content.return_value = [buf.getvalue()]
            eof = requests.ConnectionError("Connection reset by peer")
            with patch("agent.react_tool_agent.fetch_url", side_effect=[public, listing]), \
                    patch("agent.react_tool_agent.time.sleep"), \
                    patch("requests.get", side_effect=[denied, eof, eof, nullcontext(good)]) as http:
                result = json.loads(reg.execute("download_to_job", dict(
                    url=source, rel_path="test/_work/paper/local.xlsx", max_mb=3)))
                self.assertTrue(result["ok"], result)
                self.assertEqual([r.args[0] for r in http.call_args_list],
                                 [source, location + "Table%202.xlsx", location + "Table%202.xlsx", url])
                self.assertIn("interrupted_location", result["archive_match"])
            with patch("agent.react_tool_agent.fetch_url") as lookup:
                for link in (source+"?t=1", source.replace("70983", "888"), source.replace("Table", "Other"),
                             source.replace("Table", "%2FTable"), source.replace("https", "http")):
                    self.assertFalse(listed_pmc_attachment(link, [evidence], work, lookup))
                self.assertFalse(listed_pmc_attachment(source, [evidence], work.parent, lookup))
                path.write_text("replaced")
                self.assertFalse(listed_pmc_attachment(source, [evidence], work, lookup))
                lookup.assert_not_called()

    def test_known_article_page_exposes_a_named_software_query_after_the_visible_excerpt(self):
        url = "https://institution.test/research"
        article = "<article>" + "Observation. " * 65 + "We present SkyBand. SkyBand is available.</article>"
        with patch("tools.literature_resolver.requests.get", return_value=response(url, article)):
            found = fetch_url(url, max_chars=500, figure_id="Figure 5")
        self.assertNotIn("SkyBand", found["content"])
        self.assertEqual(found["repository_queries"], ["skyband in:name,description,readme"])

    def test_article_index_exposes_listed_files_and_article_pdf_in_react(self):
        paper = ('<meta name="citation_pdf_url" content="/files/article.pdf">'
                 '<article><h1>Paper</h1><figure><figcaption>Figure 4</figcaption></figure>'
                 '<p>' + 'Method. ' * 800 + '</p></article>')
        loose_files = "".join(f'<a href="/archive/sample{i}.xlsx">Example</a>' for i in range(45))
        listing = (loose_files +
                   f'<ul><li>Table S3. Related to Figures 2, 4, and S4'
                   f'<a href="{PUBLISHER_FILE}">Download</a></li></ul>'
                   '<a href="/archive/main.pdf">Read the paper PDF</a>')
        with TemporaryDirectory() as tmp, patch("tools.literature_resolver.requests.get", side_effect=[
            response(CELL_ARTICLE, paper), response(CELL_INDEX, listing),
        ]) as get:
            skill = Path(tmp) / ".agents/skills/paper-figure-reproduction-backend"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").touch()
            registry = build_default_registry(Path(tmp))
            result = json.loads(registry.execute("extract_paper_sources", {"url": CELL_ARTICLE, "figure_id": "Figure 4B"}))
        self.assertEqual([call.args[0] for call in get.call_args_list], [CELL_ARTICLE, CELL_INDEX])
        self.assertFalse(get.call_args_list[-1].kwargs["allow_redirects"])
        self.assertEqual(result["source_url"], CELL_ARTICLE)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["article_pdf_links"][0]["url"], "https://www.cell.com/files/article.pdf")
        self.assertEqual(result["supplementary_index_checks"][0]["access_status"], "html_ok")
        self.assertEqual(result["attachment_count"], 46)
        file = result["supplementary_files"][0]
        self.assertEqual(file["href"], PUBLISHER_FILE)
        self.assertTrue(file["matches_figure"])
        self.assertEqual(file["source_url"], CELL_INDEX)
        self.assertEqual(result["supplementary_candidates"][0], file)
        self.assertLess(list(result).index("supplementary_candidates"), list(result).index("content"))

    def test_denied_publisher_returns_index_route_without_retry_or_asset_guesses(self):
        with patch("tools.literature_resolver.requests.get",
                   return_value=response(CELL_ARTICLE, "Access denied", status=403)) as get:
            result = extract_paper_sources(url=CELL_ARTICLE, figure_id="Figure 4")
        self.assertEqual(get.call_count, 1)
        self.assertEqual(result["access_status"], "access_denied")
        self.assertEqual(result["supplementary_indexes"][0]["url"], CELL_INDEX)
        self.assertEqual(result["supplementary_indexes"][0]["status"], "candidate")
        self.assertNotIn("supplementary_files", result)
        self.assertNotIn("supplementary_index_checks", result)
        self.assertNotIn("mmc", str(result))

    def test_publisher_redirect_uses_the_listed_journal_and_pii_without_preference_token(self):
        resolver = f"https://linkinghub.elsevier.com/retrieve/pii/{PII}"
        destination = quote(f"https://cell.com/example-journal/retrieve/pii/{PII}?_returnURL=tracking", safe="")
        redirect = (
            '<title>Redirecting</title><meta http-equiv="refresh" '
            f'content="1; url=\'/retrieve/articleSelectPrefsTemp?Redirect={destination}&amp;key=opaque\'">'
        )
        listing = f'<article><a href="{PUBLISHER_FILE}">Table S3. Related to Figure 4</a></article>'
        with patch("tools.literature_resolver.requests.get", side_effect=[
            response(resolver, redirect), response(CELL_INDEX, listing),
        ]) as get:
            result = extract_paper_sources(url=resolver, figure_id="Figure 4B")
        self.assertEqual([call.args[0] for call in get.call_args_list], [resolver, CELL_INDEX])
        self.assertEqual(result["access_status"], "redirect_only")
        self.assertEqual(result["redirect_url"], f"https://cell.com/example-journal/retrieve/pii/{PII}")
        self.assertEqual(result["supplementary_candidates"][0]["href"], PUBLISHER_FILE)
        self.assertNotIn("opaque", str(result))

    def test_pii_metadata_opens_public_article_and_uses_attested_cdn_reference(self):
        metadata_url = f"https://api.elsevier.com/content/article/PII:{PII}"
        landing = f"https://www.sciencedirect.com/science/article/pii/{PII}"
        publisher_pdf = PUBLISHER_FILE.replace("mmc6.xlsx", "mmc3.pdf")
        unrelated = publisher_pdf.replace(PII, "S1234567826100000")
        xml = f'<full-text-retrieval-response><coredata><pii>{PII}</pii></coredata></full-text-retrieval-response>'
        page = f'<article>Paper</article><script>const resources = ["{publisher_pdf}", "{unrelated}"];</script>'
        with patch("tools.literature_resolver.requests.get", side_effect=[
            response(metadata_url, xml, "application/xml"), response(landing, page),
        ]) as get:
            result = extract_paper_sources(url=metadata_url)
        self.assertEqual([call.args[0] for call in get.call_args_list], [metadata_url, landing])
        self.assertEqual(result["access_status"], "metadata_only")
        self.assertEqual(result["supplementary_index_checks"][0]["kind"], "article_landing")
        self.assertEqual(result["article_identifiers"], {"pii": [PII]})
        self.assertEqual([item["href"] for item in result["supplementary_files"]], [publisher_pdf])
        self.assertEqual(result["supplementary_files"][0]["discovery_method"], "publisher_cdn_url_in_html")

    def test_coredata_prefers_matching_scidir_over_self_alias_and_other_articles(self):
        api = f"https://api.elsevier.com/content/article/PII:{PII}?httpAccept=text/xml"
        alias = f"https://api.elsevier.com/content/article/pii/{PII}"
        article = f"https://www.sciencedirect.com/science/article/pii/{PII}?via=publisher"
        unrelated = "S1234567826100000"
        foreign = article.replace(PII, unrelated)
        xml = f"""<full-text-retrieval-response xmlns:prism="urn:prism" xmlns:dc="urn:dc">
          <coredata>
            <prism:url>{alias}</prism:url><dc:identifier>PII:{PII}</dc:identifier>
            <eid>1-s2.0-{PII}</eid><pii>{CELL_PII}</pii><prism:doi>10.55555/synthetic</prism:doi>
            <openaccessArticle>true</openaccessArticle>
            <openaccessUserLicense>https://creativecommons.org/licenses/by/4.0/</openaccessUserLicense>
            <link rel="self" href="{alias}"/><link rel="scidir" href="{foreign}"/>
            <link rel="scidir" href="{article}"/>
          </coredata>
        </full-text-retrieval-response>"""
        listing = f'<article><a href="{PUBLISHER_FILE}">Table S5. Related to Figure 4</a></article>'
        with patch("tools.literature_resolver.requests.get", side_effect=[
            response(api, xml, "text/xml"), response(article, listing),
        ]) as get:
            found = extract_paper_sources(url=api, figure_id="Figure 4B")
        self.assertEqual([call.args[0] for call in get.call_args_list], [api, article])
        self.assertEqual(found["access_status"], "metadata_only")
        self.assertEqual(found["source_article_doi"], "10.55555/synthetic")
        self.assertTrue(found["is_open_access"])
        self.assertIn("licenses/by/4.0", found["open_access_license"])
        self.assertEqual(found["article_identifiers"], {"pii": [PII]})
        self.assertNotIn(unrelated, str(found["publisher_links"]))
        self.assertNotIn(alias, [item["url"] for item in found["publisher_links"]])
        self.assertEqual(found["supplementary_candidates"][0]["href"], PUBLISHER_FILE)

    def test_publisher_json_uses_declared_landing_before_inferred_index(self):
        api = f"https://api.elsevier.com/content/article/PII:{PII}"
        data = {"full-text-retrieval-response": {"coredata": {
            "prism:doi": "10.55555/paper", "dc:identifier": "PII:" + CELL_PII,
            "openaccessArticle": False, "link": [
                {"@rel": "self", "@href": api}, {"@rel": "scidir", "@href": CELL_ARTICLE}
            ]}}}
        with patch("tools.literature_resolver.requests.get", side_effect=[
            response(api, json.dumps(data), "application/json"),
            response(CELL_ARTICLE, "<article>Paper</article>"),
            response(CELL_INDEX, f'<a href="{PUBLISHER_FILE}">Table S4</a>'),
        ]) as get:
            found = extract_paper_sources(url=api)
        self.assertEqual([call.args[0] for call in get.call_args_list], [api, CELL_ARTICLE, CELL_INDEX])
        self.assertFalse(found["is_open_access"])
        self.assertEqual(found["source_article_doi"], "10.55555/paper")
        self.assertEqual(found["access_status"], "metadata_only")
        self.assertEqual(found["supplementary_files"][0]["href"], PUBLISHER_FILE)

    def test_cross_article_redirect_does_not_adopt_destination_resources(self):
        other = "S1234567826100000"
        landing = f"https://www.sciencedirect.com/science/article/pii/{other}"
        article = f'<a href="{PUBLISHER_FILE.replace(PII, other)}">Table S2</a>'
        with patch("tools.literature_resolver.requests.get", return_value=response(landing, article)) as get:
            found = extract_paper_sources(url=CELL_ARTICLE)
        get.assert_called_once()
        self.assertEqual(found["access_status"], "invalid_response")
        self.assertNotIn("supplementary_files", found)
        self.assertEqual(found["article_identifiers"], {"pii": [PII]})

    def test_article_pdf_locator_must_be_explicit_and_belong_to_the_article(self):
        cell_pdf = f"https://www.cell.com/example-journal/pdf/{CELL_PII}.pdf"
        show_pdf = f"https://www.cell.com/action/showPdf?pii={quote(CELL_PII)}"
        sd_pdf = f"https://www.sciencedirect.com/science/article/pii/{PII}/pdf"
        unrelated = "S1234567826100000"
        foreign = sd_pdf.replace(PII, unrelated)
        html = f"""<meta name="citation_pdf_url" content="{foreign}">
            <article><a href="{cell_pdf}">PDF</a><a href="{show_pdf}">View</a>
            <a href="{sd_pdf}">Read</a><a href="{foreign}">See also</a>
            <a href="{PUBLISHER_FILE.replace(PII, unrelated)}">Table S4</a>
            <a href="{CELL_INDEX.replace(CELL_PII, unrelated)}">Supplemental information</a>
            <a href="https://foreign.test/action/showPdf?pii={PII}">PDF</a></article>"""
        with patch("tools.literature_resolver.requests.get", return_value=response(CELL_ARTICLE, html)) as get:
            found = fetch_url(CELL_ARTICLE, figure_id="Figure 4B")
        get.assert_called_once()
        self.assertEqual([p["url"] for p in found["article_pdf_links"]], [cell_pdf, show_pdf, sd_pdf])
        self.assertEqual(found["supplementary_files"], [])
        self.assertEqual([p["url"] for p in found["supplementary_indexes"]], [CELL_INDEX])
        self.assertEqual(found["article_identifiers"], {"pii": [PII]})
        self.assertTrue(all(p["url"] not in (cell_pdf, show_pdf, sd_pdf) for p in found["publisher_links"]))

    def test_object_api_article_eid_is_metadata_and_does_not_imply_a_file(self):
        url = "https://api.elsevier.com/content/object/doi/10.55555/synthetic"
        for name in ("article-eid", "eid"):
            with self.subTest(name=name):
                xml = f"""<attachment-metadata-response><coredata><{name}>1-s2.0-{PII}</{name}>
                    <openaccess>0</openaccess></coredata></attachment-metadata-response>"""
                with patch("tools.literature_resolver.requests.get", return_value=response(url, xml, "application/xml")):
                    found = fetch_url(url)
                self.assertEqual(found["article_identifiers"], {"pii": [PII]})
                self.assertEqual(found["access_status"], "metadata_only")
                self.assertFalse(found["is_open_access"])
                self.assertNotIn("article_pdf_links", found)
                self.assertFalse(found["supplementary_files"])

    def test_reference_list_does_not_contribute_publisher_metadata_or_pdf(self):
        url = "https://journal.test/full.xml"
        xml = f"""<article><front><article-meta><article-id pub-id-type="doi">10.55555/first</article-id>
            </article-meta></front><body><p>Content</p></body>
            <back><ref-list><ref><article-id pub-id-type="pii">{PII}</article-id>
            <ext-link href="https://www.cell.com/example-journal/pdf/{CELL_PII}.pdf"/>
            <ext-link href="{PUBLISHER_FILE}"/></ref></ref-list></back></article>"""
        with patch("tools.literature_resolver.requests.get", return_value=response(url, xml, "application/xml")):
            found = fetch_url(url)
        self.assertNotIn("article_identifiers", found)
        self.assertNotIn("article_pdf_links", found)
        self.assertEqual(found["supplementary_files"], [])

    def test_jats_preserves_relative_attachment_and_paper_pdf_locators(self):
        xml = """<article xmlns="urn:jats" xmlns:xlink="http://www.w3.org/1999/xlink">
        <front><article-meta>
          <article-id pub-id-type="pii">S1234-5678(26)01234-X</article-id>
          <article-id pub-id-type="doi">10.12345/earlier-version</article-id>
          <self-uri content-type="pmc-pdf" xlink:href="article.pdf"/>
          <self-uri content-type="application/pdf" xlink:href="https://journal.test/article.pdf"/>
          <related-article related-article-type="published-article">
            <ext-link ext-link-type="pmid" xlink:href="1234">Published version</ext-link>
          </related-article>
        </article-meta></front>
        <body><fig><label>Figure 7</label></fig>
          <inline-supplementary-material>
            <label>Data S2. Related to Figure 7</label><ext-link xlink:href="mmc2.xlsx"/>
            <self-uri content-type="pdf" xlink:href="appendix.pdf"/>
          </inline-supplementary-material>
        </body></article>"""
        with patch("tools.literature_resolver._http_get",
                   return_value=Mock(status_code=200, text=xml, content=xml.encode())) as get:
            result = extract_paper_sources(pmcid="PMC987654321", figure_id="Figure 7A")
        get.assert_called_once()
        matching, = [item for item in result["supplementary_files"] if item["href"] == "mmc2.xlsx"]
        self.assertTrue(matching["matches_figure"])
        self.assertNotIn("url", matching)
        first_pdf, second_pdf = result["article_pdf_links"]
        self.assertEqual(first_pdf["href"], "article.pdf")
        self.assertNotIn("url", first_pdf)
        self.assertEqual(second_pdf["url"], "https://journal.test/article.pdf")
        self.assertEqual(result["source_article_doi"], "10.12345/earlier-version")
        self.assertEqual(result["related_articles"][0]["url"], "https://pubmed.ncbi.nlm.nih.gov/1234/")
        archive, catalogue = result["supplementary_indexes"]
        self.assertEqual(archive["url"], "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC987654321/supplementaryFiles")
        self.assertEqual(archive["kind"], "archive")
        self.assertEqual(catalogue["url"], "https://www.ebi.ac.uk/biostudies/api/v1/studies/S-EPMC987654321")
        self.assertEqual(catalogue["status"], "candidate")
        cloud, = result["article_archive_indexes"]
        self.assertIn("metadata%2FPMC987654321.", cloud["url"])

    def test_numeric_pubmed_lookup_is_exact_and_never_falls_back_to_a_title_search(self):
        rows = [{"source": "MED", "pmid": "77142", "title": "Unrelated"},
                {"source": "PMC", "pmid": "77143", "title": "Different collection"},
                {"source": "MED", "pmid": "77143", "title": "Exact", "hasSuppl": "Y", "pmcid": "PMC40123"}]
        for query in ("77143", "PMID: 77143", "pmid 77143"):
            with patch("tools.literature_resolver._http_get") as get:
                get.return_value.status_code = 200
                get.return_value.json.return_value = {"resultList": {"result": rows}}
                record = resolve_paper_metadata(query)["best_match"]
                get.assert_called_once()
                self.assertEqual(get.call_args.kwargs["params"]["query"], "EXT_ID:77143 AND SRC:MED")
                self.assertEqual(record["title"], "Exact")
                self.assertEqual(len(record["supplementary_indexes"]), 2)
        with patch("tools.literature_resolver._http_get") as get:
            get.return_value.status_code = 200
            get.return_value.json.return_value = {"resultList": {"result": rows[:2]}}
            self.assertFalse(resolve_paper_metadata("77143")["found"])
            get.assert_called_once()

    def test_pubmed_summary_recovers_exact_ids_after_empty_or_unavailable_index(self):
        import requests
        record = dict(uid="77143", title="A <i>signed</i> graph.", authors=[{"name": "A. Author"}],
                      pubdate="2024 Mar", fulljournalname="Example Journal",
                      articleids=[dict(idtype="pubmed", value="77143"), dict(idtype="doi", value="10.55555/map"),
                                  dict(idtype="pmc", value="PMC68990")])
        second = Mock(status_code=200)
        second.json.return_value = {"result": {"uids": ["77143"], "77143": record}}
        empty = Mock(status_code=200)
        empty.json.return_value = {"hitCount": 0, "resultList": {"result": []}}
        for first in (empty, Mock(status_code=503), requests.ReadTimeout("remote")):
            with patch("tools.literature_resolver._http_get", side_effect=[first, second]) as get:
                result = resolve_paper_metadata("PMID: 77143")
                self.assertEqual(result["source_api"], "pubmed_esummary")
                self.assertEqual(get.call_count, 2)
                self.assertEqual(get.call_args.kwargs["params"], {"db": "pubmed", "id": "77143", "retmode": "json"})
                item = result["best_match"]
                self.assertEqual((item["title"], item["year"], item["pmcid"], item["doi"]),
                                 ("A signed graph", "2024", "PMC68990", "10.55555/map"))
                self.assertNotIn("supplementary_indexes", item)

    def test_pubmed_summary_rejects_conflicts_and_ambiguous_ids(self):
        key = dict(idtype="pubmed", value="77143")
        good = dict(uid="77143", title="Publication", articleids=[key])
        for ids, row in [(["77143", "77142"], good), (["77143"], dict(good, uid="77142")),
                         (["77143"], dict(good, articleids=[])), (["77143"], dict(good, error="deleted")),
                         (["77143"], dict(good, title="<i> </i>.")), (["77143"], dict(good, title=None)),
                         (["77143"], dict(good, articleids=[key, dict(key, value="77142")])),
                         (["77143"], dict(good, articleids=[key, dict(idtype="doi", value="10.55555/a"),
                                                             dict(idtype="doi", value="10.55555/b")]))]:
            summary = Mock(status_code=200)
            summary.json.return_value = {"result": {"uids": ids, "77143": row}}
            with patch("tools.literature_resolver._http_get", side_effect=[Mock(status_code=503), summary]) as get:
                self.assertFalse(resolve_paper_metadata("77143")["found"])
                self.assertEqual(get.call_count, 2)

    def test_biostudies_file_records_are_bound_to_one_publication(self):
        url = "https://www.ebi.ac.uk/biostudies/api/v1/studies/S-EPMC40123"
        def read(payload, address=url):
            with patch("tools.literature_resolver.requests.get",
                       return_value=response(address, json.dumps(payload), "application/json")):
                return fetch_url(address)

        links = [{"url": value, "attributes": [{"name": "Type", "value": key}]}
                 for key, value in (("PMC", "PMC40123"), ("DOI", "10.55555/demo"))]
        files = [{"path": path, "type": "file"} for path in
                 ("Assay 1.xlsx", "../traversal.csv", "https://other.test/data.csv", "%2fsubdir.tsv", "x?key=0")]
        record = {"accno": "S-EPMC40123", "section": {"subsections": [{"type": "Publication", "links": [links]}],
                                                        "files": [files], "links": [{"url": "unrelated.tsv"}]}}
        result = read(record)
        self.assertEqual(result["source_article_doi"], "10.55555/demo")
        item, = result["supplementary_files"]
        self.assertEqual(item["href"], "https://www.ebi.ac.uk/biostudies/files/S-EPMC40123/Assay%201.xlsx")
        self.assertEqual(item["status"], "candidate")
        self.assertFalse(item["matches_figure"])
        self.assertEqual(result["supplementary_indexes"][0]["url"], url + "/info")
        self.assertNotIn("supplementary_files", read(record, url + "9"))
        self.assertNotIn("supplementary_files", read(record, url + "?key=example"))
        links[0]["url"] = "PMC40124"
        self.assertNotIn("supplementary_files", read(record))

    def test_public_file_directory_requires_the_listed_location_and_exact_accession(self):
        url = "https://www.ebi.ac.uk/biostudies/api/v1/studies/S-EPMC40123/info"
        rel = "S-EPMC/S-EPMCxxx123/S-EPMC40123"
        link = "https://ftp.ebi.ac.uk/pub/databases/biostudies/" + rel
        for change in ({}, {"isPublic": False}, {"relPath": rel + "0"}, {"httpLink": "https://other.test"},
                       {"relPath": "S-EPMC/../S-EPMC40123"}, {"isPublic": "true"}):
            payload = {"isPublic": True, "relPath": rel, "httpLink": link, **change}
            with patch("tools.literature_resolver.requests.get",
                       return_value=response(url, json.dumps(payload), "application/json")):
                result = fetch_url(url)
            self.assertEqual(result.get("biostudies_file_directory"), None if change else link + "/Files/")

    def test_official_pmc_archive_index_reports_only_listed_versions_and_pdf(self):
        bucket = "https://pmc-oa-opendata.s3.amazonaws.com/"
        index = bucket + "?list-type=2&prefix=metadata%2FPMC1234."
        metadata_url = bucket + "metadata/PMC1234.2.json"
        xml = """<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
          <Contents><Key>metadata/PMC1234.2.json</Key></Contents>
          <Contents><Key>metadata/PMC1235.1.json</Key></Contents>
        </ListBucketResult>"""
        metadata = {"pmcid": "PMC1234", "version": 2, "doi": "10.12345/earlier-version", "license_code": "CC BY",
                    "pdf_url": "s3://pmc-oa-opendata/PMC1234.2/PMC1234.2.pdf?md5=example",
                    "media_urls": ["s3://pmc-oa-opendata/PMC1234.2/table.xlsx",
                                   "s3://pmc-oa-opendata/PMC1235.1/different.xlsx"]}
        with patch("tools.literature_resolver.requests.get", side_effect=[
            response(index, xml, "application/xml"),
            response(metadata_url, json.dumps(metadata), "application/json"),
        ]) as get:
            found, = fetch_url(index)["article_archive_records"]
            record = fetch_url(found["url"])
        self.assertEqual([call.args[0] for call in get.call_args_list], [index, metadata_url])
        pdf, = record["article_pdf_links"]
        self.assertEqual(pdf["url"], bucket + "PMC1234.2/PMC1234.2.pdf?md5=example")
        self.assertEqual(record["article_archive_metadata"]["license"], "CC BY")
        self.assertEqual([entry["name"] for entry in record["repository_files"]], ["table.xlsx"])

    def test_relative_jats_pdf_resolves_one_matching_version_during_active_job(self):
        bucket = "https://pmc-oa-opendata.s3.amazonaws.com/"
        index = bucket + "?list-type=2&prefix=metadata%2FPMC1234."
        xml = """<article><front><article-meta>
          <article-id pub-id-type="doi">10.5555/paper</article-id><article-version>2</article-version>
          <self-uri content-type="pmc-pdf" href="paper.pdf"/>
          </article-meta></front><body><fig><label>Figure 5</label>
          <graphic href="fig5.jpg"/></fig></body></article>"""
        listing = ("<ListBucketResult><Key>metadata/PMC1234.3.json</Key>"
                   "<Key>metadata/PMC1234.2.json</Key></ListBucketResult>")
        for doi, accepted in [("10.5555/Paper", True), ("10.5555/other", False)]:
            record = {"pmcid": "PMC1234", "version": 2, "doi": doi,
                      "pdf_url": "s3://pmc-oa-opendata/PMC1234.2/paper.pdf",
                      "media_urls": ["s3://pmc-oa-opendata/PMC1234.2/fig5.jpg", "https://[", None]}
            with self.subTest(doi=doi), TemporaryDirectory() as tmp, patch(
                "tools.literature_resolver._http_get",
                return_value=Mock(status_code=200, text=xml, content=xml.encode()),
            ), patch("tools.literature_resolver.requests.get", side_effect=[
                response(index, listing, "application/xml"),
                response(bucket + "metadata/PMC1234.2.json", json.dumps(record), "binary/octet-stream"),
            ]) as get:
                result = extract_paper_sources(pmcid="1234", figure_id="Figure 5", evidence_dir=Path(tmp))
                self.assertTrue(Path(result["saved_xml"]["file_path"]).is_file())
                self.assertEqual([call.args[0] for call in get.call_args_list],
                                 [index, bucket + "metadata/PMC1234.2.json"])
                if accepted:
                    self.assertEqual(result["article_pdf_links"][0]["url"], bucket + "PMC1234.2/paper.pdf")
                    self.assertEqual(result["matched_figures"][0]["url"], bucket + "PMC1234.2/fig5.jpg")
                else:
                    self.assertNotIn("url", result["article_pdf_links"][0])
                    self.assertNotIn("url", result["matched_figures"][0])

    def test_archive_failure_preserves_accessible_xml(self):
        xml = """<article><front><article-meta><article-id pub-id-type="doi">10.5555/test</article-id>
          <self-uri content-type="pmc-pdf" href="paper.pdf"/></article-meta></front></article>"""
        with TemporaryDirectory() as tmp, patch("tools.literature_resolver._http_get",
                return_value=Mock(status_code=200, text=xml, content=xml.encode())), patch(
                "tools.literature_resolver.requests.get", side_effect=TimeoutError()):
            result = extract_paper_sources(pmcid="1234", evidence_dir=Path(tmp))
            self.assertEqual(result["access_status"], "open_access_xml")
            self.assertEqual(result["article_archive_checks"][0]["access_status"], "fetch_failed")
            self.assertIn("saved_xml", result)

    def test_fulltext_outage_recovers_versioned_binary_xml_and_pdf(self):
        bucket = "https://pmc-oa-opendata.s3.amazonaws.com/"
        index = bucket + "?list-type=2&prefix=metadata%2FPMC1234."
        listing = "<ListBucketResult><Key>metadata/PMC1234.2.json</Key></ListBucketResult>"
        record = {"pmcid": "PMC1234", "version": 2, "doi": "10.5555/paper",
                  "pdf_url": "s3://pmc-oa-opendata/PMC1234.2/paper.pdf",
                  "xml_url": "s3://pmc-oa-opendata/PMC1234.2/article.xml?md5=example",
                  "media_urls": ["s3://pmc-oa-opendata/PMC1234.2/fig5.jpg"]}
        xml = """<article><front><article-meta>
          <article-id pub-id-type="doi">10.5555/paper</article-id><article-version>2</article-version>
          <self-uri content-type="pmc-pdf" href="paper.pdf"/>
          </article-meta></front><body><fig><label>Figure 5</label>
          <graphic href="fig5.jpg"/></fig></body></article>"""
        with TemporaryDirectory() as tmp, patch("tools.literature_resolver._http_get", side_effect=TimeoutError()), \
                patch("tools.literature_resolver.requests.get", side_effect=[
                    response(index, listing, "application/xml"),
                    response(bucket + "metadata/PMC1234.2.json", json.dumps(record), "binary/octet-stream"),
                    response(bucket + "PMC1234.2/article.xml?md5=example", xml, "binary/octet-stream"),
                ]):
            result = extract_paper_sources(pmcid="1234", figure_id="Figure 5", evidence_dir=Path(tmp))
            self.assertEqual(result["access_status"], "open_access_xml")
            self.assertEqual(Path(result["saved_xml"]["file_path"]).read_text(), xml)
            self.assertEqual(result["matched_figures"][0]["url"], bucket + "PMC1234.2/fig5.jpg")
            self.assertIn(bucket + "PMC1234.2/paper.pdf", [p.get("url") for p in result["article_pdf_links"]])

    def test_structured_public_attachment_inventory_is_parsed_past_excerpt(self):
        url = "https://publisher.test/paper/resources.json"
        payload = {"abstract": "Text. " * 400, "supplementaryFiles": [
            {"name": "Table S4. Related to Figure 10", "download_url": "../data/mmc2.xls"},
            {"name": "Documentation", "url": "/manual.pdf"},
            {"name": "Identifier alone has no download link", "filename": "mmc1.xlsx"},
        ], "citation": {"supplementaryFiles": [{"url": "/about-another-article.xlsx"}]}}
        with patch("tools.literature_resolver.requests.get",
                   return_value=response(url, json.dumps(payload), "application/json")) as get:
            result = fetch_url(url, max_chars=500, figure_id="Figure 10b")
        get.assert_called_once()
        self.assertTrue(result["truncated"])
        self.assertNotIn("mmc2", result["content"])
        files = result["supplementary_files"]
        self.assertEqual([item["href"] for item in files],
                         ["https://publisher.test/data/mmc2.xls", "https://publisher.test/manual.pdf"])
        self.assertTrue(files[0]["matches_figure"])

    def test_public_repository_file_inventory_stays_distinct_from_publisher_attachments(self):
        index = "https://zenodo.org/api/records/123"
        url = index + "/files/declared.xlsx/content"
        payload = {"metadata": {"description": "A" * 700}, "files": [
            {"key": "declared.xlsx", "size": 278, "links": {"self": url}},
            {"key": "a filename alone", "size": 0},
        ]}
        with patch("tools.literature_resolver.requests.get",
                   return_value=response(index, json.dumps(payload), "application/json")) as get:
            result = fetch_url(index, max_chars=500)
        get.assert_called_once()
        self.assertTrue(result["truncated"])
        self.assertEqual(result["repository_file_count"], 1)
        self.assertEqual(result["repository_files"], [
            {"name": "declared.xlsx", "url": url, "size_bytes": 278, "source_url": index},
        ])
        self.assertNotIn("supplementary_files", result)

    def test_crossref_pii_is_preserved_as_a_candidate_without_an_attachment(self):
        crossref = Mock(status_code=200)
        crossref.json.return_value = {"message": {"DOI": "10.55555/synthetic", "title": ["Test"],
                                                   "alternative-id": [CELL_PII]}}
        with patch("tools.literature_resolver._http_get", side_effect=[Mock(status_code=404), crossref]):
            result = resolve_paper_metadata("10.55555/synthetic")["best_match"]
        self.assertEqual(result["article_identifiers"], {"pii": [PII]})
        link, = result["publisher_links"]
        self.assertEqual(link["url"], f"https://www.sciencedirect.com/science/article/pii/{PII}")
        self.assertEqual(link["status"], "candidate")
        self.assertNotIn("supplementary_files", result)

    def test_search_routes_and_accessions_follow_the_task_doi_beyond_the_excerpt(self):
        url = "https://api.crossref.org/works?query.title=shared"
        other = {"DOI": "10.55555/other", "title": ["Same first words " * 60],
                 "alternative-id": ["S1234567826100000"], "abstract": "GSE1000 https://github.com/other/project",
                 "attachments": ["https://other.test/data.xlsx"]}
        target = {"DOI": "10.55555/target", "title": ["Same first words"],
                  "link": [{"URL": f"https://api.elsevier.com/content/article/PII:{PII}"}],
                  "abstract": "GSE2000", "attachments": ["https://target.test/table.xlsx"],
                  "reference": [{"alternative-id": ["S1234567826100001"]}]}
        body = json.dumps({"message": {"items": [other, target]}})
        with TemporaryDirectory() as tmp, patch("tools.literature_resolver.requests.get",
                return_value=response(url, body, "application/json")):
            skill = Path(tmp) / ".agents/skills/paper-figure-reproduction-backend"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").touch()
            registry = build_default_registry(Path(tmp))
            registry.paper_query = "https://doi.org/10.55555/TARGET"
            result = json.loads(registry.execute("fetch_url", {"url": url, "max_chars": 500}))
        self.assertTrue(result["truncated"])
        self.assertEqual(result["selected_article_doi"], target["DOI"])
        self.assertEqual(result["article_identifiers"], {"pii": [PII]})
        self.assertEqual(result["accessions"], {"GEO": ["GSE2000"]})
        self.assertEqual(result["code_and_data_urls"], [])
        self.assertEqual([row["href"] for row in result["supplementary_files"]], target["attachments"])

    def test_search_without_a_unique_match_preserves_candidates_without_mixed_evidence(self):
        rows = [{"title": "First", "doi": "https://doi.org/10.55555/same", "pii": PII},
                {"title": "Second", "doi": "10.55555/same", "abstract": "GSE1000"}]
        for url, body, paper in [
            ("https://api.openalex.org/works?search=t", {"results": rows}, "10.55555/same"),
            ("https://api.crossref.org/works?rows=1", {"message": {"items": rows[:1]}}, "10.55555/other"),
            ("https://www.ebi.ac.uk/europepmc/webservices/rest/search", {"resultList": {"result": rows}}, ""),
        ]:
            with self.subTest(url=url), patch("tools.literature_resolver.requests.get",
                    return_value=response(url, json.dumps(body), "application/json")):
                result = fetch_url(url, paper_query=paper)
                self.assertEqual(result["search_scope"], "candidates_only")
                self.assertEqual(result["search_candidates"][0], {"title": "First", "doi": "10.55555/same"})
                self.assertNotIn("article_identifiers", result)
                self.assertEqual(result["accessions"], {})
        with patch("tools.literature_resolver.requests.get",
                   return_value=response(url, '{"resultList":{"result":[{"text":"GSE1000"', "application/json")):
            result = fetch_url(url)
        self.assertEqual(result["search_scope"], "unparsed_search")
        self.assertEqual(result["accessions"], {})

    def test_metadata_finds_the_exact_record_and_preserves_its_public_fulltext_locations(self):
        links = [{"availabilityCode": "OA", "documentStyle": "pdf", "url": "https://archive.test/paper.pdf"},
                 {"availabilityCode": "F", "documentStyle": "html", "url": "https://archive.test/page"},
                 {"availabilityCode": "S", "documentStyle": "html", "url": "https://journal.test/paywall"}]
        rows = [{"doi": "10.55555/other"}, {"doi": "10.55555/target", "fullTextUrlList": {"fullTextUrl": links}}]
        meta = Mock(status_code=200)
        meta.json.return_value = {"resultList": {"result": rows}}
        with patch("tools.literature_resolver._http_get", return_value=meta):
            result = resolve_paper_metadata("10.55555/TARGET")["best_match"]
        self.assertEqual(result["doi"], "10.55555/target")
        self.assertEqual([r["url"] for r in result["article_pdf_links"]], [links[0]["url"]])
        self.assertEqual([r["url"] for r in result["article_fulltext_links"]], [links[1]["url"]])
        self.assertEqual(result["article_pdf_links"][0]["status"], "listed")
        self.assertEqual(result["article_fulltext_links"][0]["availability_code"], "F")

    def test_local_index_absence_cannot_override_publisher_or_imply_a_download(self):
        doi = "10.55555/index-and-publisher"
        restricted = f"https://www.cell.com/example-journal/pdf/{CELL_PII}.pdf"
        row = {"doi": doi, "isOpenAccess": "N", "hasPDF": "N", "hasSuppl": "N",
               "license": "cc by-nc-nd", "fullTextUrlList": {"fullTextUrl": [
                   {"availabilityCode": "S", "documentStyle": "pdf", "url": restricted},
                   {"availabilityCode": "S", "documentStyle": "html", "url": PUBLISHER_FILE},
               ]}}
        meta = Mock(status_code=200, **{"json.return_value": {"resultList": {"result": [row]}}})
        with patch("tools.literature_resolver._http_get", return_value=meta) as get:
            record = resolve_paper_metadata(doi)["best_match"]
        get.assert_called_once()
        self.assertIsNone(record["is_open_access"])
        self.assertEqual(record["europepmc_access"], {
            "is_open_access": False, "has_pdf": False, "has_supplement": False,
            "license": "cc by-nc-nd", "availability_codes": ["S"]})
        self.assertNotIn("article_pdf_links", record)
        self.assertNotIn("supplementary_files", record)
        self.assertNotIn("publisher_links", record)

        api = f"https://api.elsevier.com/content/article/PII:{PII}"
        landing = f"https://www.sciencedirect.com/science/article/pii/{PII}"
        license_url = "https://creativecommons.org/licenses/by-nc-nd/4.0/"
        xml = f"""<full-text-retrieval-response><coredata><doi>{doi}</doi>
            <openaccessArticle>true</openaccessArticle><openaccessUserLicense>{license_url}</openaccessUserLicense>
            <link rel="scidir" href="{landing}"/></coredata></full-text-retrieval-response>"""
        with patch("tools.literature_resolver._http_get", return_value=meta) as lookup, \
                patch("tools.literature_resolver.requests.get", side_effect=[
                    response(api, xml, "text/xml"), response(landing, "Access denied", status=403)
                ]) as get:
            result = extract_paper_sources(doi=doi)
        lookup.assert_called_once()
        self.assertEqual([call.args[0] for call in get.call_args_list], [f"https://doi.org/{doi}", landing])
        self.assertEqual(result["europepmc_access"], record["europepmc_access"])
        self.assertEqual(result["publisher_access"], {"is_open_access": True, "license": license_url, "source_url": api})
        self.assertTrue(result["is_open_access"])
        self.assertEqual(result["access_status"], "metadata_only")
        self.assertEqual(result["supplementary_index_checks"][0]["access_status"], "access_denied")
        for field in ("saved_html", "saved_xml", "article_pdf_links", "article_fulltext_links"):
            self.assertNotIn(field, result)

    def test_local_pdf_is_independent_of_oa_and_missing_fields_stay_unknown(self):
        for fields, overall, local_oa, has_pdf in [
                ({"isOpenAccess": "Y", "hasPDF": "N"}, True, True, False),
                ({"isOpenAccess": "N", "hasPDF": "Y"}, None, False, True),
                ({}, None, None, None)]:
            row = {"doi": "10.55555/index", **fields}
            with self.subTest(fields=fields), patch("tools.literature_resolver._http_get",
                    return_value=Mock(status_code=200, **{"json.return_value": {"resultList": {"result": [row]}}})):
                result = resolve_paper_metadata(row["doi"])["best_match"]
            self.assertIs(result["is_open_access"], overall)
            self.assertIs(result["europepmc_access"]["is_open_access"], local_oa)
            self.assertIs(result["europepmc_access"]["has_pdf"], has_pdf)
            self.assertIsNone(result["europepmc_access"]["license"])
            self.assertNotIn("article_pdf_links", result)

    def test_crossref_license_terms_and_unknown_status_are_not_fulltext(self):
        doi = "10.55555/terms"
        rights = "https://creativecommons.org/licenses/by/4.0/"
        mining = "https://publisher.test/text-mining"
        for terms in ([], [{"URL": mining, "content-version": "tdm"},
                           {"URL": rights, "content-version": "vor",
                            "start": {"date-time": "2099-01-01T00:00:00Z"}}]):
            record = {"message": {"DOI": doi, "title": ["Test"], "license": terms}}
            with self.subTest(terms=terms), patch("tools.literature_resolver._http_get", side_effect=[
                    Mock(status_code=404), Mock(status_code=200, **{"json.return_value": record})]) as get:
                found = resolve_paper_metadata(doi)["best_match"]
            self.assertEqual(get.call_count, 2)
            self.assertIsNone(found["is_open_access"])
            self.assertNotIn("article_pdf_links", found)
            self.assertNotIn("publisher_access", found)
            if terms:
                self.assertEqual(found["crossref_licenses"], [
                    {"url": mining, "content_version": "tdm", "start": None},
                    {"url": rights, "content_version": "vor", "start": "2099-01-01T00:00:00Z"}])
            else:
                self.assertNotIn("crossref_licenses", found)

    def test_oa_search_does_not_offer_an_explicitly_restricted_pdf_as_an_open_copy(self):
        doi = "10.55555/locations"
        private = "https://journal.test/subscription.pdf"
        available = "https://archive.test/repository.pdf"
        payloads = [
            {"id": "W1", "title": "Article", "open_access": {"is_oa": False, "oa_url": private},
             "locations": [{"is_oa": False, "pdf_url": private}, {"is_oa": True, "pdf_url": available}]},
            {"resultList": {"result": []}}, {"hits": {"hits": []}},
            {"message": {"DOI": doi, "relation": {"has-preprint": [{"id-type": "doi", "id": "10.55555/draft"}]},
                         "license": [{"URL": "https://journal.test/tdm", "content-version": "tdm"}]}},
        ]
        replies = [Mock(status_code=200, **{"json.return_value": item}) for item in payloads]
        with patch("tools.literature_resolver._http_get", side_effect=replies) as get:
            result = search_preprint_and_oa(doi=doi)
        self.assertEqual(get.call_count, 4)
        self.assertNotIn(private, str(result["openalex"]))
        self.assertEqual(result["openalex"]["locations"][1]["pdf_url"], available)
        self.assertIsNone(result["crossref_summary"]["is_open_access"])
        self.assertEqual(result["crossref_summary"]["crossref_licenses"][0]["content_version"], "tdm")

    def test_preprint_lookup_uses_exact_published_doi_even_when_title_changed(self):
        published = "10.55555/synthetic"
        preprint = "10.12345/earlier-version"

        def metadata(data):
            obj = Mock(status_code=200)
            obj.json.return_value = data
            return obj

        with patch("tools.literature_resolver._http_get", side_effect=[
            metadata({"id": "W1", "title": "Published title"}),
            metadata({"resultList": {"result": []}}),
            metadata({"hits": {"hits": []}}),
            metadata({"message": {"DOI": published, "title": ["Published title"]}}),
            metadata({"collection": [
                {"published_doi": "10.55555/different", "biorxiv_doi": "10.12345/unrelated"},
                {"published_doi": published, "biorxiv_doi": preprint, "preprint_title": "Changed title"},
            ]}),
        ]) as get:
            result = search_preprint_and_oa("Published <i>title</i>", published)
        self.assertEqual(get.call_args_list[1].kwargs["params"]["query"], 'SRC:PPR AND "Published title"')
        candidate, = result["preprints"]
        self.assertEqual(candidate["url"], f"https://doi.org/{preprint}")
        self.assertEqual(candidate["matched_by"], "published_doi")
        self.assertEqual(candidate["source_url"], f"https://api.biorxiv.org/pubs/biorxiv/{published}")

    def test_preprint_location_uses_the_latest_public_jats_link_from_its_own_metadata(self):
        published = "10.55555/synthetic"
        preprint = "10.12345/earlier-version"
        original = "https://www.biorxiv.org/example-v1.source.xml"
        current = "https://www.biorxiv.org/example-v2.source.xml"

        def metadata(data):
            obj = Mock(status_code=200)
            obj.json.return_value = data
            return obj

        with patch("tools.literature_resolver._http_get", side_effect=[
            metadata({"id": "https://openalex.org/W1", "title": "Published title", "locations": [
                {"is_oa": True, "landing_page_url": f"https://doi.org/{preprint}",
                 "pdf_url": None, "source": {"display_name": "bioRxiv (Cold Spring Harbor Laboratory)"}},
            ]}),
            metadata({"resultList": {"result": []}}),
            metadata({"hits": {"hits": []}}),
            metadata({"message": {"DOI": published, "title": ["Published title"]}}),
            metadata({"collection": []}),
            metadata({"collection": []}),
            metadata({"collection": [
                {"doi": preprint, "version": "1", "jatsxml": original},
                {"doi": preprint, "version": "2", "jatsxml": current, "title": "Preprint title"},
                {"doi": "10.12345/another-paper", "version": "3", "jatsxml": "https://biorxiv.org/wrong.xml"},
            ]}),
        ]) as get:
            result = search_preprint_and_oa("Published title", published)
        self.assertEqual(get.call_args.args[0], f"https://api.biorxiv.org/details/biorxiv/{preprint}")
        candidate, = result["preprints"]
        self.assertEqual(candidate["matched_by"], "openalex_work_location")
        self.assertEqual(candidate["jats_xml_url"], current)
        self.assertEqual(candidate["version"], "2")
        self.assertNotIn("pdf_url", candidate)

    def test_title_candidates_do_not_hide_verified_preprint_relations(self):
        published = "10.55555/synthetic"
        linked = "10.55555/earlier"
        other = "10.55555/partial-title"
        for crossref_match in (True, False):
            with self.subTest(crossref_match=crossref_match):
                message = {"DOI": published}
                if crossref_match:
                    message["relation"] = {"has-preprint": [{"id-type": "doi", "id": linked}]}
                payloads = [
                    {"id": "W1", "title": "A shared title"},
                    {"resultList": {"result": [{"doi": other}, {"doi": linked}]}},
                    {"hits": {"hits": []}}, {"message": message},
                    {"collection": [{"published_doi": published, "biorxiv_doi": linked}]},
                ]
                replies = [Mock(status_code=200, **{"json.return_value": payload}) for payload in payloads]
                with patch("tools.literature_resolver._http_get", side_effect=replies) as get:
                    result = search_preprint_and_oa(doi=published)
                self.assertEqual(get.call_args_list[1].kwargs["params"]["query"], 'SRC:PPR AND "A shared title"')
                self.assertEqual(get.call_count, 4 if crossref_match else 5)
                verified, candidate = result["preprints"]
                self.assertEqual(verified["doi"], linked)
                self.assertEqual(verified["matched_by"], "crossref_relation" if crossref_match else "published_doi")
                self.assertEqual(candidate["doi"], other)
                self.assertEqual(candidate["matched_by"], "title_search")
