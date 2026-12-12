from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from panel_rag.categories import filename_category
from panel_rag.lexical import identifiers, terms
from panel_rag.models import DocumentRecord
from panel_rag.selection import Fact, Product, compare, parse_request, is_selection_query
from panel_rag.selection_catalog import BUTTON, POWER, component_list, read_catalog


@pytest.mark.parametrize("word",["押釦","押し釦","押ボタン","押しボタン"])
def test_button_aliases_preserve_qualifiers(word):
    assert filename_category("照光"+word+".pdf")==BUTTON
    assert terms("照光"+word)==terms("照光押しボタン")
    assert terms("非常停止"+word)!=terms("照光"+word)
    assert parse_request("φ22、緑、1a1bの照光"+word+"。照光はDC24V").unresolved==[]


@pytest.mark.parametrize("text",[
    "DC24出力、AC100入力のDC電源","AC100入力 DC24出力のDC電源",
    "入力電圧 AC100V 出力電圧 DC24Vの電源","ＤＣ２４ 出力、ＡＣ１００ 入力の電源",
    "入力電圧100 VAC、24VDC出力の電源",
])
def test_voltage_roles_without_model(text):
    r=parse_request(text)
    assert not r.unresolved
    assert {(c.key,c.mode,c.value) for c in r.conditions}=={("input_voltage","ac","100"),("output_voltage","dc","24")}
    assert not identifiers("AC100入力 DC24出力")
    assert "dc24-r2" in identifiers("DC24-R2")
    assert is_selection_query(text)


def power(current="2 A"):
    return Product("FA-22",POWER,[Fact("input_voltage","90 to 264 VAC / 120 to 350 VDC","Input",2),
                     Fact("output_voltage","24 V","Output Voltage (VDC)",1),
                     Fact("output_current",current,"Rated output current",1)])


def test_constraints_must_hold_on_one_model():
    r=parse_request("AC100入力 DC24出力の電源、2 A以上")
    assert compare(r,power()).status=="条件一致"
    assert compare(r,power("1.99 A")).status=="対象外"
    other=power()
    other.facts=other.facts[:1]
    assert compare(r,other).status=="要確認"
    other.facts=power().facts[1:]
    assert compare(r,other).status=="要確認"
    assert compare(parse_request("AC270入力 DC24出力の電源"),power()).status=="対象外"
    assert compare(parse_request("AC100入力 DC24出力の電源、屋外防水"),power()).status=="要確認"
    assert not is_selection_query("FA-22の出力電圧はDC24Vですか？")
    assert is_selection_query("DC24出力、AC100入力の電源 IP65")


def test_cannot_infer_dc_or_use_contact_voltage_for_lamp():
    p=power()
    p.facts[1]=Fact("output_voltage","24 V","Output Voltage",1)
    assert compare(parse_request("DC24出力の電源"),p).status=="要確認"
    b=Product("LP-5",BUTTON,[Fact("contact_voltage","24 VDC","contact rating",1)])
    assert compare(parse_request("押釦、照光はDC24V"),b).status=="要確認"
    assert compare(parse_request("DC24出力の電源、2 A以上"),power("2 A / 230 VAC")).status=="要確認"


def test_additive_parts_require_explicit_unambiguous_composition():
    parts=component_list("AB-123 + 2 × PX-11 + AB-123",7)
    assert [(p.code,p.quantity,p.page) for p in parts]==[("AB-123",2,7),("PX-11",2,7)]
    assert not component_list("AB-123 or AB-124 + PX-11",7)
    assert not component_list("AB-123 + accessories as needed",7)


def make_sheet(path, rows):
    with pymupdf.open() as doc:
        page=doc.new_page()
        for i,(label,value) in enumerate(rows):
            page.insert_text((40,40+18*i),label)
            if value: page.insert_text((240,40+18*i),value)
        doc.save(path)


def test_split_order_proof_from_new_pdf(tmp_path):
    path=tmp_path/"sheet.pdf"
    make_sheet(path,[("Product datasheet","LK-123"),("Product or component type","Illuminated push-button"),
        ("Mounting diameter","22 mm"),("Type of operator","Spring return"),("Operator Color","Green"),
        ("Contacts type and composition","1 NO + 1 NC"),("Lamp voltage","24 V DC"),
        ("Order all components separately",""),("Bill of materials",""),("LK-123 = OP-11 + 2 x CT-12 + LED-24","")])
    p,=read_catalog(path,"test",BUTTON)
    r=parse_request("φ22、緑、モーメンタリ、1a1bの照光押釦。照光はDC24V")
    assert compare(r,p).status=="条件一致"
    assert p.separate_order and not p.order_page
    assert [(a.code,a.quantity) for a in p.parts]==[("OP-11",1),("CT-12",2),("LED-24",1)]


def test_different_model_heading_breaks_ownership(tmp_path):
    path=tmp_path/"multi.pdf"
    make_sheet(path,[("Product datasheet","LX-10"),("Product or component type","Illuminated push-button"),
                     ("LX-20",""),("Lamp voltage","24 V DC")])
    assert not read_catalog(path,"test",BUTTON)


def test_generic_contact_sheet_voltage_cannot_power_the_lamp(tmp_path):
    path = tmp_path / "mixed.pdf"
    make_sheet(path, [("Product datasheet", "BY-62"), ("Item", "Pushbutton"),
                      ("Bulb Type", "LED illuminated"), ("Voltage Rating", "24 V DC"),
                      ("Contact rating", "24 V DC")])
    product, = read_catalog(path, "mixed-rating", BUTTON)
    assert compare(parse_request("押し釦、照光はDC24V"), product).status == "要確認"


def test_negated_colour_is_not_evidence_of_selected_colour():
    product = Product("BY-62", BUTTON, [Fact("color", "Any colour except green", "Operator Color", 1)])
    assert compare(parse_request("緑の押釦"), product).status == "要確認"


def test_rated_current_requires_the_matching_input_condition():
    product = power()
    product.facts[-1] = Fact("output_current", "2 A", "Rated current", 2, ("at 200 to 240 VAC",))
    for volts, status in [(100, "要確認"), (230, "条件一致")]:
        request = parse_request(f"AC{volts}入力 DC24出力の電源、2 A以上")
        assert compare(request, product).status == status


def test_selection_ui_tracks_scope_and_quantity(tmp_path):
    path=tmp_path/"manual.pdf"
    make_sheet(path,[("Product datasheet","LX-10"),("Complete illuminated pushbutton",""),
                     ("Product or component type","Illuminated push-button"),("Lamp voltage","24 V DC")])
    doc=DocumentRecord("one","test","manual.pdf",1,1,"today",BUTTON)
    class Service:
        def list_documents(self): return [doc]
        def document_path(self,_): return path
    settings=SimpleNamespace(llm_provider="extractive",embedding_model="test",top_k=5,min_relevance_score=.72)
    st.cache_resource.clear()
    with patch("panel_rag.bootstrap.build_service",return_value=(Service(),settings)):
        app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"streamlit_app.py"),default_timeout=30).run()
        app.text_input(key="question").set_value("押し釦、照光はDC24V").run()
        next(b for b in app.button if b.label=="候補を検索").click().run()
        next(n for n in app.number_input if n.label=="必要な機器の台数").set_value(3).run()
        next(b for b in app.button if b.label=="選定一覧に追加").click().run()
        assert any("必要個数" in d.value and d.value["必要個数"].tolist()==[3] for d in app.dataframe)
        app.text_input(key="question").set_value("").run()
        assert not any(b.label=="選定一覧に追加" for b in app.button)
        assert not app.exception
    st.cache_resource.clear()
