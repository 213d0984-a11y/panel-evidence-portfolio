"""New PDFs exercise the reader before asking for continuous watts or amperes."""
from decimal import Decimal
import pytest
import pymupdf

from panel_rag.selection import compare, parse_request, Fact, Product, LoadRule
from panel_rag.selection_catalog import read_catalog
from panel_rag.selection_ui import supported_options


def page(pdf, code, extra, family="Power supply", rating="Rated output current"):
    sheet = pdf.new_page()
    rows = [("Product datasheet", code), ("Product or component type",family),
            ("Device presentation","Complete product"),("Rated input voltage","100 to 240 VAC"),
            ("Output voltage","12 VDC"),(rating,"4 A"),("Output capacity","48 W"), *extra]
    for i, (label, value) in enumerate(rows):
        sheet.insert_text((25,40+i*19), label, fontsize=10)
        if value:
            sheet.insert_text((340,40+i*19), value, fontsize=10)


def supplied(tmp_path, extra, **kwargs):
    path = tmp_path/"generated.pdf"
    with pymupdf.open() as pdf:
        page(pdf, "JS-447", extra, **kwargs)
        page(pdf, "JS-447-B", [("Max input power","10 W"),("Power loss","2 W")])
        pdf.save(path)
    items = {p.model:p for p in read_catalog(path, "test", "電源")}
    assert len(items)==2 and check(items["JS-447-B"],"必要電力48W").orderable
    return items["JS-447"]


def check(p,load):
    req=parse_request("DC電源 12V "+load)
    assert not req.unresolved
    return compare(req,p)


@pytest.mark.parametrize("label,value",[
    ("Maximum continuous output power","36 W"),("Max. continuous output power","36 W"),
    ("Output power (continuous)","36 W"),("Continuous power","36 W"),("Max output power","36 W"),
    ("Continuous output power max.","0.036 kW"),("Power, output - max.","36 W"),
    ("Continuous output current limit","3000 mA"),("Output power limit","36 W"),
    ("Output power (continuous) [W]","36"),("Max. continuous output power: 36 W",""),
    ("Continuous power must not exceed 36 W.",""),
])
def test_new_sheet_bidirectional_bound(tmp_path,label,value):
    p=supplied(tmp_path,[(label,value)])
    for clause,expected in [("必要電流3A","条件一致"),("必要電力36W","条件一致"),
                            ("必要電力36.01W","対象外"),("必要電流3.1A","対象外"),("必要電力37W","対象外")]:
        c=check(p,clause)
        assert (c.status,c.orderable)==(expected,expected=="条件一致")
        assert c.supply_limit.cap==3 and c.supply_limit.watts==36
        assert "p.1" in c.supply_limit.reason
    assert check(p,"定格出力電流4A 48W").orderable


@pytest.mark.parametrize("label,value",[
    ("Max continuous output power", "36 W at 45 deg C"),
    ("Output power (continuous, vertical only)", "36 W"),
    ("Continuous power","see Annex B"), ("Continuous power limit per channel", "36 W"),
    ("Output derating applies - see note 6",""),("Continuous output limited to 36 W above 40 C",""),
    ("Continuous output power",""),("Maximum output current","3 A at high temperature"),
    ("Maximum total output power","shared across rails"),("Output power ceiling","see curve"),
])
def test_unresolved_limit_does_not_disappear(tmp_path,label,value):
    p=supplied(tmp_path,[(label,value)])
    for clause in ("必要電流3.1A","必要電力37.2W"):
        c=check(p,clause)
        assert c.status=="要確認" and not c.orderable
        assert "p.1" in c.supply_limit.reason and label in c.supply_limit.reason
    assert check(p,"必要電力49W").status=="対象外"


@pytest.mark.parametrize("extra",[[("Maximum input power","12 W")],[("Maximum power loss","6 W")],
        [("LED indicator power","1 W")],[("Peak output power","72 W")],[("Maximum operating temperature","45 C")]])
def test_unrelated_notes_keep_steady_rating(tmp_path,extra):
    p=supplied(tmp_path,extra)
    assert check(p,"必要電力48W").orderable
    assert check(p,"必要電力49W").status=="対象外"


@pytest.mark.parametrize("options",[dict(family="Dual-output power supply"),dict(rating="Peak output current")])
def test_unknown_channel_or_peak_not_continuous(tmp_path,options):
    p=supplied(tmp_path,[],**options)
    for load in ["必要電流3A", "必要電力36W"]:
        assert check(p,load).status=="要確認" and not check(p,load).orderable


@pytest.mark.parametrize("power",["0Wまたは30W","30Wまたは0W","0.03kWまたは0kWまたは24W",
                                  "0～24W","24W～0W","24Wまたは-1W","-2Wまたは24W","24W/0W"])
def test_invalid_member(tmp_path,power):
    req=parse_request("DC電源 12V 必要電力"+power)
    c=compare(req,supplied(tmp_path,[]))
    assert req.unresolved and c.status!="条件一致" and not c.orderable and not supported_options(c)
    assert any("正の" in u for u in req.unresolved)


@pytest.mark.parametrize("expr",["36Wまたは48W","0.048kW/36W","48W/36W/36.00W"])
def test_all_feasible_options_once(tmp_path,expr):
    p=supplied(tmp_path,[("Max output power","36 W")])
    c=check(p,"必要電力"+expr)
    assert c.orderable and supported_options(c)=="36 W"
    assert not check(p,"必要電力36～48W").orderable


@pytest.mark.parametrize("class_w",["30","32","36"])
@pytest.mark.parametrize("scope",["","定格入力AC200V","動作範囲DC110V"])
def test_capacity_is_not_a_hard_limit(class_w,scope):
    # 8 V x 4 A, optionally at 75%. The lower class only establishes a common region.
    p=Product("JK-46","電源",[Fact("output_voltage","8 VDC","Voltage",1),
        Fact("output_current","4 A","Rated",1),Fact("power",class_w+" W","Output capacity",1),
        Fact("rated_input_voltage","100 to 240 VAC","Rated input",1),
        Fact("operating_input_voltage","85 to 264 VAC / 100 to 300 VDC","Operating",1),
        Fact("load_rule","0.75","Derating",2,rule=LoadRule("factor","dc",percent="75"))],order_page=1)
    full = 24 if "DC" in scope else 32
    # A generic load factor can refer to the lower class too. The
    # overlapping range ends at 22.5 W (30 W x 75%) in that variant.
    common=Decimal(class_w)*(Decimal(".75") if "DC" in scope else 1)
    for w in (22,23,24,25,30,31,32,33):
        expected="対象外" if w>full else "要確認" if w>common else "条件一致"
        a=f"必要電流{Decimal(w)/8}A"
        b=f"必要電力{w}W"
        for clause in (a,b,a+" "+b,b+" "+a):
            c=compare(parse_request(f"DC電源 8V {scope} {clause}"),p)
            assert (c.status,c.orderable)==(expected,expected=="条件一致")


def test_recurring_quotient_never_rounds_acceptance_up(tmp_path):
    p=supplied(tmp_path,[("Maximum continuous output power","20 W")])
    assert check(p,"必要電流1.6666666666666666666666666666A").orderable
    assert check(p,"必要電流1.6666666666666666666666666667A").status=="対象外"


@pytest.mark.parametrize("label,value",[
    ("Pout max.","27 W"),("Iout max.","2250 mA"),("Load power (permanent)","27 W"),
    ("Output power","27 W (continuous)"),("Output power","27 W max."),
    ("Rated output power","27 W"),("Max output wattage (W)","27"),
])
def test_suffix_unit_and_class_do_not_override_smaller_limit(tmp_path,label,value):
    p=supplied(tmp_path,[(label,value)])
    for expr in ("必要電流2.25A","必要電力27W"):
        assert check(p,expr).orderable
    for expr in ("必要電流2251mA","必要電力27.012W"):
        assert check(p,expr).status=="対象外"


@pytest.mark.parametrize("label,value",[
    ("Maximum output power","24 W at cold start"),("Max. output power","24 W if mounted horizontally"),
    ("Power available at 50 C","24 W"), ("Continuous power","per manufacturer note"),
    ("Output power at low input voltage","24 W"),
    ("Note","Output power depends on mounting"),
])
def test_weaker_evidence_cannot_promote_order(tmp_path,label,value):
    p=supplied(tmp_path,[(label,value)])
    for load in ["必要電流2.1A", "必要電力25.2W"]:
        assert check(p,load).status=="要確認" and not check(p,load).orderable


@pytest.mark.parametrize("clause",["必要電力24W/60W","必要電力0.060kW または 必要電力24W",
    "24Wまたは60Wが必要","必要電力60Wまたは24Wまたは24.0W","必要な出力電流2A/5000mA"])
def test_alternative_grammar(tmp_path,clause):
    c=check(supplied(tmp_path,[]),clause)
    assert c.orderable and supported_options(c) in ("24 W","2 A")


def test_saved_assembly_keeps_multiplicities_and_original_request():
    from panel_rag.selection import Part
    from panel_rag.selection_ui import save_selection
    saved={}
    p=Product("RX-89","電源",[
        Fact("output_voltage","DC 10 V","Output",1),Fact("power","80 W","Output capacity",1),
        Fact("output_current","8 A","Rated",1)],parts=(Part("FN-01",1,3),Part("FN-04",2,3)),separate_order=True)
    def add(doc,query,n):
        c=compare(parse_request("DC電源 10V "+query),p)
        save_selection(saved,doc,c,[{"手配型式":part.code,"必要個数":part.quantity*n,
                                     "選定条件":query} for part in p.parts])
    add("A","必要電力25W",2)
    add("A","必要電流2500mA",3)
    add("A","必要電流2.5A 必要電力0.025kW",4)
    add("A","必要電力90W",8)
    assert len(saved)==1
    assert [(r["必要個数"],r["選定条件"]) for r in next(iter(saved.values()))]==[(4,"必要電力25W"),(8,"必要電力25W")]
    add("A","必要電力24W",1)
    add("B","必要電力25W",1)
    p.model="RX-90"
    add("A","必要電力25W",1)
    assert len(saved)==4


def test_limited_and_normal_columns_are_not_interchangeable():
    from test_conditional_power import table
    from panel_rag.power_tables import summary_outputs
    t=table([["MODEL","JL-21","JL-22"],["DC OUTPUT","12V 4A","12V 4A"],
             ["Output power (continuous) [W]","36","48"]])
    items={k:Product(k,"電源",[Fact("output_voltage","12 V","Output",2),
                               Fact("output_current","4 A","Rated",2)],order_page=1)
           for k in ("JL-21","JL-22")}
    summary_outputs(t,2,items)
    for clause in ("必要電流3.5A","必要電力42W"):
        assert [check(p,clause).status for p in items.values()]==["対象外","条件一致"]


def test_third_cell_conditions_cannot_be_dropped(tmp_path):
    path=tmp_path/"three.pdf"
    with pymupdf.open() as pdf:
        page(pdf,"CK-111",[("Max. output power","30 W")])
        pdf[0].insert_text((420,40+7*19),"only at 25 C",fontsize=10)
        pdf.save(path)
    p,=read_catalog(path,"trial","電源")
    for load in ("必要電流2A","必要電力24W"):
        c=check(p,load)
        assert not c.orderable and c.status=="要確認" and "only at 25 C" in c.supply_limit.reason
