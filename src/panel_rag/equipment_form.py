"""Build typed requirements directly from optional Streamlit controls."""
import re
from decimal import Decimal

import streamlit as st

from .selection import LABELS, NUMBER, Request, Requirement, contact_point, contact_spec, watts_value, continuous
from .selection_catalog import BUTTON, POWER

POWER_FIELDS = ("rated_input_voltage", "output_voltage", "power", "output_current", "operating_input_voltage")
BUTTON_FIELDS = ("shape", "diameter", "operation", "color", "contacts", "illumination", "lamp_voltage",
                 "contact_rating", "profile", "light_source", "lamp_frequency")


def equipment_form(family, products):
    conditions, unresolved = [], []
    columns = st.columns(2)
    index = 0

    def cell():
        nonlocal index
        column = columns[index % 2]
        index += 1
        return column

    def voltage(key, options):
        unit = cell().selectbox(LABELS[key], options, index=None, accept_new_options=True,
                                placeholder="指定なし", key=f"filter-{family}-{key}")
        if unit is None:
            return
        match = re.fullmatch(rf"(AC|DC)\s*({NUMBER})\s*V?", unit.strip(), re.I)
        if not match or Decimal(match[2]) <= 0 or (key == "output_voltage" and match[1].upper() != "DC"):
            unresolved.append(f"{LABELS[key]}「{unit}」の形式（例 {options[0]}）")
            return
        field = basis if key == "input_voltage" else key
        conditions.append(Requirement(field, unit, match[2], mode=match[1].lower()))

    def choice(key, mapping):
        selected = cell().selectbox(LABELS[key], list(mapping), index=None, placeholder="指定なし",
                                    key=f"filter-{family}-{key}")
        if selected is not None:
            conditions.append(Requirement(key, selected, mapping[selected]))
            return mapping[selected]

    if family == POWER:
        basis = st.radio("入力電圧の照合基準", ["rated_input_voltage", "operating_input_voltage"],
                         format_func=LABELS.get, horizontal=True, key="input-basis")
        voltage("input_voltage", ["AC100 V", "AC200 V", "AC230 V", "AC240 V", "AC90 V", "AC264 V",
                                  "DC100 V", "DC105 V", "DC106 V", "DC120 V", "DC140 V"])
        voltage("output_voltage", ["DC5 V", "DC12 V", "DC24 V", "DC48 V"])
        if not any(req.key == "output_voltage" for req in conditions):
            conditions.append(Requirement("output_voltage", "直流出力", "", mode="dc"))
        watts = set()
        for product in products:
            for fact in product.facts:
                if fact.key == "power" and not continuous(fact) and (n := watts_value(fact.value)) is not None:
                    watts.add(n)
        options = [f"{n.normalize():f} W" for n in sorted(watts)]
        values = cell().multiselect("定格出力容量（いずれか）", options, accept_new_options=True,
                                    placeholder="指定なし・W値を追加可", key="filter-power")
        selected_watts = []
        for value in values:
            quantity = watts_value(value + " W" if re.fullmatch(NUMBER,value.strip()) else value)
            if quantity is not None and quantity > 0:
                selected_watts.append(format(quantity,"f"))
            else:
                unresolved.append(f"容量「{value}」の単位・数値")
        if selected_watts:
            conditions.append(Requirement("power", " または ".join(values), selected_watts[0],
                                          alternatives=tuple(selected_watts[1:])))
        amps = cell().number_input("必要な出力電流（A以上）", min_value=0.0, value=None, step=0.1,
                                   format="%.6f", placeholder="指定なし", key="filter-output-amps")
        if amps is not None:
            conditions.append(Requirement("output_current", f"{amps:g} A以上", str(amps), relation="以上", load=True))
        with st.expander("定格電流・必要電力を指定"):
            nominal, demand = st.columns(2)
            rated=nominal.number_input("定格出力電流（A・完全一致）",min_value=0.0,value=None,step=0.1,
                                       format="%.6f", placeholder="指定なし",key="filter-rated-amps")
            load=demand.number_input("必要な出力電力（W以上）",min_value=0.0,value=None,step=1.0,
                                     format="%.6f", placeholder="指定なし",key="filter-required-watts")
            if rated is not None:
                conditions.append(Requirement("output_current",f"{rated:g} A",str(rated),relation="="))
            if load is not None:
                conditions.append(Requirement("power",f"{load:g} W以上",str(load),relation="以上",load=True))
    else:
        choice("shape", {"丸形":"round", "角形":"angular", "正方形":"square", "長方形":"rectangular"})
        diameter = cell().number_input("取付穴径（mm）", min_value=0.1, value=None, step=0.5, placeholder="指定なし")
        if diameter is not None:
            conditions.append(Requirement("diameter", f"φ{diameter:g}", str(diameter)))
        choice("contacts", {"1a":"1NO+0NC", "1b":"0NO+1NC", "1a1b":"1NO+1NC", "2a":"2NO+0NC", "2b":"0NO+2NC"})
        ratings = sorted({point for p in products for f in p.facts if f.key == "contact_rating"
                          and (point := contact_point(f.value))})
        selected = cell().selectbox("接点定格（使用負荷種別・電圧・電流）", ratings, index=None,
                                    accept_new_options=True, placeholder="例　AC-15 · 240 V · 3 A")
        if selected:
            point = contact_spec(selected)
            if point:
                conditions.append(Requirement("contact_rating", selected, point))
            else:
                unresolved.append(f"接点定格「{selected}」の負荷種別・電圧・電流")
        illumination = choice("illumination", {"照光":"on", "非照光":"off"})
        if illumination == "off":
            st.session_state.pop(f"filter-{family}-lamp_voltage", None)
        else:
            voltage("lamp_voltage", ["DC24 V", "AC24 V", "AC100 V", "AC120 V", "AC200 V"])
        choice("operation", {"モーメンタリ":"momentary", "維持形":"maintained"})
        choice("color", {"緑":"green", "赤":"red", "黄":"yellow", "青":"blue", "白":"white"})
    return Request(family, conditions, unresolved, browse=True)
