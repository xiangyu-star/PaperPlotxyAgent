import unittest
from unittest.mock import patch

from tools.literature_resolver import fetch_url
from tools.repository_terms import repository_queries


class RepositoryTermTests(unittest.TestCase):
    def test_article_menus_do_not_displace_method_names(self):
        page = (b"<nav>Introducing CloudPress. CloudPress CloudPress.</nav>"
                b"<article><aside>Introducing FieldPress. FieldPress.</aside>"
                b"<p>We present SkyBand. SkyBand is available.</p></article>")
        with patch("tools.literature_resolver.requests.get") as get:
            response = get.return_value.__enter__.return_value
            response.url = "https://example.org/article"
            response.status_code = 200
            response.headers = {"Content-Type": "text/html"}
            response.iter_content.return_value = [page]
            response.encoding = "utf-8"
            actual = fetch_url(response.url, figure_id="Fig. 3")
        self.assertEqual(actual["repository_queries"], ["skyband in:name,description,readme"])

    def test_named_method_uses_one_term_without_author_or_title(self):
        text = ("West et al. studied boundary currents in the Gulf. "
                "Their model was named “fjord‑kite”. We compared Fjord-Kite with observations.")
        self.assertEqual(repository_queries(text), ["fjord-kite in:name,description,readme"])

    def test_names_next_to_chinese_text_and_mixed_case_software(self):
        text = "研究团队将反射率模型命名为Sun‑Lattice。利用Sun-Lattice模型估计反射率。另用RayWeave软件核验RayWeave的输出。"
        self.assertEqual(repository_queries(text), [
            "sun-lattice in:name,description,readme", "rayweave in:name,description,readme"])

    def test_only_repeated_contextual_names_are_kept(self):
        text = ("We introduce NightCloud. The bibliography mentions LakePath twice, LakePath. "
                "The mist-track package was benchmarked against mist-track results.")
        self.assertEqual(repository_queries(text), ["mist-track in:name,description,readme"])

    def test_noise_and_identifiers_never_become_queries(self):
        noise = ("The 2026-11-05 high-throughput method used the open-source toolkit. "
                 "Single-cell model. Gene expression analysis and real-time software. "
                 "Package scRNA-seq, RNA-Seq pipeline, PRJNA889900, GSE22445, OMIX012345. "
                 "Software GitHub. GitLab platform. Figure 4D. Method 10.5555/MapForge. "
                 "We introduce https://test.org/NoiseTool and named TestAuthor@example.org. ")
        self.assertEqual(repository_queries(noise * 3), [])
        self.assertEqual(repository_queries(None), [])

    def test_explicit_names_rank_before_frequent_context_and_limit_candidates(self):
        text = ("The SkyBand model. " * 5 + "The ArcPlot library. ArcPlot. "
                "We present LightWave. LightWave was validated.")
        self.assertEqual(repository_queries(text), [
            "lightwave in:name,description,readme", "skyband in:name,description,readme"])
