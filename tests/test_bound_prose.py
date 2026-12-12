import pytest

from panel_rag.llm import ExtractiveAnswerProvider
from panel_rag.models import SearchHit
from panel_rag.retrieval import evidence_pages
from test_evidence_service import service


@pytest.mark.parametrize(('question', 'source', 'supported'), [
    ('出力電圧', 'Output voltage: —\nInput voltage: 230 V', False),
    ('出力電圧', 'Output voltage 24 V\nMounting torque: not specified.', True),
    ('出力電圧', 'Input voltage 230 V; Output voltage: —', False),
    ('入力電流', 'Output current 2 A', False),
    ('入力電流', 'Rated input current 2 A', True),
    ('消費電流', 'Input current 2 A', False),
    ('消費電流', 'Current consumption 20 mA', True),
    ('使用周囲温度', 'Storage temperature -40 to +85°C', False),
    ('使用周囲温度', 'Humidity: 50% Storage temperature: -40 to +85°C', False),
    ('使用周囲温度', 'Operating temperature -10 to +40°C', True),
    ('保管温度', 'Operating temperature -10 to +40°C', False),
    ('出力電圧、質量', 'Output voltage 24 V', False),
    ('出力電圧、質量', 'Output voltage 24 V\nMass 85 g', True),
    ('出力電圧、表面粗さ', 'Output voltage 24 V', False),
    ('出力電圧', 'Output voltage 24 V', True),
    ('出力電圧', 'Output voltage\n24 V', True),
    ('出力電圧', 'Output voltage: —\nAX-12\nOutput voltage 5 V', False),
    ('出力電圧', 'Output voltage: — Input voltage: 230 V', False),
    ('出力電圧', 'Input voltage: 230 V Output voltage: —', False),
    ('保護等級', 'Degree of protection: IP65 (housing), IP20 (terminals)', False),
    ('保護等級', 'Degree of protection\nIP54', True),
    ('保護等級', 'Degree of protection IP54 IP54', True),
    ('保護等級', 'Degree of protection IP54 IP20', False),
    ('出力電圧', 'Output voltage adjustment range 8 to 14 V', False),
    ('入力電流', 'Input current limit 3 A', False),
    ('使用周囲温度', 'Junction temperature 120°C', False),
    ('締付トルク', 'Tightening torque: —\nPeak motor torque: 35 Nm', False),
    ('締付トルク', 'Tightening torque\n1.2 Nm', True),
    ('定格電力', 'Rated power: —\nStandby power 1 W', False),
    ('定格電力', 'Rated power\n15 W', True),
    ('応答時間', 'Response time: —\nStartup delay 400 ms', False),
    ('応答時間', 'Response time: 2 ms\nStartup delay: not specified', True),
    ('絶縁抵抗', 'Insulation resistance: [MΩ] N/A\nLeakage resistance 10 MΩ', False),
    ('使用周囲温度', 'Operating temperature: -25°C', True),
])
def test_cited_specification(tmp_path, keyword_embedder, question, source, supported):
    assert_answer(tmp_path, keyword_embedder, 'QX-48の' + question + 'は？',
                  'QX-48\n' + source, supported)


@pytest.mark.parametrize(('model', 'record', 'supported'), [
    ('QX-48', 'QX-48-B', False),
    ('QX-48', 'QX-48-B\nQX-48-C', False),
    ('QX-48', 'QX-48/B', False),
    ('QX-48', 'QX 48 B', False),
    ('QX-48', 'qx 48 b', False),
    ('QX-48', 'QX-27/QX-48', True),
    ('QX-48', 'QX-48/2', False),
    ('QX-48-B', 'QX-48-C', False),
    ('QX-48-B', 'QX–48–B', True),
    ('QX-48-B', 'QX 48 B', True),
    ('QX 48 B', 'QX-48-B', True),
    ('QX 48 B', 'QX-48-C', False),
    ('QX-48', 'QX-48 series (all models)', True),
])
def test_model_in_citation(tmp_path, keyword_embedder, model, record, supported):
    assert_answer(tmp_path, keyword_embedder, model + 'の出力電圧は？',
                  record + ' Output voltage 24 V', supported)


def assert_answer(tmp_path, embedder, question, source, supported):
    hit = SearchHit('chunk', 'manual', 'example.pdf', 3, source, .98)
    selected = evidence_pages(question, [hit], 5, .72)
    rag = service(tmp_path, embedder, selected)
    rag.answer_provider = ExtractiveAnswerProvider()
    answer = rag.ask(question)
    assert answer.answerable is supported
    assert [c.hit.page_number for c in answer.citations] == ([3] if supported else [])
    return answer


def test_excerpt_and_citation_for_two_model_sections(tmp_path, keyword_embedder):
    source = 'QX-48\nOutput voltage\n24 V\nAX-12\nOutput voltage 5 V'
    answer = assert_answer(tmp_path, keyword_embedder, 'QX-48の出力電圧を、単位を含めて教えてください。', source, True)
    assert '24 V' in answer.answer and '5 V' not in answer.answer
    assert '5 V' in answer.citations[0].hit.text


def test_extra_request_before_comma_is_required(tmp_path, keyword_embedder):
    assert_answer(tmp_path, keyword_embedder, 'QX-48の耐油性について、出力電圧も教えてください。',
                  'QX-48 Output voltage 24 V', False)


@pytest.mark.parametrize('first,second', [
    ('ＫＶ－７２', 'ＰＸ－８２'), ('KV–72', 'PX–82'),
])
def test_section_boundary_preserves_original_text(tmp_path, keyword_embedder, first, second):
    text = f'{first}\nOutput voltage: —\n{second}\nOutput voltage 7 V'
    assert_answer(tmp_path, keyword_embedder, 'KV-72の出力電圧は？', text, False)
    answer = assert_answer(tmp_path, keyword_embedder, 'PX-82の出力電圧は？', text, True)
    assert second in answer.answer and first not in answer.answer


@pytest.mark.parametrize('mass_model,supported', [('NX-34', False), ('KV-72', True)])
def test_second_clause_inherits_requested_model(mass_model, supported):
    from panel_rag.evidence import check_evidence
    hits = [SearchHit('a', 'd', 'd.pdf', 1, 'KV-72 Output voltage 15 V', .9),
            SearchHit('b', 'd', 'd.pdf', 2, mass_model + ' Mass 32 g', .9)]
    assert check_evidence('KV-72の出力電圧と、質量は？', hits).supported is supported


def test_answer_keeps_prose_if_a_table_proves_only_one_requested_property(tmp_path, keyword_embedder):
    fact = dict(model='KV-72', property='output_voltage', value='15 V', conditions=[],
                original_label='Output voltage', original_value='15 V')
    hit = SearchHit('a', 'd', 'd.pdf', 1,
                    'KV-72\nOutput voltage 15 V\nMass 32 g\nNX-34\nMass 63 g', .94,
                    metadata={'evidence_unit': 'page', 'structured_facts': [fact]})
    rag = service(tmp_path, keyword_embedder, [hit])
    rag.answer_provider = ExtractiveAnswerProvider()
    answer = rag.ask('KV-72の出力電圧、質量は？')
    assert answer.answerable and len(answer.citations) == 1
    assert '15 V' in answer.answer and '32 g' in answer.answer and '63 g' not in answer.answer


def test_model_and_mass_value_are_not_a_section_heading():
    from panel_rag.evidence import model_sections
    source = 'MX7\nOperating voltage 24 V\nMX7 0.035kg\nMass tolerance 10%'
    assert model_sections(source,'mx7',False) == source


def test_unambiguous_rating_page_wins_over_comparison(tmp_path,keyword_embedder):
    question = 'GX-83の保護等級は？'
    hits = [SearchHit('a','doc','test.pdf',2,'GX-83 / GX-84\n保護等級 IP44（本体） IP44（カバー）',.99),
            SearchHit('b','doc','test.pdf',5,'GX-83\n保護等級 IP44（本体）',.85)]
    ranked = evidence_pages(question,hits,2,.72)
    rag = service(tmp_path,keyword_embedder,ranked)
    answer = rag.ask(question)
    assert answer.answerable and [c.hit.page_number for c in answer.citations] == [5]


def test_model_sections_through_pdf_ingestion_and_hybrid_search(tmp_path, keyword_embedder):
    from test_service import build_test_service, make_pdf
    rag = build_test_service(tmp_path, keyword_embedder, ExtractiveAnswerProvider())
    try:
        rag.ingest_pdf('catalog.pdf', make_pdf('MX-91\nOutput voltage: -\nNX-32\nOutput voltage\n18 V'))
        rag.ingest_pdf('module.pdf', make_pdf('PX-74\nOutput voltage 36 V'))
        missing = rag.ask('MX-91の出力電圧は？')
        assert not missing.answerable and not missing.citations
        result = rag.ask('NX-32とPX-74の出力電圧を比較してください。')
        assert result.answerable
        assert {(c.hit.file_name,c.hit.page_number) for c in result.citations} == {
            ('catalog.pdf',1), ('module.pdf',1)}
        assert '18 V' in result.answer and '36 V' in result.answer and 'MX-91' not in result.answer
    finally:
        rag.vector_store.close()
