"""Run both normal Streamlit selection paths on hash-pinned originals. Never calls the API."""
import argparse
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from panel_rag.comparison import comparison_fields
from panel_rag.equipment_form import BUTTON_FIELDS
from panel_rag.registry import DocumentRegistry
from panel_rag.models import DocumentRecord
from panel_rag.selection import Request
from panel_rag.selection_catalog import BUTTON, select_equipment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--range-only", type=Path, help="Independent voltage-range-only benchmark source")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    docs = DocumentRegistry(args.library/"documents.json").list_documents()
    paths = {d.document_id:args.library/"uploads"/(d.document_id+".pdf") for d in docs}
    for d in docs:
        if hashlib.sha256(paths[d.document_id].read_bytes()).hexdigest() != d.sha256:
            raise ValueError(d.file_name)
    library = SimpleNamespace(list_documents=lambda:docs, document_path=paths.get,
                              selection_dir=args.library/"selection")
    settings = SimpleNamespace(llm_provider="extractive", embedding_model="offline", top_k=5, min_relevance_score=.72)
    results = []

    def collect(name, actual, expected):
        ok = actual == expected
        results.append(dict(name=name, passed=ok, actual=actual, expected=expected))
        print(name, ok, flush=True)

    with patch("panel_rag.bootstrap.build_service",return_value=(library,settings)), patch("openai.OpenAI") as api:
        ui = AppTest.from_file(str(root/"streamlit_app.py"), default_timeout=240).run()

        def models():
            if ui.exception or ui.error:
                raise RuntimeError(str(ui.exception)+str(ui.error))
            table = next((d.value for d in ui.dataframe if "候補型式" in d.value), None)
            if table is None:
                assert any("条件一致 0件" in m.value and "要確認 0件" in m.value for m in ui.markdown)
                return []
            assert not (table["判定"]=="要確認").any()
            return sorted(table.loc[table["判定"]=="条件一致","候補型式"].tolist())

        def submit(q):
            ui.text_input(key="question").set_value(q).run()
            next(b for b in ui.button if b.label=="候補を検索").click().run()
            return models()

        target = sorted(["S8VK-G03024","PS5R-VC24","S8VK-G06024","PS5R-VD24"])
        high = sorted(["S8VK-G06024","PS5R-VD24"])
        above60 = ["PS5R-VE24","PS5R-VF24","PS5R-VG24","S8VK-G12024","S8VK-G24024","S8VK-G48024"]
        below30 = ["PS5R-VA24","PS5R-VB24","S8VK-G01524"]
        ui.selectbox(key="equipment-kind").set_value("DC電源").run()
        ui.selectbox(key="filter-電源-output_voltage").set_value("DC24 V").run()
        ui.multiselect(key="filter-power").set_value(["30 W","60 W"]).run()
        baseline = {}
        for basis in ("rated_input_voltage","operating_input_voltage"):
            ui.radio(key="input-basis").set_value(basis).run()
            for volts in (90,100,200,240,264):
                ui.selectbox(key="filter-電源-input_voltage").set_value(f"AC{volts} V").run()
                baseline[basis,volts] = models()
                expected = target if basis.startswith("operating") or 100<=volts<=240 else []
                collect(f"フォーム {basis} AC{volts}", baseline[basis,volts], expected)
        ui.radio(key="input-basis").set_value("rated_input_voltage").run()
        ui.selectbox(key="filter-電源-input_voltage").set_value("AC200 V").run()
        for amps,expected in [(2.0,high),(2.6,[])]:
            ui.number_input(key="filter-output-amps").set_value(amps).run()
            collect(f"フォーム {amps} A以上",models(),expected)
        ui.selectbox(key="equipment-kind").set_value("型式・文章で検索").run()
        for (basis,volts),expected in baseline.items():
            suffix = "入力" if basis.startswith("rated") else "動作範囲"
            q = f"AC{volts} V{suffix}、DC24 V出力のDC電源 30/60W"
            collect(q,submit(q),expected)
        for q,expected in [("AC200入力、DC24V出力　DC電源　30W もしくは60W",target),
                           ("DC電源 24V 2A以上",sorted(high+above60)),
                           ("DC電源 24V 30W以上",sorted(target+above60)),
                           ("DC電源 24V 60W以下",sorted(target+below30)),
                           ("定格入力AC90V DC24出力 DC電源 30/60W",[]),
                           ("AC200入力 DC電源 24V 30/60W 2A以上",high)]:
            collect(q,submit(q),expected)
        ui.selectbox(key="equipment-kind").set_value("押し釦").run()
        items = [(d,c) for d,c in select_equipment(library,docs,Request(BUTTON,[],[],True))[1]
                 if c.status=="条件一致"]
        ids = [d.document_id+"/"+c.product.model for d,c in items]
        ui.multiselect(key="comparison-"+BUTTON).set_value(ids).run()
        frame = next(d.value for d in ui.dataframe if "比較" in d.value)
        checks = dict(zip(frame["仕様項目"],frame["比較"]))
        for label in ["動作","操作部の色","照光","操作面","光源"]:
            collect("同値 "+label,checks[label],"同値")
        for label in ["接点構成","照光電圧"]:
            collect("差 "+label,checks[label],"値に差あり")
        collect("周波数の片側欠落",checks["照光電源周波数"],"未確認")
        collect("送信候補",sorted(comparison_fields(items,BUTTON_FIELDS)),["contacts","lamp_voltage"])
        if args.range_only:
            digest = hashlib.sha256(args.range_only.read_bytes()).hexdigest()
            dataset = json.loads((root/"benchmarks/equipment_selection.json").read_text("utf-8"))
            src = next(s for s in dataset["sources"] if s["sha256"]==digest)
            isolated = DocumentRecord(digest[:20],digest,src["file"],src["pages"],0,"",src["category"])
            paths[isolated.document_id] = args.range_only
            library.list_documents = lambda:[isolated]
            library.selection_dir = args.output.parent / "independent-catalog"
            ui.selectbox(key="equipment-kind").set_value("DC電源").run()
            ui.selectbox(key="filter-電源-input_voltage").set_value("AC100 V").run()
            ui.selectbox(key="filter-電源-output_voltage").set_value("DC24 V").run()
            ui.number_input(key="filter-output-amps").set_value(2.5).run()

            def verify_range(name,status):
                table = next(d.value for d in ui.dataframe if "候補型式" in d.value)
                collect(name,dict(zip(table["候補型式"],table["判定"])),{"HDR-60-24":status})
                facts = next(d.value for d in ui.dataframe if "原文の値" in d.value)
                assert any("85" in r["原文の値"] and "264" in r["原文の値"] and "p.2" in r["PDF物理ページ"]
                           for _,r in facts.iterrows())

            verify_range("独立資料 フォーム・定格記載なし","要確認")
            ui.radio(key="input-basis").set_value("operating_input_voltage").run()
            verify_range("独立資料 フォーム・動作範囲","条件一致")
            ui.selectbox(key="equipment-kind").set_value("型式・文章で検索").run()
            for basis,expected in [("入力","要確認"),("動作範囲","条件一致")]:
                ui.text_input(key="question").set_value(f"{basis}AC100V、出力DC24Vの電源、2.5 A以上").run()
                next(b for b in ui.button if b.label=="候補を検索").click().run()
                verify_range("独立資料 自由文・"+basis,expected)
        api.assert_not_called()
    report=dict(cases=len(results),passed=sum(r["passed"] for r in results), sources=[d.sha256 for d in docs],
                comparison=frame.to_dict("records"), results=results, openai_calls=api.call_count)
    if args.range_only:
        report["independent_source"] = digest
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2,ensure_ascii=False),"utf-8")
    return int(report["cases"]!=report["passed"])


if __name__=="__main__":
    raise SystemExit(main())
