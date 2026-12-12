"""Independent nameplate vs steady-state examples. The production parser has no fixtures."""
import pytest
from panel_rag.selection import Fact, LoadRule, Product, compare, parse_request, is_selection_query
from panel_rag.comparison import summary_cell
from panel_rag.selection_ui import supported_options, condition_label


def unit():
    return Product("RX-7", "電源", [
        Fact("rated_input_voltage","100-230 VAC","Input",1),
        Fact("output_voltage","DC 8 V","Output",2),
        Fact("output_current","1500 mA","Rated",3),
        Fact("power","15 W","Output capacity",4),
        Fact("boost_current","3 A","Boost",5)],order_page=1)


@pytest.mark.parametrize("input_",["","定格入力AC200V"])
@pytest.mark.parametrize("clause,expected",[
    ("必要電力11.99W","条件一致"),("必要電力12W","条件一致"),
    ("必要電力0.01201kW","対象外"),("必要電力15W","対象外"),
    ("容量区分15W","条件一致"),("15W区分の機種を探す","条件一致"),
    ("必要電力10Wまたは16W","条件一致"),("必要電力16Wまたは10W","条件一致"),
    ("必要電力13Wまたは15W","対象外"),("必要電力10～16W","対象外"),
    ("必要電力10W～0.012kW","条件一致"),("定格出力電流1.5A 必要電力15W","対象外"),
    ("出力電流1A～1500mA","条件一致"),("出力電流1.5～2A","条件一致"),
    ("出力電流1.5A以上 2A以下","条件一致"),("必要電流1.5～2A","対象外")])
def test_class_is_not_a_continuous_rating(input_,clause,expected):
    q=parse_request("DC電源 8V "+input_+" "+clause)
    assert not q.unresolved
    c=compare(q,unit())
    assert c.status==expected and c.orderable==(expected=="条件一致")
    if "電力" in clause:
        assert summary_cell(c,"available_power").startswith("12 W")
        assert "15 W" in summary_cell(c,"power")
        assert "3 A" not in summary_cell(c,"output_current")


@pytest.mark.parametrize("expr",["1A以下","電流1A以下","出力電流1A以下","定格出力電流1A以下",
                              "出力電流500mA以上 電流1A以下","1A以下 500mA以上","出力電流0.5～1A"])
def test_upper_constraint(expr):
    q=parse_request("DC電源 "+expr)
    assert not q.unresolved and all(not r.load for r in q.conditions)
    c=compare(q,unit())
    assert c.status=="対象外" and not c.orderable
    assert compare(parse_request("DC電源 必要電流1A以下"),unit()).orderable


@pytest.mark.parametrize("field,change",[
    ("output_voltage","DC 5～9 V"),("output_current","peak"),("power","peak"),
    ("output_current","condition"),("output_voltage","multi"),("output_current","missing"),
    ("output_voltage","unresolved"),("power","condition"),("output_current","conflict")])
def test_unbound_or_transient_cannot_justify_load(field,change):
    p=unit()
    idx=next(i for i,f in enumerate(p.facts) if f.key==field)
    f=p.facts[idx]
    if change=="peak":p.facts[idx]=Fact(field,f.value,"Peak / boost",3)
    elif change=="condition":p.facts[idx]=Fact(field,f.value,"Rating",3,("only at 0°C",))
    elif change=="multi":p.facts.append(Fact(field,"DC 12 V","Channel 2",4))
    elif change=="missing":p.facts.pop(idx)
    elif change=="unresolved":p.facts.append(Fact(field,"other outputs unspecified","Channel 2",4))
    elif change=="conflict":p.facts.append(Fact(field,"5 A","Rating",7))
    else:p.facts[idx]=Fact(field,change,"Output",2)
    c=compare(parse_request("DC電源 必要電力10W"),p)
    assert c.status=="要確認" and not c.orderable


def test_unknown_curve_under_known_ceiling_and_explicit_power():
    p=unit()
    p.facts.append(Fact("load_rule","?","Missing axis",6,rule=LoadRule("unknown","ac")))
    for w,status in [(10,"要確認"),(13,"対象外")]:
        c=compare(parse_request(f"DC電源 入力AC110V 必要電力{w}W"),p)
        assert c.status==status and not c.orderable
    p=unit()
    p.facts.append(Fact("power","9 W","Continuous output power",6))
    for load,status in [("10W","対象外"),("9W","条件一致")]:
        c=compare(parse_request("DC電源 必要電力"+load),p)
        assert c.status==status and c.orderable==(status=="条件一致")


@pytest.mark.parametrize("size",["φ22","取付穴径22mm","取付径22 mm","取付け穴径２２ｍｍ"])
def test_switch_roles(size):
    q="丸形の押し釦 "+size+" 接点定格 AC-15 240V 3A 照光電圧 DC24V 1a1b"
    assert is_selection_query(q)
    r=parse_request(q)
    assert not r.unresolved
    assert {v.key:v.value for v in r.conditions}==dict(diameter="22",shape="round",
        contacts="1NO+1NC",lamp_voltage="24",contact_rating="AC-15 · 240 V · 3 A")
    labels={condition_label(v) for v in r.conditions}
    assert {"取付穴径 22 mm","接点定格 AC-15 · 240 V · 3 A"} <= labels
    assert is_selection_query("押し釦 接点定格 AC-15 240V")
    assert not compare(parse_request("押し釦 接点定格 AC-15 240V"),Product("BB-31",r.family,order_page=2)).orderable


@pytest.mark.parametrize("phrase",["連続15W必要","15Wが必要","連続出力電力15W","必要負荷15W"])
def test_explicit_continuous_synonyms(phrase):
    q=parse_request("DC電源 8V "+phrase)
    assert not q.unresolved and compare(q,unit()).status=="対象外"


def test_power_choice_is_not_a_range_or_a_capacity_list():
    c=compare(parse_request("DC電源 必要電力15Wまたは10W"),unit())
    assert c.orderable and supported_options(c)=="10 W"
    assert not compare(parse_request("DC電源 必要電力10～15W"),unit()).orderable
    c=compare(parse_request("DC電源 10/15W"),unit())
    assert c.orderable and not supported_options(c)


def test_explicit_continuous_maximum_and_derived_current_from_another_pdf(tmp_path):
    from panel_rag.selection_catalog import read_catalog
    from test_selection import make_sheet
    path=tmp_path/"fixture.pdf"
    make_sheet(path,[("Product datasheet","ZT-72"),("Product or component type","Power supply"),
        ("Output voltage","16 VDC"),("Rated output current","3 A"),
        ("Output capacity","50 W"),("Maximum continuous output power","40 W")])
    p,=read_catalog(path,"example","電源")
    for clause,expected in [("必要電力40W","条件一致"),("必要電力41W","対象外"),
                            ("必要電流2.51A","対象外"),("定格電流3A 50W","条件一致")]:
        c=compare(parse_request("DC電源 16V "+clause),p)
        assert c.status==expected
        assert summary_cell(c,"power").startswith("50 W")
        assert summary_cell(c,"available_power").startswith("40 W")


def test_multiple_output_sheet_must_bind_the_channel(tmp_path):
    from panel_rag.selection_catalog import read_catalog
    from test_selection import make_sheet
    path=tmp_path/"dual.pdf"
    make_sheet(path,[("Product datasheet","ZT-83"),("Product or component type","Dual output power supply"),
        ("Output voltage","16 VDC"),("Rated output current","3 A"),("Output capacity","50 W")])
    p,=read_catalog(path,"dual","電源")
    c=compare(parse_request("DC電源 16V 必要電力40W"),p)
    assert c.status=="要確認" and not c.orderable


def test_output_summary_maximum_is_bound_to_a_single_model_column():
    from panel_rag.power_tables import summary_outputs
    from test_conditional_power import table
    t=table([["MODEL","WC-7","WC-8"],["MAX OUTPUT WATTAGE[W]","55","40"],["DC OUTPUT","24V 3A","24V 3A"]])
    items={k:Product(k,"電源",[Fact("output_voltage","24 V","Output",2),
                                 Fact("output_current","3 A","Current",2)]) for k in ("WC-7","WC-8")}
    summary_outputs(t,2,items)
    q=parse_request("DC電源 24V 必要電力50W")
    assert [compare(q,p).status for p in items.values()]==["条件一致","対象外"]
    assert all(summary_cell(compare(q,p),"power")=="未確認" for p in items.values())
