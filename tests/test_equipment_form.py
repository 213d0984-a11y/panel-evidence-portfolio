from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import streamlit as st
from streamlit.testing.v1 import AppTest

from panel_rag.comparison import explain
from panel_rag.models import DocumentRecord
from panel_rag.selection import Fact, Product, Request, Requirement, compare
from panel_rag.selection_catalog import BUTTON, POWER
from test_selection import make_sheet


def test_equipment_form_filters_without_api_and_caches_explicit_comparison(tmp_path, monkeypatch):
    docs, paths = [], {}
    for model, watts in [("TY-20", "30 W"), ("TY-21", "0.06 kW"), ("TY-22", None), ("TY-23", "75 W")]:
        path = tmp_path / f"{model}.pdf"
        rows = [("Product datasheet", model), ("Product or component type", "Power supply"),
                ("Input voltage", "100 to 240 VAC"), ("Output voltage", "24 VDC"),
                ("Rated output current", "5 A")]
        if watts:
            rows.append(("Rated output power", watts))
        make_sheet(path, rows)
        docs.append(DocumentRecord(model, model, path.name, 1, 1, "", POWER, "Test Electric"))
        paths[model] = path

    class Library:
        def list_documents(self):
            return docs
        def document_path(self, identifier):
            return paths[identifier]

    settings = SimpleNamespace(llm_provider="extractive", embedding_model="test", top_k=5, min_relevance_score=.72)
    monkeypatch.setenv("OPENAI_API_KEY", "unused-test-placeholder")
    st.cache_resource.clear()
    with patch("panel_rag.bootstrap.build_service", return_value=(Library(), settings)), patch("openai.OpenAI") as api:
        api.return_value.responses.create.return_value.output_text = '{"fields":["power"]}'
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "streamlit_app.py"), default_timeout=30).run()
        app.selectbox(key="equipment-kind").set_value("DC電源").run()

        def status(who):
            table = next(d.value for d in app.dataframe if "候補型式" in d.value)
            return set(table.loc[table["判定"] == who, "候補型式"])

        assert status("条件一致") == set(paths)
        power_widget = next(w for w in app.multiselect if w.key == "filter-power")
        assert not any(w.label == "照光電圧" for w in app.selectbox)
        # 24 V x 5 A would give the wrong capacity on all four products.
        power_widget.set_value(["30 W"]).run()
        assert status("条件一致") == {"TY-20"} and status("要確認") == {"TY-22"}
        app.multiselect(key="filter-power").set_value(["60 W"]).run()
        assert status("条件一致") == {"TY-21"}
        app.multiselect(key="filter-power").set_value(["30 W", "60 W"]).run()
        app.selectbox(key="filter-電源-input_voltage").set_value("AC200 V").run()
        app.selectbox(key="filter-電源-output_voltage").set_value("DC24 V").run()
        assert status("条件一致") == {"TY-20", "TY-21"}
        app.multiselect(key="comparison-電源").set_value(["TY-20/TY-20", "TY-21/TY-21"]).run()
        api.assert_not_called()
        next(b for b in app.button if b.label == "違いを説明").click().run()
        app.run()
        assert api.return_value.responses.create.call_count == 1
        assert any("TY-20" in t.value and "TY-21" in t.value and "30 W" in t.value for t in app.text)
        app.selectbox(key="equipment-kind").set_value("押し釦").run()
        assert not any(w.key == "filter-power" for w in app.multiselect)
        assert not app.exception
    st.cache_resource.clear()


def test_lamp_voltage_and_contact_rating_do_not_substitute():
    lamp = Fact("lamp_voltage", "24 V DC", "Lamp Voltage", 1)
    points = [Fact("contact_rating", f"{a} A at {v} V, AC-15", "Rated operational current", 2)
              for a,v in [(3,240), (6,120)]]
    req = Request(BUTTON, [Requirement("contact_rating", "接点定格", "AC-15 · 240 V · 3 A")], [], True)
    assert compare(req, Product("MX-30", BUTTON, [lamp])).status == "要確認"
    assert compare(req, Product("MX-30", BUTTON, [lamp, *points])).status == "条件一致"
    assert compare(req, Product("NX-90", BUTTON, [points[1]])).status == "要確認"
    same_voltage = Fact("contact_rating", "1 A at 240 V, AC-15", "Rated operational current", 2)
    assert compare(req, Product("NX-90", BUTTON, [same_voltage])).status == "対象外"
    assert compare(req, Product("NX-90", BUTTON, [*points, same_voltage])).status == "要確認"


def test_rated_input_does_not_expand_to_operating_range():
    fact = Fact("rated_input_voltage", "100 to 240 V AC (Voltage range: 85 to 264 V AC)", "Rated input voltage", 2)
    for volts, expected in [(200, "条件一致"), (90, "対象外")]:
        req = Request(POWER, [Requirement("rated_input_voltage", "入力電圧", str(volts), "ac")], [], True)
        assert compare(req, Product("SV-8", POWER, [fact])).status == expected
        operating = Fact("input_voltage", "85 to 264 VAC", "Operating range", 1)
        assert compare(req, Product("SV-8", POWER, [operating])).status == "要確認"


def test_explanation_rejects_unprovided_fields_and_server_errors():
    import pytest
    client = Mock()
    client.responses.create.return_value.output_text = '{"fields":["undocumented_rating"]}'
    with pytest.raises(ValueError):
        explain({"power":[]}, "test", client)
    sent = client.responses.create.call_args.kwargs
    assert sent["store"] is False and sent["max_output_tokens"] <= 250
