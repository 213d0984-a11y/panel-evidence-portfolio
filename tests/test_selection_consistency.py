"""Generalized selection and comparison checks. No manufacturer IDs or benchmark data."""
import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from panel_rag import selection_catalog as catalog
from panel_rag.comparison import compare_field, comparison_fields, summary_cell
from panel_rag.selection import Fact, Product, Request, Requirement, compare, parse_request, normalized, matches
from panel_rag.selection_catalog import POWER, BUTTON, registered_catalog, read_catalog
from test_selection import make_sheet


def supply(*extra):
    return Product("QA-81", POWER, [
        Fact("output_voltage", "DC24 V", "Output", 1), Fact("power","0.06 kW","Rated power",1),
        Fact("output_current","2500 mA","Rated current",1), *extra])


@pytest.mark.parametrize("v", [84,85,90,100,200,240,264,265])
def test_both_input_paths_separate_nested_ranges(v):
    cell = Fact("rated_input_voltage","100 to 240 VAC (Voltage range: 85 to 264 VAC / 120 to 370 VDC)",
                "Rated Input Voltage",3)
    for key, text, lo, hi in [("rated_input_voltage","入力",100,240),("operating_input_voltage","動作範囲",85,264)]:
        structured = Request(POWER,[Requirement(key,text,str(v),"ac")],[])
        expected = "条件一致" if lo<=v<=hi else "対象外"
        for r in (parse_request(f"電源 AC{v}V{text}"),structured):
            c = compare(r,supply(cell))
            assert c.status == expected
            assert c.checks[0][2][0].key==key
            assert c.checks[0][2][0].page==3
            assert c.checks[0][2][0].value==cell.value


def test_range_never_proves_rating_and_vice_versa():
    rated = Fact("rated_input_voltage","100 to 240 VAC","Rated input",2)
    operating = Fact("input_voltage","85 to 264 VAC","Voltage range *3",6)
    for question in ["定格入力AC90V","AC200入力の電源","入力AC100V、出力DC24Vの電源"]:
        assert compare(parse_request(question),supply(operating)).status=="要確認"
    op = parse_request("許容入力電圧AC200Vの電源")
    assert compare(op,supply(rated)).status=="要確認"
    assert compare(op,supply(operating)).status=="条件一致"
    assert compare(parse_request("AC90入力の電源"),supply(rated,operating)).status=="対象外"
    conflict = Fact("operating_input_voltage","110 to 260 VAC","Operating input voltage",6)
    assert compare(parse_request("AC100入力の電源"),supply(rated,conflict)).status=="要確認"


def test_low_level_match_guard_rejects_unrelated_values():
    req = Requirement("input_voltage","入力","115","ac")
    for key,label in [("input_voltage","Input voltage range"),("input_voltage","Input tolerance"),
                      ("operating_input_voltage","Operating range"),("lamp_voltage","Lamp voltage")]:
        assert matches(req,Fact(key,"100 to 240 VAC",label,2)) is None


def test_current_scope_applies_to_explicit_operating_query():
    p = supply(Fact("operating_input_voltage","85 to 264 VAC","Operating input voltage",1))
    p.facts[2] = Fact("output_current","2.5 A","Current",1,("at 200 to 240 VAC",))
    assert compare(parse_request("動作範囲AC100Vの電源 2A以上"),p).status=="要確認"
    assert compare(parse_request("動作範囲AC200Vの電源 2A以上"),p).status=="条件一致"


@pytest.mark.parametrize("text,expected",[
    ("DC電源 24V 2A以上", "条件一致"),("DC電源 24V 2.6A以上","対象外"),
    ("DC電源 30/60W","条件一致"), ("DC電源 30W/60W","条件一致"),
    ("DC電源 0.03/0.06kW","条件一致"),("DC電源 30 W以上","条件一致"),
    ("DC電源 60 W以下","条件一致"),("DC電源 59 W以下","対象外"),
    ("DC電源 30/60W以上","要確認"),("DC電源 12V 24V","要確認"),
])
def test_free_form_conditions(text,expected):
    assert compare(parse_request(text),supply()).status==expected


def pair(key,a,b,scope=()):
    def item(model, value, notes):
        facts = [] if value is None else [Fact(key,value,key,1,notes)]
        product = Product(model,BUTTON,facts)
        return SimpleNamespace(file_name="fictional.pdf"),compare(Request(BUTTON,[],[],True),product)
    return [item("AA-81",a,()),item("AA-82",b,scope)]


@pytest.mark.parametrize("key,a,b",[
    ("operation","Momentary","Spring return"),("color","Green flush unmarked","Green"),
    ("illumination","LED illuminated","Illuminated push-button"),("power","0.06 kW","60 W"),
    ("output_current","2500 mA","2.5 A"),("lamp_voltage","AC24 V","24 VAC"),
    ("contacts","1a1b","1 NO + 1 NC"),("diameter","22 mm","22.0mm"),
    ("light_source","LED illuminated","Protected LED"),("profile","Flush","Green flush unmarked"),
])
def test_equal_values_do_not_reach_explanation(key,a,b):
    items=pair(key,a,b)
    assert compare_field(items,key)==("同値",[])
    assert not comparison_fields(items,[key])
    assert summary_cell(items[0][1],key)==summary_cell(items[1][1],key)


@pytest.mark.parametrize("key,a,b",[
    ("contacts","(1) N.O.","1 NO + 1 NC"),("lamp_voltage","24 VAC/VDC","120 V AC/DC"),
    ("lamp_voltage","24 VDC","24 VAC"),("operation","Maintained","Spring return"),
    ("illumination","Non-illuminated","Illuminated push-button"),("profile","Flush","Raised"),
    ("contact_rating","3 A at 240 V, AC-15","4 A at 240 V, AC-15")
])
def test_actual_differences_keep_raw_units_and_proof(key,a,b):
    verdict, fields = compare_field(pair(key,a,b),key)
    assert verdict=="値に差あり"
    assert [x["仕様"] for x in fields]==[f"{a} [p.1]",f"{b} [p.1]"]


def test_missing_conflicting_and_conditional_values_do_not_become_differences():
    assert compare_field(pair("power","60 W",None),"power")==("未確認",[])
    assert compare_field(pair("power","60 W","60 W",("Ta ≤ 40 °C",)),"power")==("条件・注記を確認",[])
    assert compare_field(pair("output_voltage","24 VDC (at 40 C)","24 VDC (at 55 C)"),"output_voltage")==("条件・注記を確認",[])
    assert compare_field(pair("output_current","2 A","3 A",("230 VAC",)),"output_current")==("値・条件を確認",[])
    assert not comparison_fields(pair("contact_rating","3 A at 240 V, AC-15","3 A at 120 V, AC-15"),["contact_rating"])
    items=pair("power","30 W","60 W")
    items[1][1].product.facts.append(Fact("power","45 W","capacity",2))
    assert not comparison_fields(items,["power"])


def test_cache_round_trip_invalidation_and_hash_guard(tmp_path,monkeypatch):
    path=tmp_path/"sheet.pdf"
    make_sheet(path,[("Product datasheet","BN-74"),("Product or component type","Power supply"),
                     ("Rated input voltage","120 to 220 VAC"),("Operating input voltage","90 to 255 VAC"),
                     ("Rated output power","150 W")])
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    directory=tmp_path/"selection"
    fresh=registered_catalog(path,digest,POWER,directory)
    assert fresh and len(fresh[0].facts)==3
    with patch.object(catalog,"read_catalog", wraps=read_catalog) as reader:
        assert registered_catalog(path,digest,POWER,directory)==fresh
        reader.assert_not_called()
        next(directory.glob("*.json")).write_text("{",encoding="utf8")
        assert registered_catalog(path,digest,POWER,directory)==fresh
        monkeypatch.setattr(catalog,"CATALOG_VERSION",catalog.CATALOG_VERSION+1)
        assert registered_catalog(path,digest,POWER,directory)==fresh
        assert not registered_catalog(path,digest,BUTTON,directory)
        assert reader.call_count==3
        path.write_bytes(b"replacement")
        with pytest.raises(ValueError):
            registered_catalog(path,digest,POWER,directory)


def test_standalone_demo_products_have_order_and_evidence_pages():
    samples=Path(__file__).resolve().parents[1]/"sample_data/pdfs/selection"
    for path, family, q in [(samples/"demo_power_supply.pdf",POWER,"DC電源 24V 2A以上"),
                            (samples/"demo_pushbutton.pdf",BUTTON,"緑の照光押し釦、照光はDC24V")]:
        products=read_catalog(path,"demo",family)
        assert len(products)==2
        assert sorted(compare(parse_request(q),p).status for p in products)==sorted(["条件一致","対象外"])
        for p in products:
            assert p.order_page and all(f.page==p.order_page for f in p.facts)
            assert all(normalized(f) is not None for f in p.facts)
