"""Streamlit view for condition-based selection within the current document scope."""
from __future__ import annotations

import csv
from decimal import Decimal
import io

import pymupdf
import streamlit as st

from .selection import LABELS, Request, compare, criterion, continuous, product_watts
from .comparison import comparison_view, summary_cell
from .equipment_form import BUTTON_FIELDS, POWER_FIELDS, equipment_form
from .selection_catalog import POWER, select_equipment
from .categories import UNCATEGORIZED


def browse_equipment(service, documents, family):
    documents = [d for d in documents if d.category in (family, UNCATEGORIZED)]
    with st.spinner("登録資料の型式と仕様を確認しています…"):
        _, catalog, unchecked = select_equipment(service, documents, Request(family, [], [], browse=True))
    request = equipment_form(family, [c.product for _, c in catalog if c.product.facts])
    if not documents:
        st.info("この機器の種類で検索できる資料がありません。「資料一覧」で登録と分類を確認してください。")
        return
    rows = [(doc, compare(request, c.product)) for doc, c in catalog]
    description = "・".join([family, *(condition_label(c) for c in request.conditions), *request.unresolved])
    selection_view(service, documents, description, (request, rows, unchecked))


def preview_page(service, doc, number):
    path=service.document_path(doc.document_id)
    if path:
        try:
            with pymupdf.open(path) as pdf:
                page=pdf[number-1]
                pixmap=page.get_pixmap(matrix=pymupdf.Matrix(1.5,1.5),alpha=False)
                st.image(pixmap.tobytes("png"),caption=f"{doc.file_name} ／ PDF物理ページ {number}")
        except (ValueError,RuntimeError,OSError,IndexError):
            st.error("この原本ページを開けませんでした。")


def condition_label(req):
    if req.key=="contact_rating":
        return f"接点定格 {req.value}"
    if req.key=="diameter":
        return f"取付穴径 {Decimal(req.value).normalize():f} mm"
    if req.key.endswith("voltage") and req.mode:
        number = req.value + (f"～{req.high}" if req.high else "")
        return LABELS[criterion(req.key)] + " " + req.mode.upper() + (number+" V" if number else "")
    if criterion(req.key) in ("power","output_current"):
        unit = " W" if criterion(req.key)=="power" else " A"
        if req.relation=="範囲":
            return f"{req.label} {req.value}～{req.high}{unit}"
        prefix="（いずれかを供給）" if req.load and req.alternatives else ""
        return req.label + prefix + " " + " または ".join(v+unit for v in (req.value,*req.alternatives)) + (
            req.relation if req.relation in ("以上","以下") else "")
    return f"{LABELS[criterion(req.key)]} {req.original}"


def selection_view(service, documents, text, result):
    request,results,unchecked=result
    if request.conditions:
        st.caption("照合条件　" + " ／ ".join(condition_label(c) for c in request.conditions))
    if request.family==POWER:
        st.caption("定格出力容量は資料の容量区分です。連続負荷で絞る場合は「必要電力」を指定してください。電力上限は計算値です。")
    if any(c.key == "operating_input_voltage" for c in request.conditions):
        st.caption("動作範囲での絞り込みです。定格外での使用可否や負荷制限は原本で確認してください。")
    if any(c.load for c in request.conditions) and not any(c.key.endswith("input_voltage") for c in request.conditions):
        st.caption("入力未指定のため定格で比較しています。入力条件で使える電流・電力は未確認です。")
    if any(c.load and c.relation in ("以下","範囲") for c in request.conditions):
        st.caption("必要負荷の範囲・上限は、最大負荷を供給できるかで判定します。")
    if request.unresolved:
        st.warning("未確認の指定　"+" ／ ".join(request.unresolved))
        if request.family == POWER:
            st.caption("入力・出力と単位を明記するか、「DC電源」で条件を選択してください。例　入力AC200 V、出力DC24 V、30 W以上")
    matching=[item for item in results if item[1].status=="条件一致"]
    pending=[item for item in results if item[1].status=="要確認" and item[1].product.facts]
    excluded=[item for item in results if item[1].status=="対象外"]
    st.write(f"条件一致 {len(matching)}件　要確認 {len(pending)}件　対象外 {len(excluded)}件")
    limited = [(doc,c) for doc,c in excluded if c.supply_limit
               and all(r.load for r,status,_ in c.checks if status!="一致")]
    if limited and not matching:
        # Surface the nearest failed load first, without changing a verdict.
        power=any(r.load and r.key=="power" for r in request.conditions)
        def ceiling(item):
            bound=item[1].supply_limit
            return (bound.watts if power else bound.cap) or Decimal(0)
        limited.sort(key=ceiling,reverse=True)
        excluded=limited+[item for item in excluded if item not in limited]
        for doc,c in limited[:3]:
            st.caption(f"必要負荷で対象外　{c.product.model} ／ {doc.file_name}　{c.supply_limit.reason}")
    fields = POWER_FIELDS if request.family == POWER else BUTTON_FIELDS
    if matching or pending:
        rows=[]
        limits = any(c.supply_limit for _,c in [*matching,*pending])
        for doc,c in [*matching, *pending]:
            row={"判定":c.status, "メーカー":doc.manufacturer or "未登録", "候補型式":c.product.model}
            for key in fields:
                if key not in ("light_source", "profile", "lamp_frequency"):
                    row[LABELS[key]] = summary_cell(c, key)
                if key=="output_current" and limits:
                    row["電流上限"] = summary_cell(c,"available_current")
                    row["電力上限"] = summary_cell(c,"available_power")
                    if any(r.load and r.alternatives for r in request.conditions):
                        row["供給できる選択肢"]=supported_options(c)
                    row["手配候補"] = "追加可" if c.orderable else "要確認"
            if pending:
                missing = [req.label for req,status,_ in c.checks if status=="未確認"]
                if c.supply_limit and c.supply_limit.cap is None:
                    missing.append("負荷制限・適用条件")
                row["要確認の項目"] = (" ／ ".join([*missing,*request.unresolved]) or "型式・適用範囲") if c.status=="要確認" else ""
            row["根拠資料"]=doc.file_name
            rows.append(row)
        st.dataframe(rows,hide_index=True,width="stretch")
        comparison_view(matching, fields, request.family)
    if not matching:
        st.info("全条件を確認できた候補はありません。手配型式未確定です。")
    groups={k:v for k,v in (("条件一致",matching),("要確認",pending),("対象外",excluded)) if v}
    if groups:
        group=st.radio("詳細を確認する候補",list(groups),horizontal=True)
        items=groups[group]
        doc,c=items[st.selectbox("候補型式・出典",range(len(items)),
            format_func=lambda i:f"{items[i][1].product.model}　／　{items[i][0].file_name}")]
        pages=set()
        if c.supply_limit:
            pages.update(f.page for f in c.supply_limit.sources)
            (st.warning if c.current_limit else st.caption)(c.supply_limit.reason)
            if supported_options(c):
                st.write("供給できる選択肢　"+supported_options(c))
            if c.supply_limit.partial and c.status=="条件一致":
                st.caption("指定仕様の一致のみ。実負荷の上限は要確認のため手配候補に追加できません。")
        if request.unresolved:
            st.caption("未確認の条件は原本で確認してください。手配候補には追加できません。")
        evidence=[]
        details = [(condition_label(req), status, [f for f in facts if f.key==criterion(req.key)])
                   for req,status,facts in c.checks]
        if c.current_limit:
            details.extend(("入力別の負荷制限","適用条件",[f]) for f in c.current_limit.sources if f.rule)
        for key in fields:
            if not any(criterion(req.key) == key for req,_,_ in c.checks):
                facts = [f for f in c.product.facts if f.key == key and not continuous(f)]
                if facts:
                    details.append((LABELS[key], "参考", facts))
        extra_limits=[f for f in c.product.facts if continuous(f) or f.key=="limit_w"]
        if extra_limits:
            details.append(("出力電力の上限","原本記載",extra_limits))
        for key,label in (("limit_a","出力電流の上限"),("limit_unknown","負荷制限・適用条件")):
            constraints=[f for f in c.product.facts if f.key==key]
            if constraints:
                details.append((label,"未確認" if key=="limit_unknown" else "原本記載",constraints))
        for key,label in (("order_code","注文番号"),("input_phase","入力相数"),("input_reference","入力条件（定格未確定）")):
            extra = [f for f in c.product.facts if f.key==key]
            if extra:
                details.append((label,"原本記載",extra))
        for condition,status,facts in details:
            for f in facts or [None]:
                source=""
                if f:
                    source=f"p.{f.page}"
                    pages.add(f.page)
                    if f.binding_page and f.binding_page!=f.page:
                        source+=f"（型式対応 p.{f.binding_page}）"
                        pages.add(f.binding_page)
                bound=f and f.key in ("limit_a","limit_w") and f.scope
                evidence.append({"指定条件・項目":condition,"判定":status,"原文の項目":f.label if f else "",
                    "原文の値":f.scope[0] if bound else f.value if f else "記載を確定できず",
                    "適用条件":"連続上限 "+f.value if bound else " ／ ".join(f.scope) if f else "",
                    "PDF物理ページ":source})
        if evidence: st.dataframe(evidence,hide_index=True,width="stretch")
        p=c.product
        orderable=c.orderable
        if not orderable: st.caption("手配型式未確定")
        if p.order_page: pages.add(p.order_page)
        if p.separate_order: pages.update(a.page for a in p.parts)
        # Exact code in another original is a separate reference. Never add its
        # accessories to an order or use them to prove missing selection criteria.
        references=[(d,x.product.parts) for d,x in results if x.product.model==p.model and x.product.parts]
        if references:
            with st.expander("同一品番を明記した構成表"):
                for ref,parts in references:
                    st.text(ref.file_name+"　"+" + ".join(f"{a.code} × {a.quantity}" for a in parts)+f"　p.{parts[0].page}")
                    if st.toggle("構成表の原本を表示",key=f"sel-bom-{ref.document_id}-{p.model}"):
                        preview_page(service,ref,parts[0].page)
        if pages:
            n=st.selectbox("根拠のPDF物理ページ",sorted(pages),key=f"sel-page-{doc.document_id}-{p.model}")
            if st.toggle("根拠ページを表示",key=f"sel-show-{doc.document_id}-{p.model}"):
                preview_page(service,doc,n)
        if orderable:
            qty=st.number_input("必要な機器の台数",min_value=1,max_value=10000,step=1)
            if st.button("選定一覧に追加"):
                order_code = next((f.value for f in p.facts if f.key=="order_code"),p.model)
                lines=[(order_code,1,p.order_page)] if p.order_page else [(a.code,a.quantity,a.page) for a in p.parts]
                rows=[
                    {"選定機器":p.model,"手配型式":code,"必要個数":qty*per,"選定条件":text,
                     "照合項目":" ／ ".join(condition_label(r) for r in request.conditions),
                     "負荷制限":c.supply_limit.reason if c.supply_limit else "",
                     **({"供給できる選択肢":supported_options(c)} if supported_options(c) else {}),
                     **({"定格出力電流":summary_cell(c,"output_current"),"定格出力容量":summary_cell(c,"power"),
                         "電流上限":summary_cell(c,"available_current"),"電力上限":summary_cell(c,"available_power")}
                        if request.family==POWER else {}),
                     "資料":doc.file_name,"手配根拠":f"p.{page}","仕様根拠":", ".join(f"p.{n}" for n in sorted(pages))}
                    for code,per,page in lines]
                save_selection(st.session_state.setdefault("selected_equipment",{}),doc.document_id,c,rows)
    if unchecked:
        st.caption("型式と仕様の対応が未確定の資料　"+" ／ ".join(unchecked))
    with st.expander("資料探索を続ける"):
        sources={d.document_id:d for d in documents}
        identifier=st.selectbox("探索する原本",list(sources),format_func=lambda k:sources[k].file_name)
        original=sources[identifier]
        page=st.number_input("PDF物理ページ",1,original.page_count,key=f"explore-page-{identifier}")
        if st.toggle("選んだ原本を開く",key=f"explore-open-{identifier}"):
            preview_page(service,original,page)


def selection_identity(candidate):
    """Use typed conditions. Keep the original text for display only."""
    voltage=candidate.supply_limit.voltage if candidate.supply_limit else None
    terms=set()
    for r,_,_ in candidate.checks:
        key=criterion(r.key)
        if r.load:
            values=tuple(Decimal(x) for x in (r.value,*r.alternatives,r.high) if x)
            if voltage and key=="output_current":
                values=tuple(product_watts(voltage,x) for x in values)
                key="power"
            # A range and an order for its maximum have the same feasibility,
            # but not the same purpose. Only alternatives are unordered.
            if r.high:
                terms.add(("range",key,values))
            else:
                terms.add(("maximum" if r.relation=="以下" else "load",key,frozenset(values)))
        elif key in ("power","output_current","diameter") or key.endswith("voltage"):
            values=frozenset(Decimal(v) for v in (r.value,*r.alternatives) if v)
            terms.add(("rating",key,r.mode,r.relation or "=",values,Decimal(r.high) if r.high else None))
        else:
            terms.add((key,r.value))
    return frozenset(terms)


def save_selection(saved,document_id,candidate,rows):
    if not candidate.orderable:
        return
    key=(document_id,candidate.product.model,selection_identity(candidate))
    previous=saved.get(key)
    if previous and [x["手配型式"] for x in previous]==[x["手配型式"] for x in rows]:
        # Preserve the original wording, basis and alternatives as one snapshot.
        rows=[dict(old,必要個数=new["必要個数"]) for old,new in zip(previous,rows)]
    saved[key]=rows


def supported_options(candidate):
    limit=candidate.supply_limit
    if candidate.status!="条件一致" or not limit:
        return ""
    options=[]
    for req,status,_ in candidate.checks:
        if not (req.load and req.alternatives and status=="一致"):
            continue
        unit="A" if req.key=="output_current" else "W"
        for n in sorted({Decimal(v) for v in (req.value,*req.alternatives)}):
            watts=product_watts(limit.voltage,n) if unit=="A" and limit.voltage else n
            if limit.watts is not None and watts<=limit.watts:
                options.append(f"{n.normalize():f} {unit}")
    return " ／ ".join(dict.fromkeys(options))


def selection_csv(entries):
    """Export exactly the saved rows. Treat all document/user text as text in spreadsheets."""
    buf=io.StringIO(newline="")
    fields=list(dict.fromkeys(key for row in entries for key in row))
    writer=csv.DictWriter(buf,fieldnames=fields)
    writer.writeheader()
    for row in entries:
        writer.writerow({key:("'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v)
                         for key,v in row.items()})
    return buf.getvalue().encode("utf-8-sig")


def selected_equipment_view(documents):
    saved=st.session_state.get("selected_equipment",{})
    ids={doc.document_id for doc in documents}
    entries=[row for key,rows in saved.items() if key[0] in ids for row in rows]
    if entries:
        st.markdown("#### 選定一覧")
        st.caption("追加時の選定条件と出典を保持します。現在の検索条件とは独立しています。")
        st.dataframe(entries,hide_index=True,width="stretch")
        st.download_button("選定一覧をCSVで保存",selection_csv(entries),"selection.csv","text/csv",on_click="ignore")
        if st.button("表示中の選定をクリア"):
            st.session_state.selected_equipment = {
                key: rows for key, rows in saved.items() if key[0] not in ids
            }
            st.rerun()
