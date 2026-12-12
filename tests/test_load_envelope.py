"""Independent supplies and charts. No manufacturer names, file names or benchmark answers."""
import csv
from decimal import Decimal
import io
from types import SimpleNamespace

import pymupdf
import pytest

from panel_rag.selection import Fact, Product, LoadRule, parse_request, compare
from panel_rag.load_curves import attach_load_rules
from panel_rag.selection_catalog import POWER, text_lines
from panel_rag.selection_ui import condition_label, selection_csv
from panel_rag.comparison import comparison_fields, summary_cell


def fixture_supply(model="FX-C6"):
    return Product(model,POWER,[
        Fact("rated_input_voltage","110 to 250 VAC","Rated input",2),
        Fact("operating_input_voltage","90 to 270 VAC / 120 to 350 VDC","Range",2),
        Fact("output_voltage","DC 12 V","Output",1),
        Fact("output_current","4000 mA","Rating",1),
        Fact("power","0.048 kW","Rating",1),
    ],order_page=1)


def with_curve():
    item=fixture_supply()
    item.facts.append(Fact("load_rule","tested","Ta=20°C",4,rule=LoadRule("ramp","dc","120","170","350","75")))
    return item


@pytest.mark.parametrize("condition,expected",[
    ("定格出力電流3A","対象外"), ("定格出力電流3A以下","対象外"),
    ("定格電流4A","条件一致"),("定格出力電流4000mA以上","条件一致"),
    ("必要電流3000mA以上","条件一致"),("必要出力電流3.01A以上","対象外"),
    ("必要な出力電流3A","条件一致"), ("必要な出力電流3.5A以下","対象外"),
    ("必要な出力電流は3000mA、定格電流4A","条件一致"),
    ("必要出力電流3A以上 定格電流4A以下","条件一致"),
    ("定格出力電流4A 必要電流4A","対象外"),
    ("定格出力容量48W 必要電力0.036kW","条件一致"),
    ("定格出力電力36W","対象外"), ("必要な出力電力37W","対象外"),
    ("必要出力容量24～36W","条件一致"), ("必要な電力30～40W","対象外"),
    ("必要電流3A以上 取付方向不明","要確認"),
    ("必要電流3A以上 周囲温度50℃","要確認"),
    ("必要な電流3A以下 必要な出力電力38W","対象外"),
])
def test_nameplate_and_demand_are_separate(condition,expected):
    request=parse_request("動作範囲DC120V DC電源 12V "+condition)
    c=compare(request,with_curve())
    assert c.status==expected
    assert c.orderable==(expected=="条件一致")
    assert c.current_limit.cap==3 and c.current_limit.watts==36
    assert summary_cell(c,"output_current").startswith("4 A")
    assert summary_cell(c,"power").startswith("48 W")
    for requirement in request.conditions:
        if requirement.key in ("power","output_current"):
            assert condition_label(requirement).startswith("必要" if requirement.load else "定格")


@pytest.mark.parametrize("volts,load,status",[
    ("120",3,"条件一致"),("120.01",4,"対象外"),("140",3.5,"要確認"),("169.99",4,"対象外"),
    ("170",4,"条件一致"),("350",4,"条件一致"),("351",4,"対象外"),("150～210",4,"対象外"),
])
def test_non_linear_voltage_scale_never_interpolated(volts,load,status):
    c=compare(parse_request(f"動作範囲DC{volts}Vの電源 {load}A以上"),with_curve())
    assert c.status==status
    if status=="要確認":
        assert c.current_limit.cap is None and not c.orderable
        assert "p.4" in c.current_limit.reason


def test_uncertain_segment_cannot_be_promoted_by_other_limit_or_ordered():
    p=with_curve()
    p.facts.append(Fact("load_rule","coefficient","Input",5,rule=LoadRule("factor","dc",percent="95")))
    c=compare(parse_request("動作範囲DC150V 電源 3.6A以上"),p)
    assert c.status=="要確認" and not c.orderable
    c=compare(parse_request("動作範囲DC150V 電源 定格出力電流4A"),p)
    assert c.checks[-1][1]=="一致" and not c.orderable


def test_unbound_input_curve_never_falls_through_to_unrestricted_operation():
    p=fixture_supply()
    with pymupdf.open() as doc:
        page=doc.new_page()
        page.insert_text((35,60),"Output Derating VS Input Voltage")
        page.insert_text((35,90),"Load (%)")
        attach_load_rules(doc,{p.model:p},text_lines)
    assert compare(parse_request("DC電源"),p).status=="条件一致"
    c=compare(parse_request("動作範囲DC135V 電源 4A以上"),p)
    assert c.status=="要確認" and not c.orderable


def test_printed_ticks_and_shorthand_on_a_new_pdf():
    products={v:fixture_supply(v) for v in ["FX-C6","FX-C9","FX-C90"]}
    with pymupdf.open() as doc:
        page=doc.new_page()
        def label(x,y,s):
            width=pymupdf.get_text_length(s,fontsize=6)
            page.insert_text((x-width/2,y+2.3),s,fontsize=6)
        page.insert_text((20,70),"Input Voltage vs. Output Current (Derating Curves) Ta=20 C")
        page.insert_text((20,92),"FX-C6, -C9")
        for y,mode,values in [(196,"AC",["90","110","270"]),(206,"DC",["120","170","350"])]:
            label(37,y,"("+mode+"V)")
            for x,s in zip([54,94,235],values):
                label(x,y,s)
        label(45,110,"100")
        label(45,130,"75")
        page.draw_line((54,130),(94,110),width=1)
        page.draw_line((94,110),(235,110),width=1)
        attach_load_rules(doc,products,text_lines)
    for name,p in products.items():
        c=compare(parse_request("動作範囲DC135V DC電源 必要な電流4A以上"),p)
        assert c.status==("要確認" if name=="FX-C90" else "対象外")
        c=compare(parse_request("動作範囲DC170V DC電源 4A以上"),p)
        assert c.orderable==(name!="FX-C90")


def test_factor_block_applies_only_to_whole_variant_and_correct_mode():
    products={v:fixture_supply(v) for v in ["FX-C6","FX-C9","FX-C90"]}
    block="For a DC power input, reduce the load by the following coefficients.\nFX-C@: 0.75"
    page=SimpleNamespace(number=8,get_text=lambda *args: [(5,18,10,20,block)] if args else block)
    attach_load_rules([page],products,text_lines)
    for model,p in products.items():
        c=compare(parse_request("動作範囲DC165V DC電源 4A以上"),p)
        assert c.status==("条件一致" if model=="FX-C90" else "対象外")
        assert compare(parse_request("動作範囲AC165V DC電源 4A以上"),p).status=="条件一致"


def test_ambiguous_power_is_not_invented_and_limit_not_sent_as_unconditional():
    p=with_curve()
    p.facts.append(Fact("output_voltage","DC 48V","Output",8))
    q=parse_request("電源 動作範囲DC120V 必要電力22W")
    c=compare(q,p)
    assert c.status=="要確認" and c.current_limit.watts is None
    assert not comparison_fields([(None,c),(None,c)],["power","output_current"])
    p=with_curve()
    p.facts=[f for f in p.facts if f.key!="power"]
    assert compare(q,p).status=="要確認"


def test_csv_preserves_page_condition_and_prevents_formula_execution():
    rows=[{"機器":"CX","選定条件":"動作範囲DC150V, 2A","根拠":"p.7","電流上限":"3 A"},
          {"機器":"ZB","選定条件":" =1+1","根拠":"p.8","数量":2}]
    saved=list(csv.DictReader(io.StringIO(selection_csv(rows).decode("utf-8-sig"))))
    assert saved[0]["根拠"]=="p.7" and saved[0]["選定条件"]==rows[0]["選定条件"]
    assert saved[1]["選定条件"].startswith("'") and saved[1]["数量"]=="2"
