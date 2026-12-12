"""Regression checks on local manufacturer PDFs. Does not copy or change any original."""
import argparse
import csv
import io
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from panel_rag.registry import DocumentRegistry
from panel_rag.selection_catalog import POWER, select_equipment, CATALOG_VERSION
from panel_rag.selection_ui import selection_csv

ROOT = Path(__file__).resolve().parents[1]


def library(path, power_only=False):
    docs = DocumentRegistry(path/"documents.json").list_documents()
    if power_only:
        docs = [replace(d, category=POWER) for d in docs]
    paths = {d.document_id:path/"uploads"/(d.document_id+".pdf") for d in docs}
    for d in docs:
        if hashlib.sha256(paths[d.document_id].read_bytes()).hexdigest()!=d.sha256:
            raise ValueError(d.file_name)
    return SimpleNamespace(list_documents=lambda:docs,document_path=paths.get,selection_dir=path/"selection")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy-expectations",action="store_true",help="Replay the superseded current-only expectation")
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--output",type=Path,default=ROOT/"eval/rating-safety-screen.json")
    args=parser.parse_args()
    results=[]
    sources={}
    independent={}
    def check(name, actual, expected):
        results.append(dict(name=name,actual=actual,expected=expected,passed=actual==expected))
        print(name,actual==expected,flush=True)

    for folder in ("hdr60-v052","ndr-regression","puls-regression","phoenix-regression","cosel-regression"):
        service=library(args.data/folder,True)
        docs=service.list_documents()
        sources[folder]=[d.sha256 for d in docs]
        def search(q):
            req,pairs,errors=select_equipment(service,docs,q)
            if errors or req.unresolved:
                raise RuntimeError((errors,req.unresolved))
            return {c.product.model:c for _,c in pairs}
        all_dc=search("DC電源")
        dc24=search("DC電源 出力24V")
        rated=search("DC電源 定格入力AC200V 出力24V")
        independent[folder]=dict(extracted=len(all_dc),matching=sum(c.status=="条件一致" for c in all_dc.values()),
            pending=[k for k,c in all_dc.items() if c.status=="要確認"],
            output24=[k for k,c in dc24.items() if c.status=="条件一致"],
            nominal200=[k for k,c in rated.items() if c.status=="条件一致"])
        expected={"hdr60-v052":(5,1,0),"ndr-regression":(3,1,0),"puls-regression":(2,2,2),
                  "phoenix-regression":(100,62,0),"cosel-regression":(85,12,0)}
        check(folder+" DC・24V・定格AC200V",tuple(sum(c.status=="条件一致" for c in group.values())
                                              for group in (all_dc,dc24,rated)),expected[folder])
        if folder.startswith(("hdr","ndr")):
            model,amps,low=("HDR-60-24",2.5,85) if folder.startswith("hdr") else ("NDR-120-24",5,90)
            for v,state in [(low,"対象外"),(95,"対象外"),(100,"条件一致")]:
                item=search(f"動作範囲AC{v}V DC電源 24V {amps}A以上")[model]
                check(f"{model} p.3 AC{v}V",[item.status,any(f.page==3 for f in item.current_limit.sources)],[state,True])
        if folder.startswith("hdr"):
            check("HDR 定格入力を推定しない",search("入力AC100V DC電源 24V 2.5A以上")["HDR-60-24"].status,"要確認")
        if folder.startswith("ndr"):
            c=search("DC電源 24V 5A以上 120W")["NDR-120-24"]
            check("NDR 24V・5A・120W",[c.status,sorted({f.page for _,_,fs in c.checks for f in fs})],["条件一致",[2]])
            check("NDR 電流超過",search("DC電源 出力24V 5.1A以上")["NDR-120-24"].status,"対象外")
        if folder.startswith("puls"):
            check("PULS 温度別電流を保留",[c.status for c in search("DC電源 24V 5A以上").values()],["要確認","要確認"])
            check("PULS 適用機種と公称電圧",sorted(independent[folder]["output24"]),["CP5.241","CP5.241-C1"])
        if folder.startswith("phoenix"):
            c=next(c for c in dc24.values() if any(f.key=="order_code" and f.value=="2902992" for f in c.product.facts))
            check("結合セルの範囲と注文番号",[c.status,c.product.order_page,
                  next(f.value for f in c.product.facts if f.key=="output_current")],["条件一致",6,"2.5A"])
            check("同一表記の注文番号衝突は保留",[(c.status,c.product.order_page) for c in all_dc.values()
                  if len({f.value for f in c.product.facts if f.key=="order_code"})>1],[("要確認",0)])
            check("混在するUPSの表を混ぜない",any(f.page==11 for c in all_dc.values() for f in c.product.facts),False)
        if folder.startswith("cosel"):
            c=search("DC電源 24V 0.5A以上")["PBA10F-24"]
            check("DC出力見出しの同一型式対応",[c.status,any(f.page==2 and f.label=="DC OUTPUT"
                  and "24V 0.5A" in f.value for f in c.product.facts)],["条件一致",True])
            check("隣の12 V列を除外",dc24["PBA10F-12"].status,"対象外")
            check("複数出力保留",dc24["PBW15F-12"].status,"要確認")
            check("ピーク電流の常時流用を防止",search("DC電源 24V 16.5A以上")["PBA300F-24"].status,"要確認")

    service=library(args.data/"portfolio-equipment")
    docs=service.list_documents()
    sources["portfolio"]=[d.sha256 for d in docs]
    # Independent limits, including a second curve in the same series. The
    # 105 V boundary has a stricter written ceiling, even on the step plot.
    boundaries=[]
    for model,supply,amps,status,page in [
        ("PS5R-VA24","DC100",.3,"対象外",3),("PS5R-VA24","DC105",.3,"対象外",3),
        ("PS5R-VA24","DC106",.3,"条件一致",3),("PS5R-VA24","AC90",.3,"条件一致",3),
        ("PS5R-VD24","DC106",2.1,"要確認",3),("PS5R-VD24","DC139.9",2.5,"対象外",3),
        ("PS5R-VD24","AC99.9",2.5,"対象外",3),("PS5R-VD24","AC200",2.5,"条件一致",3),
        ("S8VK-G06024","DC120",2.25,"条件一致",11),("S8VK-G06024","DC120",2.251,"対象外",11),
        ("S8VK-G06024","AC85",2.5,"対象外",11),("S8VK-G06024","AC90",2.5,"条件一致",11),
        ("S8VK-G03024","DC100",1.25,"対象外",11),
        # p.2–3: 15 W class, 24 V * 0.65 A = 15.6 W. The p.11 factor
        # of 1 does not resolve the disagreement for continuous operation.
        ("S8VK-G01524","DC100",.65,"条件一致" if args.legacy_expectations else "要確認",11)]:
        q=f"動作範囲{supply}V DC電源 24V 必要電流{amps}A以上"
        req,rows,errors=select_equipment(service,docs,q)
        item=next(c for _,c in rows if c.product.model==model)
        pages=sorted({f.page for f in item.current_limit.sources}) if item.current_limit else []
        check(model+" "+q,[item.status,item.orderable,page in pages,req.unresolved,errors],
              [status,status=="条件一致",True,[],[]])
        boundaries.append(dict(model=model,question=q,status=item.status,orderable=item.orderable,pages=pages,
                               reason=item.current_limit.reason if item.current_limit else ""))
    ui_settings=SimpleNamespace(llm_provider="extractive",embedding_model="offline",top_k=5,min_relevance_score=.72)
    with patch("panel_rag.bootstrap.build_service",return_value=(service,ui_settings)), patch("openai.OpenAI") as api:
        a=AppTest.from_file(str(ROOT/"streamlit_app.py"),default_timeout=240).run()
        def button(name):
            return next(b for b in a.button if b.label==name)
        def table(key):
            if a.exception or a.error:
                raise RuntimeError(str(a.exception)+str(a.error))
            return next(d.value for d in a.dataframe if key in d.value)
        def search_ui(query):
            a.text_input(key="question").set_value(query).run()
            button("候補を検索").click().run()
            if not any("候補型式" in d.value for d in a.dataframe):
                assert not a.exception and not a.error and any("条件一致 0件" in w.value for w in a.markdown)
                return []
            t=table("候補型式")
            return sorted(t.loc[t["判定"]=="条件一致","候補型式"].tolist())
        def orderable():
            return any(b.label=="選定一覧に追加" for b in a.button)
        def select_model(group, model):
            radio=next(r for r in a.radio if r.label=="詳細を確認する候補")
            if radio.value!=group:
                radio.set_value(group).run()
            w=next(w for w in a.selectbox if w.label=="候補型式・出典")
            w.set_value(next(i for i,v in enumerate(w.options) if v.startswith(model+"　"))).run()

        a.selectbox(key="equipment-kind").set_value("型式・文章で検索").run()
        for query,count in [("DC電源 出力24V 2A以上",8),("DC電源 24V 30～60W",4),("DC電源 24V 30W～60W",4),
                            ("DC電源 24V 30W以上 60W以下",4),("丸形の押し釦",2),("丸形の押しボタン",2)]:
            check(query,len(search_ui(query)),count)
        both=["PS5R-VD24","S8VK-G06024"]
        # p.3 explicitly groups models. The left ramp and right step are different.
        # The second supplier's p.11 DC coefficient applies independently.
        cases=[("DC100",2.5,[]),("DC105",2.5,[]),("DC106",2.5,[]),("DC120",2.5,[]),
               ("DC140",2.5,both[:1]),("AC90",2.5,both[1:]),("AC100",2.5,both),
               ("AC200",2.5,both),("DC100",2.25,both[1:]),("DC100",2.0,both)]
        for supply,amps,expected in cases:
            query=f"動作範囲{supply}V、DC24V出力のDC電源 60W {amps}A以上"
            models=search_ui(query)
            check(query,models,expected)
            allowed=both[0] in expected
            select_model("条件一致" if allowed else "対象外",both[0])
            check("手配可否 "+query,orderable(),allowed)
            check("曲線のページ "+query,any("p.3" in w.value and "25°C" in w.value for w in a.warning),True)
            if supply in ("DC100","DC105"):
                check("負荷制限と原本ページ "+query,any("2.0 A" in w.value and "p.1" in w.value and
                      "p.2" in w.value for w in a.warning),True)
        query="動作範囲DC120V、DC24V出力のDC電源 60W 2.1A以上"
        check(query,search_ui(query),both[1:])
        select_model("要確認",both[0])
        check("傾斜部の上限を推測せず手配保留",orderable(),False)
        for term,expected in [("定格出力電流2A",[]),("定格出力電流2A以下",[]),("定格出力電流2.5A",both),
                              ("必要電流2A以上",both),("必要出力電流2000mA以上",both),
                              ("必要電力60W",[]),("必要な出力電力0.05kW",both[1:]),("必要な出力電流2A以上",both)]:
            models=search_ui("動作範囲DC100V DC電源 24V 60W "+term)
            check(term,models,expected)
        select_model("条件一致",both[0])
        chosen = [d.document_id+"/"+m for d in docs for m in models
                  if (m.startswith("PS5R") and d.file_name.startswith("idec_power"))
                  or (m.startswith("S8VK") and d.file_name.startswith("omron_power"))]
        a.multiselect(key="comparison-電源").set_value(chosen).run()
        diff=table("比較")
        check("表示した上限と定格を区別", "2.0 A" in str(diff.to_dict()) and "負荷制限を確認" in diff["比較"].tolist(), True)
        button("選定一覧に追加").click().run()
        check("選定一覧に計算根拠を記録","2.0 A" in table("必要個数")["負荷制限"].iloc[0],True)
        rows=table("必要個数").to_dict("records")
        exported=list(csv.DictReader(io.StringIO(selection_csv(rows).decode("utf-8-sig"))))
        check("出力は選んだ1台の根拠だけ",[(r["手配型式"],r["必要個数"],r["仕様根拠"]) for r in exported],
              [("PS5R-VD24","1","p.1, p.2, p.3")])
        check("定格・上限・要求を別々に出力",("2.5 A" in exported[0]["定格出力電流"] and
              "2.0 A" in exported[0]["電流上限"] and "48" in exported[0]["電力上限"] and
              "必要な出力電流" in exported[0]["照合項目"]),True)
        button("表示中の選定をクリア").click().run()
        for condition in ("横向き取付","周囲温度50℃"):
            check(condition,search_ui("DC電源 24V 60W 2A以上 "+condition),[])
            check(condition+" 手配不可",orderable(),False)
        a.selectbox(key="equipment-kind").set_value("DC電源").run()
        a.radio(key="input-basis").set_value("operating_input_voltage").run()
        a.selectbox(key="filter-電源-input_voltage").set_value("DC100 V").run()
        a.selectbox(key="filter-電源-output_voltage").set_value("DC24 V").run()
        a.multiselect(key="filter-power").set_value(["60 W"]).run()
        for supply,amps,expected in cases:
            a.selectbox(key="filter-電源-input_voltage").set_value(supply+" V").run()
            a.number_input(key="filter-output-amps").set_value(amps).run()
            t=next((d.value for d in a.dataframe if "候補型式" in d.value),None)
            assert not a.exception and not a.error
            check(f"フォーム {supply}V {amps}A以上",
                  [] if t is None else sorted(t.loc[t["判定"]=="条件一致","候補型式"].tolist()),expected)
        a.number_input(key="filter-rated-amps").set_value(2.5).run()
        for needed,expected in [(48,both),(50,both[1:]),(60,[])]:
            a.number_input(key="filter-required-watts").set_value(needed).run()
            t=next((d.value for d in a.dataframe if "候補型式" in d.value),None)
            assert not a.exception and not a.error
            check(f"定格2.5A＋必要電流2A＋必要電力{needed}W",
                  [] if t is None else sorted(t.loc[t["判定"]=="条件一致","候補型式"].tolist()),expected)
        check("全件除外後に選定・保存操作なし",orderable() or bool(a.get("download_button")),False)
        api.assert_not_called()
    result=dict(catalog_version=CATALOG_VERSION,source_sha256=sources,independent=independent,boundaries=boundaries,
                passed=sum(r["passed"] for r in results),cases=len(results),results=results,openai_calls=api.call_count)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False),"utf-8")
    return int(result["passed"]!=result["cases"])


if __name__=="__main__":
    raise SystemExit(main())
