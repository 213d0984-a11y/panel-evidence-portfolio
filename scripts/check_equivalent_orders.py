"""Local Streamlit path test. Inputs exercise user actions, not selector internals."""
import argparse
import csv
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from streamlit.testing.v1 import AppTest
from check_conditional_power import library
from panel_rag import selection_ui as ui

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    svc = library(args.library)
    settings = SimpleNamespace(llm_provider="extractive",embedding_model="offline",top_k=5,min_relevance_score=.72)
    records = []
    def verify(label, actual, expected):
        records.append(dict(label=label,passed=actual==expected,actual=actual,expected=expected))

    with patch("panel_rag.bootstrap.build_service",return_value=(svc,settings)), patch("openai.OpenAI") as api:
        a=AppTest.from_file(str(ROOT/"streamlit_app.py"),default_timeout=240).run()
        def click(label):
            next(b for b in a.button if b.label==label).click().run()
            if a.exception or a.error:
                raise RuntimeError((a.exception,a.error))
        def kind(text):
            a.selectbox(key="equipment-kind").set_value(text).run()
        def run(text):
            if a.selectbox(key="equipment-kind").value!="型式・文章で検索":
                kind("型式・文章で検索")
            a.text_input(key="question").set_value(text).run()
            click("候補を検索")
        def addable():
            return any(b.label=="選定一覧に追加" for b in a.button)
        def add(n):
            next(w for w in a.number_input if w.label=="必要な機器の台数").set_value(n).run()
            click("選定一覧に追加")
        def saved():
            rows = [r for group in a.session_state["selected_equipment"].values() for r in group]
            items=list(csv.DictReader(io.StringIO(ui.selection_csv(rows).decode("utf-8-sig"))))
            shown=next(d.value for d in a.dataframe if "必要個数" in d.value)
            assert [str(n) for n in shown["必要個数"]]==[r["必要個数"] for r in items]
            return items
        first="DC電源 5V 必要電力25W"
        run(first)
        add(2)
        run("必要な出力電力 0.025kW　DC電源 出力DC5V")
        add(3)
        verify("異表記更新", [r["必要個数"] for r in saved()], ["3"])
        kind("DC電源")
        a.selectbox(key="filter-電源-output_voltage").set_value("DC5 V")
        a.number_input(key="filter-required-watts").set_value(25.0).run()
        add(4)
        rows=saved()
        duplicates=len(rows)-1
        verify("フォームと原文",[(r["選定条件"],r["手配型式"],r["必要個数"]) for r in rows],[(first,"S8VK-G03005","4")])
        for key in ("filter-required-watts","filter-output-amps"):
            a.number_input(key=key).set_value(0.).run()
            verify(key+" 0",addable(),False)
            a.number_input(key=key).set_value(None).run()
        for expr in ("30Wまたは0W","0Wまたは30W","30W/0kW/25W","0～30W","20～30W"):
            run("DC電源 5V 必要電力"+expr)
            verify(expr,addable(),False)
        verify("確定行を保持",saved(),rows)
        for qty,expr in enumerate(("20Wまたは30W","0.03kW/20W/20W"),5):
            run("DC電源 5V 必要電力"+expr)
            add(qty)
        second=saved()
        duplicates+=len(second)-len(rows)-1
        verify("選択肢の更新",[(r["必要個数"],r.get("供給できる選択肢")) for r in second],[("4",""),("6","20 W")])
        verify("根拠",all(r["仕様根拠"]=="p.2, p.3" and "25 W" in r["電力上限"] and "5 A" in r["電流上限"] for r in second),True)
        for prefix in ("","定格入力AC200V "):
            for load in ("必要電流1.3A","必要電力31.2W","必要電力31.2W 必要電流1300mA","必要電流1.25A"):
                run(f"DC電源 24V 容量区分30W {prefix}{load}")
                table=next((d.value for d in a.dataframe if "候補型式" in d.value),None)
                actual=sorted((r["候補型式"],r["判定"],r["手配候補"]) for _,r in table.iterrows()) if table is not None else []
                ok="1.25" in load
                verify(prefix+load,actual,[(m,"条件一致" if ok else "要確認","追加可" if ok else "要確認")
                                             for m in ("PS5R-VC24","S8VK-G03024")])
                verify("追加 "+prefix+load,addable(),ok)
        verify("外部通信",api.call_count,0)
    out=dict(cases=len(records),passed=sum(x["passed"] for x in records),duplicates=duplicates)
    print(out)
    for r in records:
        if not r["passed"]:print(str(r)[:250])
    args.output.write_text(json.dumps(dict(**out,results=records,rows=second),ensure_ascii=False,indent=2),"utf8")
    return int(out["cases"]!=out["passed"] or duplicates!=0)


if __name__=="__main__":
    raise SystemExit(main())
