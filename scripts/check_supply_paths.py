"""Exercise Streamlit, compare the two entry paths and audit additions, history and CSV."""
import argparse
import csv
from decimal import Decimal
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from check_conditional_power import library
from panel_rag.selection import criterion
from panel_rag.selection_catalog import BUTTON, select_equipment
from panel_rag import selection_ui as ui

ROOT=Path(__file__).resolve().parents[1]


def signature(req):
    def value(x):
        return str(Decimal(x).normalize()) if x.replace(".","",1).isdigit() else x
    return sorted((criterion(r.key),r.mode,value(r.value),value(r.high),r.load,
                   r.relation or "=",tuple(map(value,r.alternatives))) for r in req.conditions)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--legacy-expectations",action="store_true",help="Replay the superseded current-only expectation")
    ap.add_argument("--data",type=Path,required=True)
    ap.add_argument("--output",type=Path,required=True)
    args=ap.parse_args()
    service=library(args.data/"portfolio-equipment")
    settings=SimpleNamespace(llm_provider="extractive",embedding_model="offline",top_k=5,min_relevance_score=.72)
    results=[]
    def test(name,a,b):
        result=dict(name=name,passed=a==b,actual=a,expected=b)
        results.append(result)
        if not result["passed"]:
            print("FAIL",name,str(a)[:200],str(b)[:200],flush=True)

    capture={}
    original=ui.selection_view
    def spy(service,documents,text,result):
        req,rows,errors=result
        capture["latest"]=dict(conditions=signature(req),unresolved=req.unresolved,errors=errors,
            models=sorted((d.document_id,c.product.model,c.status,c.orderable) for d,c in rows))
        return original(service,documents,text,result)

    # Oracles from the corresponding model columns. An entry in a technical
    # table without an order reference is usable for search, not dispatch.
    for folder,model,volts,demand,status,page,order in [
        ("hdr60-v052","HDR-60-24",24,"必要電力60W","条件一致",2,False),
        ("ndr-regression","NDR-120-24",24,"必要電力120.01W","対象外",2,False),
        ("puls-regression","CP5.241",24,"必要電力120W","要確認",2,False),
        ("phoenix-regression","UNO-PS/1AC/24DC/ 60W",24,"必要電力60.01W","対象外",6,False),
        # p.6 gives Output Current and an order number. No continuous
        # rating column. A wattage embedded in the description is no proof.
        ("phoenix-regression","UNO-PS/1AC/24DC/ 60W",24,"必要電流2.5A",
         "条件一致" if args.legacy_expectations else "要確認",6,args.legacy_expectations),
        ("cosel-regression","PBA10F-24",24,"必要電力12W","条件一致",2,False),
        ("cosel-regression","PBA10F-24",24,"必要電力12.01W","対象外",2,False),
        ("cosel-regression","PBA300F-24",24,"必要電力330W","要確認",16,False),
    ]:
        independent=library(args.data/folder,True)
        q=f"DC電源 {volts}V {demand}"
        r,items,errors=select_equipment(independent,independent.list_documents(),q)
        c=next(c for _,c in items if c.product.model==model)
        pages={f.page for _,_,facts in c.checks for f in facts}
        test(model+" "+q,[c.status,c.orderable,page in pages,r.unresolved,errors],[status,order,True,[],[]])

    with patch("panel_rag.bootstrap.build_service",return_value=(service,settings)), patch("openai.OpenAI") as api, \
            patch.object(ui,"selection_view",side_effect=spy):
        a=AppTest.from_file(str(ROOT/"streamlit_app.py"),default_timeout=240).run()
        def kind(name):
            a.selectbox(key="equipment-kind").set_value(name).run()
        def button(label):
            return next(b for b in a.button if b.label==label)
        def get(label,widgets):
            return next(w for w in widgets if w.label.startswith(label))
        def addable():
            return any(b.label=="選定一覧に追加" for b in a.button)
        def snapshot():
            if a.exception or a.error:
                raise RuntimeError(str(a.exception)+str(a.error))
            return capture.pop("latest")
        def matched(record):
            return sorted(m for d,m,status,o in record["models"] if status=="条件一致")
        def query(text):
            if a.selectbox(key="equipment-kind").value!="型式・文章で検索":
                kind("型式・文章で検索")
            a.text_input(key="question").set_value(text).run()
            button("候補を検索").click().run()
            return snapshot()
        def saved():
            t=next(d.value for d in a.dataframe if "必要個数" in d.value)
            return list(csv.DictReader(io.StringIO(ui.selection_csv(t.to_dict("records")).decode("utf-8-sig"))))
        def detail(model):
            w=get("候補型式・出典",a.selectbox)
            w.set_value(next(i for i,x in enumerate(w.options) if x.startswith(model+"　"))).run()
        def same(text,form,count):
            other=query(text)
            test(text+" 条件・型式別判定・手配可否",other,form)
            test(text+" 一致件数",len(matched(other)),count)
            test(text+" 未解釈",other["unresolved"],[])
        model="S8VK-G03005"
        forms=[]
        kind("DC電源")
        a.selectbox(key="filter-電源-output_voltage").set_value("DC5 V")
        for w in [30,25.01,25]:
            a.number_input(key="filter-required-watts").set_value(float(w)).run()
            f=snapshot()
            forms.append((f"DC電源 5V 必要電力{w}W",f,int(w<=25)))
            test("フォーム・追加 "+str(w),addable(),w<=25)
        button("選定一覧に追加").click().run()
        test("フォーム・選定",saved()[0]["選定機器"],model)
        button("表示中の選定をクリア").click().run()
        a.number_input(key="filter-required-watts").set_value(None)
        a.multiselect(key="filter-power").set_value(["30 W"]).run()
        forms.append(("DC電源 5V 容量区分30W",snapshot(),1))
        a.selectbox(key="filter-電源-output_voltage").set_value("DC24 V")
        a.selectbox(key="filter-電源-input_voltage").set_value("AC200 V")
        a.multiselect(key="filter-power").set_value(["30 W","60 W"])
        a.number_input(key="filter-output-amps").set_value(2.0)
        a.number_input(key="filter-rated-amps").set_value(2.5).run()
        forms.append(("定格入力AC200V DC電源 24V 30/60W 必要電流2A以上 定格出力電流2.5A",snapshot(),2))
        a.radio(key="input-basis").set_value("operating_input_voltage").run()
        forms.append(("動作範囲AC200V DC電源 24V 30/60W 必要電流2A以上 定格出力電流2.5A",snapshot(),2))
        for t,form,n in forms:
            same(t,form,n)
            if "必要電力" in t:
                test(t+" 自由入力・追加",addable(),n==1)
        for clause,count in [("2A以下",5),("電流2A以下",5),("出力電流2A以下",5),("定格出力電流2A以下",5),
                       ("必要電流2A以下",8),("出力電流2A～3A",2),("出力電流1.5A以上 出力電流2A以下",0)]:
            test(clause,len(matched(query("DC電源 24V "+clause))),count)
        q1="DC電源 5V 必要電力25W"
        q2="DC電源 5V 必要電力20Wまたは30W"
        for t in (q1,q2):
            query(t)
            button("選定一覧に追加").click().run()
        rows=saved()
        test("異なる要求の記録",[(r["選定条件"],r["手配型式"]) for r in rows],[(q1,model),(q2,model)])
        test("供給できる選択肢",rows[-1]["供給できる選択肢"],"20 W")
        test("定格・上限・原本",all("30 W" in r["定格出力容量"] and "25 W" in r["電力上限"] and
             "5 A" in r["定格出力電流"] and r["仕様根拠"]=="p.2, p.3" for r in rows),True)
        get("必要な機器の台数",a.number_input).set_value(2).run()
        button("選定一覧に追加").click().run()
        test("同条件で台数を更新",[r["必要個数"] for r in saved()],["1","2"])
        query("DC電源 5V 必要電力30W")
        test("対象外の再追加を防止",[addable(),len(saved())],[False,2])
        query("DC電源 5V 必要電力25W 仕様不明")
        test("未解釈の再追加を防止",[addable(),len(saved())],[False,2])
        query("DC電源 5V 15/30W")
        options=a.multiselect(key="comparison-電源")
        chosen=[d.document_id+"/"+m for d in service.list_documents() if "omron_power" in d.file_name
                for m in ["S8VK-G01505",model]]
        options.set_value(chosen).run()
        table=next(d.value for d in a.dataframe if "比較" in d.value)
        test("比較の定格と計算値",all(x in str(table.to_dict()) for x in ("25 W","30 W","15 W")),True)
        detail("S8VK-G01505")
        button("選定一覧に追加").click().run()
        test("機種を変更した後の一覧",[r["選定機器"] for r in saved()],[model,model,"S8VK-G01505"])
        button("表示中の選定をクリア").click().run()
        kind("押し釦")
        forms=[("押し釦",snapshot(),2)]
        a.selectbox(key=f"filter-{BUTTON}-shape").set_value("丸形")
        get("取付穴径",a.number_input).set_value(22.0).run()
        forms.append(("丸形の押しボタン 取付穴径22mm",snapshot(),2))
        get("接点定格",a.selectbox).set_value("AC-15 · 240 V · 3 A").run()
        forms.append(("丸形の押釦 φ22mm 接点定格 AC-15 240V 3A",snapshot(),1))
        for k,v in [("contacts","1a1b"),("illumination","照光"),("lamp_voltage","DC24 V"),
                    ("operation","モーメンタリ"),("color","緑")]:
            a.selectbox(key=f"filter-{BUTTON}-{k}").set_value(v)
        a.run()
        forms.append(("丸形の照光押し釦 φ22 緑 1a1b モーメンタリ 接点定格 AC-15 240V 3A 照光電圧DC24V",snapshot(),1))
        a.selectbox(key=f"filter-{BUTTON}-illumination").set_value("非照光").run()
        test("非照光なら電圧解除",any(w.key==f"filter-{BUTTON}-lamp_voltage" for w in a.selectbox),False)
        a.selectbox(key=f"filter-{BUTTON}-illumination").set_value("照光").run()
        test("再照光で復元しない",a.selectbox(key=f"filter-{BUTTON}-lamp_voltage").value,None)
        for t,form,n in forms:same(t,form,n)
        test("接点定格のみ",matched(query("押し釦 接点定格 AC-15 240V 3A")),["XB5AW33B5"])
        test("外部API",api.call_count,0)
    report=dict(cases=len(results),passed=sum(r["passed"] for r in results),results=results)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),"utf8")
    print(report["passed"],"/",report["cases"])
    return int(report["passed"]!=report["cases"])


if __name__=="__main__":
    raise SystemExit(main())
