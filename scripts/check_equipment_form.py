"""Replay the normal selection widgets on registered, hash-verified manufacturer originals."""
import argparse
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from panel_rag.registry import DocumentRegistry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    sources = json.loads((root / "benchmarks/equipment_selection.json").read_text("utf-8"))["sources"]
    docs = DocumentRegistry(args.library / "documents.json").list_documents()
    hashes = {s["sha256"] for s in sources if s["id"] in ("om", "id", "se", "ad", "bom")}
    docs = [d for d in docs if d.sha256 in hashes]
    paths = {d.document_id: args.library / "uploads" / (d.document_id + ".pdf") for d in docs}
    if {hashlib.sha256(p.read_bytes()).hexdigest() for p in paths.values()} != hashes:
        parser.error("Register the five matching original PDFs before running this check.")

    class Library:
        def list_documents(self):
            return docs
        def document_path(self, key):
            return paths[key]

    settings = SimpleNamespace(llm_provider="extractive", embedding_model="offline", top_k=5, min_relevance_score=.72)
    results = []
    short30 = {"S8VK-G03024", "PS5R-VC24"}
    short60 = {"S8VK-G06024", "PS5R-VD24"}

    with patch("panel_rag.bootstrap.build_service", return_value=(Library(), settings)), patch("openai.OpenAI") as api:
        ui = AppTest.from_file(str(root / "streamlit_app.py"), default_timeout=180).run()

        def check(label, expected, pending=()):
            if ui.exception:
                raise RuntimeError(str(ui.exception))
            table = next(d.value for d in ui.dataframe if "候補型式" in d.value)
            found = table.loc[table["判定"] == "条件一致", "候補型式"].tolist()
            unresolved = table.loc[table["判定"] == "要確認", "候補型式"].tolist()
            ok = len(found) == expected if isinstance(expected,int) else set(found) == expected
            ok = ok and set(unresolved) == set(pending)
            results.append(dict(case=label, passed=ok, matching=found, pending=unresolved))
            print(label, ok, len(found), flush=True)

        ui.selectbox(key="equipment-kind").set_value("DC電源").run()
        check("電源のみ", 25)
        ui.multiselect(key="filter-power").set_value(["30 W"]).run()
        check("30 Wのみ", short30 | {"PS5R-VC12","S8VK-G03005","S8VK-G03012"})
        ui.multiselect(key="filter-power").set_value(["60 W"]).run()
        check("60 Wのみ", short60 | {"S8VK-G06012"})
        ui.multiselect(key="filter-power").set_value([]).run()
        ui.selectbox(key="filter-電源-input_voltage").set_value("AC200 V").run()
        ui.selectbox(key="filter-電源-output_voltage").set_value("DC24 V").run()
        check("AC200 V入力・DC24 V出力", 13)
        for selected, expected in [(["30 W"],short30), (["60 W"],short60), (["30 W","60 W"],short30 | short60)]:
            ui.multiselect(key="filter-power").set_value(selected).run()
            check("AC200/DC24・" + " または ".join(selected), expected)
        ui.selectbox(key="equipment-kind").set_value("押し釦").run()
        check("押し釦のみ", {"XB5AW33B5","GCX1202-120L"})
        rating = next(w for w in ui.selectbox if w.label.startswith("接点定格"))
        rating.set_value("AC-15 · 240 V · 3 A").run()
        check("接点定格の根拠不足", {"XB5AW33B5"}, ["GCX1202-120L"])
        api.assert_not_called()
    report = dict(passed=sum(row["passed"] for row in results), cases=len(results),
                  source_hashes=sorted(hashes), external_api_calls=0, results=results)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    return int(report["passed"] != len(results))


if __name__ == "__main__":
    raise SystemExit(main())
