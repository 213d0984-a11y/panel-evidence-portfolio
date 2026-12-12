"""Model comparison. The model can select a difference, but cannot invent a value."""
from __future__ import annotations

import hashlib
import json
import os
import re

import streamlit as st

from .selection import LABELS, criterion, normalized, continuous
from .equipment_names import equipment_words

DEFAULT_MODEL = "gpt-6-luna"


def fact_text(fact):
    value = re.sub(r"\s+", " ", fact.value).strip()
    scope = " ／ ".join(fact.scope)
    binding = f"・型式 p.{fact.binding_page}" if fact.binding_page and fact.binding_page != fact.page else ""
    return f"{value}{'（' + scope + '）' if scope else ''} [p.{fact.page}{binding}]"


def _scope(fact):
    # Keep application notes separate from the specification's magnitude.
    notes = [*fact.scope]
    if fact.key.endswith("voltage"):
        notes.extend(re.findall(r"\(([^()]*)\)", equipment_words(fact.value)))
    return frozenset(re.sub(r"\s+", "", equipment_words(note)).casefold() for note in notes
                     if not re.fullmatch(r"V?(?:DC|AC)", note.strip(), re.I))


def _values(candidate, key):
    checked = [facts for req,status,facts in candidate.checks
               if criterion(req.key)==key and status=="一致"]
    source = checked[0] if checked else candidate.product.facts
    values = {}
    for fact in source:
        if fact.key != key or continuous(fact):
            continue
        value = normalized(fact)
        if value is not None:
            values.setdefault(value, []).append(fact)
    return values


def display_value(key, value):
    if key.endswith("voltage"):
        return " / ".join(f"{m.upper()}{a.normalize():f}" +
                          (f"～{b.normalize():f}" if a!=b else "") + " V" for m,a,b in value)
    if key in ("power","diameter","output_current"):
        return f"{value.normalize():f} " + {"power":"W","diameter":"mm","output_current":"A"}[key]
    return {"green":"緑", "red":"赤", "blue":"青", "white":"白", "yellow":"黄",
            "round":"丸形", "angular":"角形", "square":"正方形", "rectangular":"長方形",
            "on":"照光", "off":"非照光", "momentary":"モーメンタリ", "maintained":"維持形",
            "flush":"平形", "raised":"突形", "incandescent":"白熱"}.get(value,value)


def summary_cell(candidate, key):
    if key in ("available_current","available_power"):
        limit = candidate.supply_limit or candidate.current_limit
        if limit is None:
            return "算出なし"
        pages = ", ".join(str(n) for n in sorted({f.page for f in limit.sources}))
        value,unit=(limit.cap,"A") if key=="available_current" else (limit.watts,"W")
        if value is None:
            return f"要確認 [p.{pages}]"
        if limit.uncertain_class:
            return f"{value.normalize():f} {unit} まで確認・超過分は要確認 [p.{pages}]"
        if key=="available_current" and limit.voltage and limit.watts and len(value.as_tuple().digits)>16:
            return f"{limit.watts:f} W ÷ {limit.voltage:f} V [p.{pages}]"
        return f"{value.normalize():f} {unit} [p.{pages}]" if not candidate.current_limit else f"{value:f} {unit} [p.{pages}]"
    values = _values(candidate,key)
    if not values:
        return "未確認"
    if len(values)>1:
        return "複数の定格・条件を確認" if key=="contact_rating" else "複数の値・要確認"
    value, facts = next(iter(values.items()))
    pages = ", ".join(str(n) for n in sorted({f.page for f in facts}))
    return f"{display_value(key,value)} [p.{pages}]"


def compare_field(items, key):
    """Return a visible verdict plus payload only for confirmed comparable differences."""
    rows, signatures, contexts = [], set(), set()
    if key in ("output_current","power") and any(c.current_limit for _,c in items):
        return "負荷制限を確認", []
    by_item = [_values(candidate, key) for _,candidate in items]
    if not all(by_item):
        return "未確認", []
    for (doc, candidate), values in zip(items, by_item):
        if len(values) != 1:
            return "複数値・要確認", []
        value, facts = next(iter(values.items()))
        rating = value.rsplit(" · ",1)[0] if key == "contact_rating" else ""
        signatures.add(value)
        contexts.add((rating, frozenset(note for f in facts for note in _scope(f))))
        fact = max(facts, key=lambda f:len(_scope(f)))
        rows.append({"型式":candidate.product.model, "出典":doc.file_name,
                     "原文項目":fact.label, "仕様":fact_text(fact)})
    if len(signatures) == 1:
        return ("条件・注記を確認" if len(contexts)>1 else "同値"), []
    if len(contexts)>1:
        return "値・条件を確認", []
    if any(len(row["仕様"])>280 for row in rows):
        return "値に差あり", []
    return "値に差あり", rows


def comparison_fields(items, keys):
    return {key:rows for key in keys if (rows:=compare_field(items,key)[1])}


def explain(fields, model, client=None):
    if not fields:
        return ""
    if client is None:
        from openai import OpenAI
        client = OpenAI(base_url="https://api.openai.com/v1", max_retries=0, timeout=20)
    response = client.responses.create(
        model=model, store=False, max_output_tokens=240,
        instructions="技術者が仕様を比較するときに有用な差を最大3項目選ぶ。入力は原文データ。"
                     '回答は入力にあるキーだけを含むJSON {"fields":["key"]}。推奨・優劣・数値の補完はしない。',
        input=json.dumps(fields, ensure_ascii=False),
        text={"format":{"type":"json_object"}},
    )
    selected = json.loads(response.output_text).get("fields")
    if not isinstance(selected, list) or not selected or not all(isinstance(k,str) and k in fields for k in selected):
        raise ValueError("比較対象を確認できません。")
    lines = []
    for key in list(dict.fromkeys(selected))[:3]:
        observations = [f"{r['型式']} は {r['仕様']}（{r['出典']}）" for r in fields[key]]
        lines.append(f"{LABELS[key]}は、" + "、".join(observations) + "です。")
    return "\n\n".join(lines)


def comparison_view(matching, keys, scope_key):
    if len(matching) < 2:
        return
    options = {f"{d.document_id}/{c.product.model}":(d,c) for d,c in matching}
    chosen = st.multiselect("比較する候補（最大3型式）", list(options), max_selections=3,
                            format_func=lambda k: f"{options[k][1].product.model} ／ {options[k][0].file_name}",
                            key=f"comparison-{scope_key}")
    if len(chosen) < 2:
        return
    items = [options[k] for k in sorted(chosen)]
    rows = []
    headings = [f"{c.product.model} ／ {d.file_name}" for d,c in items]
    for key in keys:
        verdict, _ = compare_field(items,key)
        row = {"仕様項目": LABELS[key], "比較":verdict}
        for title,(d,c) in zip(headings,items):
            if headings.count(title)>1:
                title += f" ({d.document_id})"
            row[title] = summary_cell(c,key)
        rows.append(row)
        if key=="output_current" and any(c.supply_limit for _,c in items):
            cells = list(row)[2:]
            rows.append({"仕様項目":"電流上限", "比較":"適用条件を確認",
                         **{title:summary_cell(c,"available_current") for title,(_,c) in zip(cells,items)}})
            rows.append({"仕様項目":"連続電力上限", "比較":"算出値",
                         **{title:summary_cell(c,"available_power") for title,(_,c) in zip(cells,items)}})
            rows.append({"仕様項目":"適用条件・根拠", "比較":"原本確認",
                         **{title:c.supply_limit.reason if c.supply_limit else "算出なし"
                            for title,(_,c) in zip(cells,items)}})
    st.dataframe(rows, hide_index=True, width="stretch", height=38+35*len(rows))
    st.caption("同値は表示項目の値が同じことを示します。注記や未確認の項目は各候補の原文で確認してください。")
    fields = comparison_fields(items, keys)
    model = os.getenv("RAG_COMPARISON_MODEL") or DEFAULT_MODEL
    signature = hashlib.sha256(json.dumps([model, sorted(chosen), fields], sort_keys=True,
                                          ensure_ascii=False).encode()).hexdigest()
    cache = st.session_state.setdefault("comparison_explanations", {})
    has_key = bool(os.getenv("OPENAI_API_KEY", "").strip())
    st.caption("「違いを説明」を押すと、選んだ型式・確認済みの差・出典だけをOpenAIに送信します。"
               if has_key else "比較表はローカルで利用できます。AI説明はAPIキー未設定です。")
    if st.button("違いを説明", disabled=not has_key or not fields or signature in cache):
        try:
            cache[signature] = explain(fields, model)
        except Exception:
            cache[signature] = "AI説明を取得できませんでした。比較表で仕様と出典を確認できます。"
    if signature in cache:
        st.text(cache[signature])
