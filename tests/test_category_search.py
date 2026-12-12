import json

from panel_rag.categories import filename_category
from panel_rag.llm import ExtractiveAnswerProvider
from panel_rag.registry import DocumentRegistry
from test_service import build_test_service, make_pdf


def test_legacy_registry_and_explicit_uncategorized(tmp_path):
    path = tmp_path / "documents.json"
    original = dict(document_id="old", sha256="123", file_name="generic-relay-manual.pdf",
                    page_count=2, chunk_count=3, ingested_at_utc="2025")
    path.write_text(json.dumps({"version": 1, "documents": [original]}), encoding="utf-8")
    registry = DocumentRegistry(path)
    assert registry.list_documents()[0].category == "リレー"
    registry.set_category("old", "未分類")
    assert DocumentRegistry(path).list_documents()[0].category == "未分類"
    assert filename_category("relay-and-sensor.pdf") == "未分類"
    assert filename_category("XZ-9021.pdf") == "未分類"


def test_category_scope_precedes_ranking_and_citations(tmp_path, keyword_embedder):
    service = build_test_service(tmp_path, keyword_embedder, ExtractiveAnswerProvider())
    try:
        a = service.ingest_pdf("bench-power-supply.pdf", make_pdf("MX-91 Output voltage 24 V")).record
        b = service.ingest_pdf("another.pdf", make_pdf("PH-44 Output voltage 12 V"), category="センサ").record
        assert (a.category, b.category) == ("電源", "センサ")
        question = "MX-91の出力電圧は？"
        assert service.ask(question).answerable
        sensor = service.ask(question, document_ids=frozenset([b.document_id]))
        assert not sensor.answerable and not sensor.citations
        assert {h.document_id for h in sensor.retrieved_hits} == {b.document_id}
        power = service.ask(question, document_ids=frozenset([a.document_id]))
        assert power.answerable
        assert {c.hit.document_id for c in power.citations} == {a.document_id}
        assert not service.ask(question, document_ids=frozenset()).retrieved_hits
        assert service.ask("PH-44の出力電圧は？").answerable
    finally:
        service.vector_store.close()
