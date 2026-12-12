"""Local portfolio UI for searching and checking technical PDFs."""
from collections import Counter
import json
from pathlib import Path

import pymupdf
import streamlit as st

from panel_rag.bootstrap import build_service
from panel_rag.categories import CATEGORIES
from panel_rag.evaluation import evaluate, load_dataset, summarize
from panel_rag.selection_ui import browse_equipment, selection_view, selected_equipment_view
from panel_rag.selection import is_selection_query
from panel_rag.selection_catalog import select_equipment

ROOT = Path(__file__).resolve().parent
ALL = "すべて"
AUTO = "ファイル名から分類"
PROPERTIES = ("電源電圧", "定格出力電流", "使用周囲温度", "保護構造", "締付トルク", "適合電線")

st.set_page_config(page_title="技術文書検索", page_icon="⚡", layout="wide")
st.markdown("""
<style>
.stMainBlockContainer {max-width: 1160px; padding-top: 3.5rem}
h1 {font-size: 2rem !important; letter-spacing: .01em}
[data-testid="stSidebar"] {min-width: 210px; max-width: 275px}
</style>
""", unsafe_allow_html=True)


@st.cache_resource(show_spinner=False)
def get_service():
    return build_service(ROOT, local_answers=True)


def append_property():
    item = st.session_state.property_hint
    if item:
        current = st.session_state.get("question", "").strip().rstrip("？?")
        st.session_state.question = f"{current} {item}は？".lstrip()
        st.session_state.property_hint = None


def show_citation(context, service, documents):
    hit = context.hit
    meta = hit.metadata
    same_name = sum(d.file_name == hit.file_name for d in documents) > 1
    name = f"{hit.file_name} ({hit.document_id[:8]})" if same_name else hit.file_name
    with st.container(border=True):
        st.text(f"[{context.context_id}] {name}　／　PDF物理ページ {hit.page_number}")
        facts = meta.get("structured_facts", [])
        excerpt = meta.get("supplemental_excerpt") if facts else meta.get("model_excerpt")
        if meta.get("binding_proof_only"):
            st.caption("型式と仕様列の対応を確認するページ")
        if facts:
            rows = []
            for fact in facts:
                binding = fact.get("binding") or {}
                condition = " ／ ".join(fact["conditions"]) or (
                    "原本の適用条件を参照" if binding else "対象行共通")
                if binding and binding["page"] != hit.page_number:
                    condition += f"（型式の対応はPDF {binding['page']}ページ）"
                rows.append({"型式": fact.get("display_model", fact["model"]),
                             "仕様項目": " ".join(fact["original_label"].split()),
                             "値（原文）": fact["value"], "適用条件": condition})
            st.dataframe(rows, hide_index=True, width="stretch")
        if excerpt:
            st.caption("根拠原文")
            st.text(excerpt)
        if hit.text != excerpt:
            with st.expander("ページの原文", expanded=not facts and not excerpt and len(hit.text) <= 900):
                st.text(hit.text)
        path = service.document_path(hit.document_id)
        if path:
            with st.expander("原本を確認"):
                if st.toggle("該当ページを表示", key=f"preview-{hit.document_id}-{hit.page_number}"):
                    try:
                        with pymupdf.open(path) as pdf:
                            page = pdf[hit.page_number - 1]
                            zoom = min(2.0, 1600 / max(page.rect.width, page.rect.height))
                            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
                            st.image(pix.tobytes("png"), caption=f"{name}　p.{hit.page_number}")
                    except (RuntimeError, ValueError, OSError, IndexError) as exc:
                        st.error(f"原本ページを表示できませんでした。{exc}")
                st.download_button("原本PDFを保存して確認", path.read_bytes(), file_name=hit.file_name,
                                   mime="application/pdf", key=f"pdf-{context.context_id}")


st.title("技術文書検索")
try:
    with st.spinner("検索モデルを準備しています…"):
        service, settings = get_service()
except Exception as exc:
    st.error(f"起動できませんでした。{exc}")
    st.stop()

documents = service.list_documents()
counts = Counter(d.category for d in documents)
categories = [ALL, *(c for c in CATEGORIES if counts[c])]
with st.sidebar:
    category = st.radio("製品カテゴリ", categories, key="category",
                        format_func=lambda c: f"{c}　{len(documents) if c == ALL else counts[c]}冊")
selected = [d for d in documents if category == ALL or category == d.category]
selected_ids = frozenset(d.document_id for d in selected)
search_tab, library_tab = st.tabs(["検索", "資料一覧"])

with search_tab:
    st.caption(f"検索対象　{category}　{len(selected)}冊")
    kind = st.selectbox("機器の種類", ("DC電源", "押し釦", "型式・文章で検索"),
                        index=None, placeholder="機器を選択", key="equipment-kind")
    if kind in ("DC電源", "押し釦"):
        family = "電源" if kind == "DC電源" else "押しボタン・表示灯"
        if category not in (ALL, family, "未分類"):
            st.info(f"検索対象は「{category}」です。左の製品カテゴリで「すべて」または「{family}」を選んでください。")
        elif selected:
            browse_equipment(service, selected, family)
        else:
            st.info("検索対象にPDFを登録してください。")
    else:
        with (st.expander("型式・文章で検索") if kind is None else st.container()):
            mode=st.radio("検索方法",("自動","条件から機器選定","型式の仕様照会"),horizontal=True,label_visibility="collapsed")
            query_col, action_col = st.columns([5, 1], vertical_alignment="bottom")
            question = query_col.text_input("確認したい仕様・機器の条件", key="question",
                                            placeholder="例　DC24出力、AC100入力のDC電源").strip()
            selecting=mode=="条件から機器選定" or (mode=="自動" and is_selection_query(question))
            if settings.llm_provider != "extractive" and not selecting:
                st.warning("外部APIモードです。仕様照会を実行すると質問と根拠本文を送信します。")
            submitted = action_col.button("候補を検索" if selecting else "根拠を検索", type="primary", width="stretch",
                                           disabled=not question or not selected)
            st.pills("仕様項目を質問に追加", PROPERTIES, key="property_hint", on_change=append_property)
            if not documents:
                st.info("「資料一覧」からPDFを追加するか、自作サンプルを登録してください。")
            signature = (question, category, selected_ids, mode)
            if submitted or st.session_state.get("result_scope") != signature:
                st.session_state.pop("answer", None)
                st.session_state.pop("selection_result", None)
                st.session_state.pop("result_scope", None)
            if submitted and question and selected:
                try:
                    with st.spinner("資料の根拠を確認しています…"):
                        if selecting:
                            st.session_state.selection_result=select_equipment(service,selected,question)
                        else:
                            st.session_state.answer=(service.ask(question) if category == ALL else
                                                     service.ask(question,document_ids=selected_ids))
                    st.session_state.result_scope = signature
                except Exception as exc:
                    st.error(f"検索できませんでした。{exc}")
            result = st.session_state.get("answer")
            if result:
                if result.answerable:
                    st.subheader("検索結果")
                    if settings.llm_provider != "extractive":
                        st.text(result.answer)
                    for context in result.citations:
                        show_citation(context, service, selected)
                else:
                    st.warning(result.answer)
                    if result.refusal_reason:
                        st.caption(result.refusal_reason)
                if result.retrieved_hits:
                    with st.expander("検索候補を見る"):
                        candidates = result.retrieved_hits
                        index = st.selectbox("候補ページ", range(len(candidates)),
                                             format_func=lambda i: f"{candidates[i].file_name}　p.{candidates[i].page_number}",
                                             key="candidate-page")
                        st.text(candidates[index].text[:1000])

            if "selection_result" in st.session_state:
                selection_view(service,selected,question,st.session_state.selection_result)
    selected_equipment_view(selected)

with library_tab:
    st.caption(f"{category}　{len(selected)}冊")
    if selected:
        st.dataframe([{"資料名": d.file_name, "メーカー": d.manufacturer or "未登録", "カテゴリ": d.category, "ページ数": d.page_count}
                      for d in selected], hide_index=True, width="stretch")
        with st.expander("資料の詳細・カテゴリ編集"):
            records = {d.document_id: d for d in selected}
            identifier = st.selectbox("資料", list(records), format_func=lambda k:
                                      f"{records[k].file_name}（{k[:8]}）")
            doc = records[identifier]
            st.caption(f"{doc.page_count}ページ ／ {doc.chunk_count}チャンク")
            new_category = st.selectbox("この資料のカテゴリ", CATEGORIES, index=CATEGORIES.index(doc.category),
                                        key=f"edit-{identifier}-{doc.category}")
            maker = st.text_input("メーカー（資料の発行元で確認）", value=doc.manufacturer,
                                  key=f"maker-{identifier}", max_chars=90)
            if st.button("資料情報を保存", disabled=(new_category, maker.strip()) == (doc.category, doc.manufacturer)):
                service.registry.set_category(identifier, new_category, manufacturer=maker)
                st.session_state.pop("answer", None)
                st.rerun()
    else:
        st.caption("登録資料はありません。")
    for ok, message in st.session_state.get("registration_feedback", []):
        (st.success if ok else st.error)(message)
    with st.expander("PDFを追加", expanded=not documents):
        uploads = st.file_uploader("PDFを選択（複数可・1冊50MBまで）", type=["pdf"], accept_multiple_files=True)
        assign = st.selectbox("追加する資料のカテゴリ", (AUTO, *CATEGORIES))
        upload_maker = st.text_input("追加する資料のメーカー（任意）", max_chars=90)
        if st.button("選択した資料を登録", disabled=not uploads):
            feedback = []
            for upload in uploads or []:
                try:
                    options = {} if assign == AUTO else {"category": assign}
                    if upload_maker.strip():
                        options["manufacturer"] = upload_maker.strip()
                    with st.spinner(f"{upload.name}を登録中…"):
                        outcome = service.ingest_pdf(upload.name, upload.getvalue(), **options)
                    feedback.append((True, f"{upload.name}　" + ("登録済み" if outcome.already_registered else "登録完了")))
                except Exception as exc:
                    feedback.append((False, f"{upload.name}: {exc}"))
            st.session_state.registration_feedback = feedback
            st.session_state.pop("answer", None)
            st.rerun()
    with st.expander("機器選定を試す", expanded=not documents):
        st.caption("架空の電源2型式と押し釦2型式を登録します。実際の設計・手配には使えません。")
        if st.button("選定用サンプル2冊を登録"):
            try:
                with st.spinner("選定用サンプルを登録しています…"):
                    for path in sorted((ROOT / "sample_data/pdfs/selection").glob("*.pdf")):
                        service.ingest_pdf(path.name, path.read_bytes(), manufacturer="Demo Electric（架空）")
                st.session_state.registration_feedback = [(True, "「検索」でDC電源を選び、2型式を比較できます。")]
                st.rerun()
            except Exception as exc:
                st.error(str(exc))
    demo_files = sorted((ROOT / "sample_data/pdfs").glob("*.pdf"))
    missing_demo = {p.name for p in demo_files} - {d.file_name for d in documents}
    if missing_demo and st.button("自作サンプル3冊を登録"):
        try:
            with st.spinner("サンプルを登録しています…"):
                for path in demo_files:
                    service.ingest_pdf(path.name, path.read_bytes())
            st.rerun()
        except Exception as exc:
            st.error(str(exc))

    with st.expander("ヘルプ・検証記録"):
        st.write("テキストを選択できるPDFが対象です。型式、適用条件、脚注は引用元の原本で確認してください。")
        st.caption(f"検索モデル {settings.embedding_model} ／ 最大{settings.top_k}ページ ／ 閾値 {settings.min_relevance_score}")
        public = ROOT / "docs/portfolio/metrics.json"
        if public.exists():
            st.write("保存済み評価の可否判定・ページ引用成績は、仕様値の完全正答率とは異なります。")
            st.json(json.loads(public.read_text(encoding="utf-8")), expanded=False)
        if settings.llm_provider != "extractive":
            st.warning("評価を実行すると外部APIに質問と根拠本文を送信します。")
        if st.button("自作サンプル8問を評価", disabled=not documents):
            try:
                with st.spinner("評価中…"):
                    rows = evaluate(service, load_dataset(ROOT / "sample_data/evaluation.json"))
                st.json(summarize(rows))
                st.dataframe([{"ID": r.case_id, "可否正解": r.answerability_correct,
                               "出典再現": r.source_recall, "合格": r.passed} for r in rows], hide_index=True)
            except Exception as exc:
                st.error(f"評価できませんでした。{exc}")
