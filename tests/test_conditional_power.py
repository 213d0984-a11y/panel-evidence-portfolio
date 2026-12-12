"""Model-bound load limits, missing evidence, and independent selection formats."""
from decimal import Decimal
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from panel_rag.selection import Fact, Product, compare, parse_request, is_selection_query
from panel_rag.selection_catalog import POWER, BUTTON, CODE
from panel_rag.comparison import summary_cell, comparison_fields
from panel_rag.power_tables import summary_outputs, order_rows, matrix_evidence, manual_outputs
from panel_rag.models import DocumentRecord
from test_selection import make_sheet


def device(note="Load ≤ 75% at 96-110 V DC",rating="4 A"):
    return Product("QY-14",POWER,[
        Fact("rated_input_voltage","100 to 240 VAC","Rated input",1),
        Fact("operating_input_voltage","85 to 264 VAC / 96 to 370 VDC","Operating input",4,(note,)),
        Fact("output_current",rating,"Rated output current",2),
        Fact("power","96 W","Rated power",2),
        Fact("output_voltage","24 VDC","Output voltage",2)],order_page=2)


@pytest.mark.parametrize("input_v,amps,status",[
    ("DC95",3,"対象外"),("DC96",3,"条件一致"),("DC96",3.01,"対象外"),
    ("DC105",4,"対象外"),("DC110",3,"条件一致"),("DC110",4,"対象外"),
    ("DC111",4,"条件一致"),("AC100",4,"条件一致"),("AC200",4,"条件一致"),
    ("DC108～115",4,"対象外")])
def test_inclusive_load_window_and_supply_type(input_v,amps,status):
    q=parse_request(f"動作範囲{input_v}V、DC電源 24V 96W {amps}A以上")
    assert not q.unresolved
    p=device()
    c=compare(q,p)
    assert c.status==status
    if c.current_limit:
        assert c.current_limit.cap==Decimal("3")
        assert {f.page for f in c.current_limit.sources}=={2,4}
        assert "75%" in c.current_limit.reason
        assert summary_cell(c,"available_current").startswith("3 A")
        assert summary_cell(c,"output_current").startswith("4 A")


@pytest.mark.parametrize("note",["Load ≤ 80% at high ambient temperature","Load ≤ 70% at 96-110 V",
                                 "Derate with horizontal mounting", "負荷率は取付方向により異なる",
                                 "Load ≤ 70% at 100 V DC below 40°C", "Load ≤ 150% at 100V DC"])
def test_unresolved_derating_is_not_a_match(note):
    c=compare(parse_request("動作範囲DC100Vの電源 1A以上"),device(note))
    assert c.status=="要確認" and c.current_limit.cap is None
    assert "p.4" in c.current_limit.reason


def test_different_model_never_inherits_limit_and_conflicts_are_pending():
    first,other=device(),device("")
    other.model="XM-71"
    q=parse_request("動作範囲DC100Vの電源 4A以上")
    assert compare(q,first).status=="対象外"
    assert compare(q,other).status=="条件一致"
    first.facts.append(Fact("output_current","6 A","Rated",8))
    assert compare(q,first).status=="要確認"
    first.facts=[f for f in first.facts if f.key!="output_current"]
    assert compare(q,first).status=="要確認"


def test_limit_annotation_variants_and_no_explanation_of_unqualified_rating():
    q=parse_request("動作範囲DC100Vの電源 2A以上")
    a=compare(q,device("DC100～110V時は負荷率50%以下"))
    b=compare(q,device("Load <= 75% at DC96 to 110V"))
    assert a.current_limit.cap==2 and b.current_limit.cap==3
    assert not comparison_fields([(None,a),(None,b)],["output_current"])


def test_temperature_and_mounting_details_block_order_until_confirmed():
    for extra in ["周囲温度50℃","横向き取付"]:
        q=parse_request("DC電源 出力24V 2A以上 "+extra)
        assert q.unresolved and compare(q,device()).status=="要確認"


@pytest.mark.parametrize("expr",["30～60W","30W～60W","0.03kW～60W","30 W から 60 W","30W以上 60W以下"])
def test_inclusive_capacity_range_is_not_a_list(expr):
    p=device()
    q=parse_request("DC電源 出力24V "+expr)
    assert not q.unresolved
    for n in [29,30,45,60,61]:
        p.facts[3]=Fact("power",f"{n} W","Rated",3)
        assert (compare(q,p).status=="条件一致")== (30<=n<=60)
        assert (compare(parse_request("DC電源 30/60W"),p).status=="条件一致")== (n in [30,60])
    assert parse_request("DC電源 60～30W").unresolved


def test_shape_and_supply_shorthands():
    for shape in ["丸形","丸型","円形"]:
        q=shape+"の押し釦"
        assert is_selection_query(q)
        p=Product("AA-7",BUTTON,[Fact("shape","Round","Shape",1)])
        assert compare(parse_request(q),p).status=="条件一致"
        assert compare(parse_request("角形の押し釦"),p).status=="対象外"
    assert parse_request("電源 出力24V 2A以上").unresolved
    assert not parse_request("DC電源 出力24V 2A以上").unresolved


def table(rows):
    coords=[SimpleNamespace(cells=[(i*20,j*10,(i+1)*20,(j+1)*10) if value is not None else None
                                    for i,value in enumerate(row)]) for j,row in enumerate(rows)]
    return SimpleNamespace(extract=lambda:rows,rows=coords)


def test_summary_requires_model_column_and_same_voltage():
    t=table([["MODEL","XT-1","XT-2","XT-3"],["DC OUTPUT","12V 3A","24V 2A","48V 1A"]])
    products={k:Product(k,POWER,[Fact("output_voltage","24 V","VOLTAGE[V]",4)]) for k in t.extract()[0][1:]}
    summary_outputs(t,4,products)
    q=parse_request("DC電源 24V")
    assert [compare(q,p).status for p in products.values()]==["要確認","条件一致","要確認"]
    t.rows[1].cells[2]=(20,10,60,20)
    products["XT-2"].facts.pop()
    summary_outputs(t,4,products)
    assert compare(q,products["XT-2"]).status=="要確認"


def test_order_table_uses_only_real_merged_cells():
    t=table([["Output voltage","Output current","Description","Order #"],
             ["12 V DC","1A","VT-11","176001"],[None,"3A","VT-12","176002"],
             [None,"5A","VT-13","176003"]])
    assert [p.model for p in order_rows(t,4)]==["VT-11"]
    t.rows[1].cells[0]=(0,10,20,30)
    p,q=list(order_rows(t,4))
    assert q.model=="VT-12" and q.facts[0].value=="12 V DC" and q.facts[2].value=="176002"


def test_matrix_without_title_requires_supply_schema_per_model():
    raw="MODEL INPUT OUTPUT DC VOLTAGE RATED CURRENT RATED POWER LINE REGULATION LOAD REGULATION"
    facts=[dict(model="TU-1",property=k) for k in ["input_voltage","output_voltage","output_current","power"]]
    assert matrix_evidence(raw,facts)==facts
    assert not matrix_evidence("sensor output 24 V DC",facts)
    assert not matrix_evidence(raw,[*facts[:3],dict(model="TU-2",property="power")])


def test_two_manual_headings_never_share_an_unqualified_current():
    def cell(x,y,s):
        return (x,y,x+70,y+8),s
    lines=[cell(5,5,"VK-89, VK-89-B User Manual"),cell(5,15,"Power supply"),
           cell(5,25,"Technical data"),cell(5,35,"Output voltage"),cell(85,35,"DC 48V"),
           cell(170,35,"Nominal"),cell(5,45,"Output current"),cell(85,45,"4.0 – 3.0A"),
           cell(170,45,"At +60°C ambient")]
    assert not list(manual_outputs(lines,2,CODE))
    lines.append(cell(5,150,"VK-89-B is the same as VK-89 but with a different output."))
    assert not list(manual_outputs(lines,2,CODE))
    lines[-1]=cell(5,150,"VK-89-B is the same as VK-89.")
    products=list(manual_outputs(lines,2,CODE))
    assert len(products)==2
    for p in products:
        assert compare(parse_request("DC電源 48V"),p).status=="条件一致"
        assert compare(parse_request("DC電源 48V 3A以上"),p).status=="要確認"
        assert not p.order_page


def test_uncertain_input_range_does_not_prove_a_nominal_input():
    p=Product("TX-80",POWER,[Fact("input_voltage","AC80 - 260 or DC100 - 370","INPUT / VOLTAGE[V]",3)])
    assert compare(parse_request("電源 定格入力AC120V"),p).status=="要確認"


def test_turning_illumination_off_clears_voltage(tmp_path):
    path=tmp_path/"fixture.pdf"
    make_sheet(path,[("Product datasheet","CX-41"),("Product or component type","Non-illuminated push-button")])
    d=DocumentRecord("d","dummy",path.name,1,1,"",BUTTON)
    service=SimpleNamespace(list_documents=lambda:[d],document_path=lambda _:path)
    settings=SimpleNamespace(llm_provider="extractive",embedding_model="local",top_k=5,min_relevance_score=.72)
    st.cache_resource.clear()
    with patch("panel_rag.bootstrap.build_service",return_value=(service,settings)):
        a=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"streamlit_app.py"),default_timeout=30).run()
        a.selectbox(key="equipment-kind").set_value("押し釦").run()
        lamp=f"filter-{BUTTON}-lamp_voltage"
        a.selectbox(key=lamp).set_value("DC24 V").run()
        a.selectbox(key=f"filter-{BUTTON}-illumination").set_value("非照光").run()
        assert not a.exception and not any(w.key==lamp for w in a.selectbox)
        assert any("条件一致 1件" in m.value for m in a.markdown)
        a.selectbox(key=f"filter-{BUTTON}-illumination").set_value("照光").run()
        assert a.selectbox(key=lamp).value is None
    st.cache_resource.clear()
