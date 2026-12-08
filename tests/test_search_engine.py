from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock

from stat_research_ai.analysis.relevance import assess_papers, lexical_score, ranking_metrics
from stat_research_ai.sources.common import SearchRequest, SourceBatch
from stat_research_ai.sources.engine import deduplicate_candidates, search_all, weighted_interleave
from stat_research_ai.sources.arxiv import _entry_record, normalize_arxiv_id
from stat_research_ai.sources.pubmed import _parse_article, _pubmed_query
from stat_research_ai.sources.openalex import SearchConfig
from stat_research_ai.storage.database import ResearchDatabase
import xml.etree.ElementTree as ET


class Adapter:
    def __init__(self, name, papers=None, error=None):
        self.name, self.papers, self.error = name, papers or [], error

    def search(self, request):
        if self.error:
            raise RuntimeError(self.error)
        return SourceBatch(self.name, [dict(p, matched_keywords=[request.keyword]) for p in self.papers],
                           len(self.papers), api_calls=1, retries=0)


class SearchEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = ResearchDatabase(Path(self.temp.name) / "test.db")
        self.addCleanup(self.db.close)
        self.config = SearchConfig(("regression", "survival"), date(2024, 1, 1), date(2025, 12, 31),
                                   10, 2, 0, Path(self.temp.name) / "out.csv", Path(self.temp.name) / "test.db")

    def test_source_failure_is_recorded_while_other_source_results_survive(self):
        adapters = {"openalex": Adapter("openalex", [{"doi": "10.1/x", "title": "Regression Study"}]),
                    "pubmed": Adapter("pubmed", error="offline")}
        run, papers, details = search_all(self.config, self.db, source_names=("openalex", "pubmed"), adapters=adapters)
        self.assertEqual(len(papers), 1)
        self.assertEqual([item["status"] for item in details].count("failed"), 2)
        self.assertEqual(len(self.db.source_history(run)), 4)
        self.assertEqual(self.db.get_search(run)["status"], "completed")

    def test_search_cache_prevents_repeated_provider_calls(self):
        adapter = Adapter("openalex", [{"doi": "10.1/x", "title": "Regression Study"}])
        adapters = {"openalex": adapter}
        first = search_all(self.config, self.db, source_names=("openalex",), adapters=adapters)
        second = search_all(self.config, self.db, source_names=("openalex",), adapters=adapters)
        self.assertEqual(len(first[1]), len(second[1]))
        self.assertTrue(all(item.get("cache_hit") for item in second[2]))
        self.assertTrue(all(item["api_calls"] == 0 for item in second[2]))

    def test_weighted_results_ignore_configured_input_order(self):
        pools = [("pubmed", "beta", 1, [{"title": "P1"}, {"title": "P2"}]),
                 ("openalex", "alpha", 2, [{"title": "O1"}, {"title": "O2"}])]
        first = [p["title"] for p in weighted_interleave(pools, 4)]
        second = [p["title"] for p in weighted_interleave(list(reversed(pools)), 4)]
        self.assertEqual(first, second)
        self.assertEqual(first[0], "O1")

    def test_doi_duplicate_merges_provenance_but_preprint_does_not_merge_by_title(self):
        values = deduplicate_candidates([
            {"source": "openalex", "doi": "10.1/shared", "title": "A Paper", "openalex_id": "W1"},
            {"source": "pubmed", "doi": "https://doi.org/10.1/shared", "title": "A Paper", "pmid": "1"},
            {"source": "arxiv", "arxiv_id": "2601.12345v2", "title": "A Paper", "published_doi": "10.1/shared"},
        ])
        self.assertEqual(len(values), 2)
        merged = next(p for p in values if p.get("doi"))
        self.assertEqual(set(merged["sources"]), {"openalex", "pubmed"})
        self.assertEqual(normalize_arxiv_id("https://arxiv.org/abs/2601.12345v2"), "2601.12345")

    def test_db_keeps_source_metadata_and_preprint_relation_as_candidate(self):
        preprint = {"source": "arxiv", "arxiv_id": "2601.12345", "title": "Shared Title", "published_doi": "10.1/paper"}
        preprint_id = self.db.upsert_paper(preprint)
        published_id = self.db.upsert_paper({"source": "pubmed", "doi": "10.1/paper", "pmid": "234", "title": "Shared Title"})
        self.assertNotEqual(preprint_id, published_id)
        self.db.save_preprint_relation(preprint_id, "10.1/paper")
        row = self.db.connection.execute("SELECT status,target_paper_id FROM paper_relationships WHERE source_paper_id=?", (preprint_id,)).fetchone()
        self.assertEqual(row["status"], "linked")
        self.assertEqual(row["target_paper_id"], published_id)
        sources = self.db.paper_sources(published_id)
        self.assertEqual(sources[0]["source"], "pubmed")
        self.assertEqual(sources[0]["metadata"]["pmid"], "234")

    def test_relevance_upsert_reuses_arxiv_id_from_search_snapshot(self):
        run = self.db.start_search("multi", {"keywords": ["survival"]})
        self.db.finish_search(run, [{"source": "arxiv", "arxiv_id": "2601.12345", "title": "Survival methods",
                                     "abstract": "We propose a survival method."}])
        before = self.db.search_results(run)[0]["paper_id"]
        result_row = self.db.search_results(run)[0]
        client = Mock()
        client.chat.return_value = {"message": {"content": json.dumps({"criteria": [
            {"criterion": "topic_relevance", "score": 0.8, "status": "known", "rationale": "Relevant",
             "evidence": ["We propose a survival method."]}], "paper_types": []})}}
        assess_papers([result_row], "survival methods", ("survival",), self.db, model="qwen3:8b", client=client)
        self.assertEqual(self.db.count_papers(), 1)
        self.assertEqual(self.db.latest_relevance_assessment(before)["status"], "partial")

    def test_api_parsers_and_date_query(self):
        self.assertIn("[Title/Abstract]", _pubmed_query("survival analysis", "2024/01/01", "2025/01/01"))
        xml = ET.fromstring("""<PubmedArticle><MedlineCitation><PMID>123</PMID><Article><ArticleTitle>Trial title</ArticleTitle>
            <Abstract><AbstractText>We study models.</AbstractText></Abstract><Journal><Title>Journal</Title><JournalIssue><PubDate><Year>2024</Year></PubDate></JournalIssue></Journal>
            </Article></MedlineCitation><PubmedData><ArticleIdList><ArticleId IdType="doi">10.1/a</ArticleId></ArticleIdList></PubmedData></PubmedArticle>""")
        record = _parse_article(xml, "trial")
        self.assertEqual((record["pmid"], record["doi"], record["abstract"]), ("123", "10.1/a", "We study models."))
        atom = ET.fromstring("""<entry xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom"><id>https://arxiv.org/abs/2601.12345v1</id><title>Preprint</title><summary>Statistical model results.</summary><published>2026-01-01T00:00:00Z</published><arxiv:doi>10.1/x</arxiv:doi></entry>""")
        self.assertEqual(_entry_record(atom, "stats")["published_doi"], "10.1/x")


class RelevanceTests(unittest.TestCase):
    def test_lexical_rank_unknown_state_cache_and_metrics(self):
        paper = {"doi": "10.1/a", "title": "Bayesian regression", "abstract": "Bayesian regression model with open code."}
        self.assertGreater(lexical_score(paper, ("Bayesian Statistics", "Regression Analysis")), 0)
        fixture = {"criteria": [{"criterion": "topic_relevance", "score": 0.9, "status": "known", "rationale": "Relevant", "evidence": ["Bayesian regression"]},
                                {"criterion": "statistical_method_relevance", "score": 0.2, "status": "known", "rationale": "Method", "evidence": ["Bayesian regression"]}],
                   "paper_types": [{"type": "methodology", "confidence": 0.7, "rationale": "Method", "evidence": ["Bayesian regression"]}]}
        client = Mock()
        client.chat.return_value = {"message": {"content": json.dumps(fixture)}}
        with tempfile.TemporaryDirectory() as tmp:
            db = ResearchDatabase(Path(tmp) / "r.db")
            first = assess_papers([paper], "Bayesian regression", ("Bayesian",), db, model="qwen3:8b", client=client)
            second = assess_papers([paper], "Bayesian regression", ("Bayesian",), db, model="qwen3:8b",
                weights={"topic_relevance": 0.1, "statistical_method_relevance": 0.8,
                         "theoretical_contribution": 0, "recency": 0, "reproducibility": 0}, client=client)
            self.assertEqual(first["ai_calls"], 1)
            self.assertEqual(second["ai_calls"], 0)
            self.assertNotEqual(first["results"][0]["overall_score"], second["results"][0]["overall_score"])
            self.assertTrue(second["results"][0]["cache"])
            qhash = __import__("hashlib").sha256("Bayesian regression".encode()).hexdigest()
            db.set_relevance_label(first["results"][0]["paper_id"], qhash, True)
            self.assertEqual(db.relevance_labels(qhash), {first["results"][0]["paper_id"]: True})
            db.close()
        self.assertEqual(ranking_metrics(["a", "b", "c"], {"a", "c"}, 2)["precision_at_k"], 0.5)

    def test_missing_abstract_skips_model_and_does_not_invent_types(self):
        client = Mock()
        with tempfile.TemporaryDirectory() as tmp:
            db = ResearchDatabase(Path(tmp) / "no-abstract.db")
            result = assess_papers([{"title": "Bayesian survival methods", "source": "openalex",
                                     "publication_date": "2025-01-01"}],
                "Bayesian survival", ("Bayesian",), db, model="qwen3:8b", client=client)
            self.assertEqual(result["ai_calls"], 0)
            self.assertEqual(result["results"][0]["assessment"]["paper_types"], [])
            self.assertEqual(result["results"][0]["assessment"]["criteria"][3]["status"], "known")
            self.assertIsNone(result["results"][0]["overall_score"])
            self.assertFalse(client.chat.called)
            db.close()

    def test_overall_score_requires_known_topic_relevance(self):
        client = Mock()
        client.chat.return_value = {"message": {"content": json.dumps({"criteria": [
            {"criterion": "statistical_method_relevance", "score": 1.0, "status": "known",
             "rationale": "Method described", "evidence": ["We propose a survival model."]}], "paper_types": []})}}
        with tempfile.TemporaryDirectory() as tmp:
            db = ResearchDatabase(Path(tmp) / "topic-gate.db")
            result = assess_papers([{"title": "Survival analysis", "abstract": "We propose a survival model.",
                                     "publication_date": "2025-01-01", "source": "arxiv", "arxiv_id": "2601.12345"}],
                "survival analysis", ("survival analysis",), db, model="qwen3:8b", client=client)
            self.assertIsNone(result["results"][0]["overall_score"])
            self.assertEqual(result["results"][0]["assessment"]["status"], "insufficient_information")
            db.close()


if __name__ == "__main__":
    unittest.main()
