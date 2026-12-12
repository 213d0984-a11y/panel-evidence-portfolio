"""Independent sheet fixture and history invariants for continuous load selection."""
import csv
import io
from decimal import Decimal

import pytest
from panel_rag.selection import Fact, compare, parse_request, is_selection_query
from panel_rag.selection_ui import save_selection, selection_csv, selection_identity
from test_load_equivalence import supplied, check


@pytest.mark.parametrize("label,value",[
    ("Output power (continuous / peak)", "36 W / 60 W"),
    ("Continuous / Peak output power", "36 W / 60 W"),
    ("Output current (continuous / peak)", "3 A / 5 A"),
    ("Peak / Continuous output current", "5 A / 3000 mA"),
    ("Output power (peak / continuous)", "60 W / 0.036 kW"),
    ("Output power (continuous / peak)", "36 / 60 W"),
])
def test_mixed_limit_pdf(tmp_path,label,value):
    product=supplied(tmp_path,[(label,value)])
    for text,expected in [("必要電力37W",False),("必要電流3.1A",False),("必要電力36.01W",False),
                          ("必要電力36W",True),("必要電流3A",True)]:
        c=check(product,text)
        assert (c.status,c.orderable)==("条件一致" if expected else "対象外",expected)
        limit=c.supply_limit
        assert limit.cap==3 and limit.watts==36
        assert label in limit.reason and value in limit.reason and "p.1" in limit.reason


@pytest.mark.parametrize("label,value",[
    ("Output power (continuous / peak)", "36 W"),
    ("Peak / continuous output current", "5 A / 3 A / 2 A"),
    ("Output power (continuous / peak)", "36 W / 60 A"),
    ("Output power (continuous / peak)", "36 W / 60 W at 42 C"),
    ("Continuous / peak output power per channel", "36 W / 60 W"),
    ("Continuous and peak output power", "see next sheet"),
    ("Output power (peak / continuous)", "36 W / 60 W"),
])
def test_ambiguous_pair_cannot_release_order(tmp_path,label,value):
    p=supplied(tmp_path,[(label,value)])
    c=check(p,"必要電力37W")
    assert c.status=="要確認" and not c.orderable
    assert all(x in c.supply_limit.reason for x in (label,value,"p.1"))
    assert not check(p,"").orderable


def test_separate_peak_does_not_cap_continuous(tmp_path):
    p=supplied(tmp_path,[("Continuous output power","33 W"),("Peak output power","62 W")])
    assert check(p,"必要電流2.75A").orderable
    assert check(p,"必要電力33.01W").status=="対象外"


def test_conditional_limit_preserves_catalogue_browsing_only(tmp_path):
    p=supplied(tmp_path,[])
    p.facts.append(Fact("limit_unknown","32","MAX OUTPUT WATTAGE[W]",1,("ACIN 120V*2",)))
    assert check(p,"").status=="条件一致"
    assert check(p,"定格出力電流4A").status=="条件一致"
    for clause in ("必要電力35W","必要電流3A"):
        c=check(p,clause)
        assert c.status=="要確認" and not c.orderable


@pytest.mark.parametrize("expr",[
    "必要電力20～25W","必要電力20W以上25W以下","必要電力25W以下 20W以上",
    "必要電力20W以上 必要電力25W以下","0.025kW以下 必要電力20W以上",
    "必要20〜25W","必要電力25W以下 必要電力0.02kW以上",
    "必要電流2000mA以下 1A以上","必要電流1A以上2000mA以下","必要電流1A以上 必要電流2A以下",
])
def test_paired_bounds_keep_both_limits(tmp_path,expr):
    req=parse_request("DC電源 12V "+expr)
    assert not req.unresolved
    c=compare(req,supplied(tmp_path,[]))
    assert c.orderable
    amps="電流" in expr
    r,=[r for r in req.conditions if r.load]
    assert (r.relation,Decimal(r.value),Decimal(r.high))==("範囲",1 if amps else 20,2 if amps else 25)
    assert selection_identity(c)==selection_identity(check(c.product,"必要電流1～2A" if amps else "必要電力20～25W"))


@pytest.mark.parametrize("expr",[
    "必要電力25W以上 必要電力20W以下","必要電力0.02kW以下25W以上","20W以下 必要電力25W以上",
    "必要電流2A以上 必要電流1500mA以下","必要電流1500mA以下 2A以上","必要電力25～20W",
])
def test_reversed_bounds_block_order(tmp_path,expr):
    q="DC電源 12V "+expr
    req=parse_request(q)
    c=compare(req,supplied(tmp_path,[]))
    assert not c.orderable and c.status!="条件一致"
    assert any("上下限" in r for r in req.unresolved)
    assert is_selection_query(q)


@pytest.mark.parametrize("expr",[
    "定格容量48W以上 必要電力36W以下","必要電流2A以下 定格出力電流4A以上",
    "定格容量48W 必要電力20Wまたは40W",
])
def test_ratings_are_not_load_bounds(tmp_path,expr):
    c=check(supplied(tmp_path,[]),expr)
    assert c.orderable
    assert len([r for r,_,_ in c.checks if r.load and not r.high])==1


def test_history_keeps_distinct_ranges_and_updates_only_equivalents(tmp_path):
    p=supplied(tmp_path,[])
    saved={}
    for n,clause in enumerate(["必要電力24W","必要電力12～24W","必要電力18～24W",
                               "必要電力0.024kW以下 18W以上","必要電流1000～2000mA","必要電力0.024kW"],1):
        c=check(p,clause)
        assert c.orderable
        save_selection(saved,"ref",c,[{"選定条件":clause,"手配型式":p.model,"必要個数":n}])
    save_selection(saved,"ref",compare(parse_request("DC電源 12V 必要電力25W以上20W以下"),p),[])
    data=selection_csv([row for rows in saved.values() for row in rows])
    rows=list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    assert [(r["選定条件"],r["必要個数"]) for r in rows]==[
        ("必要電力24W","6"),("必要電力12～24W","5"),("必要電力18～24W","4")]


def test_sheet_to_streamlit_order_and_csv(tmp_path):
    from streamlit.testing.v1 import AppTest
    app=AppTest.from_string("""
import streamlit as st
from types import SimpleNamespace
from panel_rag.selection import compare, parse_request
from panel_rag.selection_ui import selection_view, selected_equipment_view
doc=SimpleNamespace(document_id='sheet',file_name='generated.pdf',manufacturer='',page_count=2)
text=st.session_state.query
req=parse_request(text)
c=compare(req,st.session_state.product)
selection_view(None,[doc],text,(req,[(doc,c)],[]))
selected_equipment_view([doc])
""",default_timeout=30)
    label="Output power (peak / continuous)"
    app.session_state["product"]=supplied(tmp_path,[(label,"60 W / 36 W")])
    def show(clause):
        app.session_state["query"]="DC電源 12V "+clause
        app.run()
        assert not app.exception and not app.error
        return [b for b in app.button if b.label=="選定一覧に追加"]
    def exported():
        shown=next(f.value for f in app.dataframe if "必要個数" in f.value)
        data=selection_csv([row for group in app.session_state["selected_equipment"].values() for row in group])
        rows=list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
        assert [{k:str(v) for k,v in r.items()} for r in shown.to_dict("records")]==rows
        return rows
    for n,clause in enumerate(["必要36W","必要12～36W","必要24～36W","必要電力36W以下 24W以上"],2):
        assert show(clause)
        detail=next(f.value for f in app.dataframe if "原文の項目" in f.value)
        fact=detail[detail["原文の項目"]==label].iloc[0]
        assert (fact["原文の値"],fact["適用条件"],fact["PDF物理ページ"])==("60 W / 36 W","連続上限 36 W","p.1")
        next(w for w in app.number_input if w.label=="必要な機器の台数").set_value(n).run()
        next(b for b in app.button if b.label=="選定一覧に追加").click().run()
    rows=exported()
    assert [(r["選定条件"],r["必要個数"]) for r in rows]==[
        ("DC電源 12V 必要36W","2"),("DC電源 12V 必要12～36W","3"),("DC電源 12V 必要24～36W","5")]
    for r in rows:
        assert r["仕様根拠"]==r["手配根拠"]=="p.1"
        assert "60 W / 36 W" in r["負荷制限"] and "36 W" in r["電力上限"] and "3 A" in r["電流上限"]
    for clause in ("必要電力36.01W","必要電流3.1A","必要電力35W以上 必要電力20W以下"):
        assert not show(clause) and exported()==rows
    app.session_state["product"]=supplied(tmp_path,[(label,"36 W only")])
    assert not show("必要電力37W") and exported()==rows
