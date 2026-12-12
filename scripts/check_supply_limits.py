"""Independent boundary oracle. Standard library + local app. Never generates expected facts from a verdict."""
import argparse
import hashlib
import json
from decimal import Decimal as D
from pathlib import Path
from panel_rag.registry import DocumentRegistry
from panel_rag.selection import compare, parse_request
from panel_rag.selection_catalog import registered_catalog, POWER


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library",type=Path,required=True)
    ap.add_argument("--power-only",action="store_true",help="Treat an isolated supply-only library as power documents")
    ap.add_argument("--reference",type=Path,required=True,help="Reviewed rows: model, V, A, class W, physical page, input, can_order")
    ap.add_argument("--output",type=Path,required=True)
    args=ap.parse_args()
    refs=json.loads(args.reference.read_text("utf8"))
    records=DocumentRegistry(args.library/"documents.json").list_documents()
    products={}
    issues=[]
    rows=[]
    for doc in records:
        if doc.category!=POWER and not args.power_only:
            continue
        path=args.library/"uploads"/(doc.document_id+".pdf")
        parsed=registered_catalog(path,doc.sha256,POWER,args.library/"selection")
        if not parsed:
            issues.append([doc.file_name,"型式の抽出なし"])
        for p in parsed:
            k=doc.sha256,p.model
            if k in products:issues.append([p.model,"同一資料で重複"])
            products[k]=p
    remaining=set(products)
    for group in refs:
        for model,v,a,w,page,input_text,order in group["rows"]:
            key=group["sha256"],model
            if key not in remaining:
                issues.append([model,"参照行に対応する抽出結果なし"])
                continue
            remaining.remove(key)
            p=products[key]
            volts,amps,capacity=map(D,[v,a,w])
            ceiling=min(volts*amps,capacity)
            # Keep the original 52 queries, including their numerical probes.
            # A lower ordering class alone cannot prove or disprove that the
            # interval up to V*rated A is continuously available.
            def supported(required_w):
                if required_w > volts*amps:
                    return False
                return True if required_w<=capacity else None
            def check(q,ok):
                c=compare(parse_request(q),p)
                actual=[c.status,c.orderable]
                expected=["要確認" if ok is None else "条件一致" if ok else "対象外",bool(ok and order)]
                rows.append(dict(model=model,query=q,expected=expected,actual=actual,passed=expected==actual))
            def datum(label,value):
                s=str(value)
                return s if label=="W" else str(value/1000)
            for scope in ["",input_text]:
                prefix=f"DC電源 出力{v}V {scope} "
                check(prefix+f"容量区分{w}W",True)
                for delta in [D("-.01"),D(0),D(".01")]:
                    load=ceiling+delta
                    for unit in ["W","kW"]:
                        for rating in ["",f"定格出力電流{a}A {w}W "]:
                            check(prefix+rating+"必要電力"+datum(unit,load)+unit,supported(load))
                    for value in [f"{amps+delta}A",f"{(amps+delta)*1000}mA"]:
                        check(prefix+"必要電流"+value+"以上",supported(volts*(amps+delta)))
                        check(prefix+"出力電流"+value+"以下",delta>=0)
                check(prefix+"必要電力"+w+"W",supported(capacity))
                base=compare(parse_request(prefix+f"必要電力{ceiling}W"),p)
                if page not in {f.page for _,_,facts in base.checks for f in facts}:
                    issues.append([model,"根拠ページ欠落",page])
    for digest,model in sorted(remaining):
        issues.append([model,"原本の照合行が未登録",digest])
    bad=[r for r in rows if not r["passed"]]
    result=dict(models=len(products),reference_rows=sum(len(g["rows"]) for g in refs),
                unverified=issues,cases=len(rows),passed=len(rows)-len(bad),
                false_matches=sum(r["actual"][0]=="条件一致" for r in bad if r["expected"][0]!="条件一致"),
                leaked=sum(r["actual"][1] and not r["expected"][1] for r in bad),
                positives=sum(r["actual"][0]=="条件一致" and r["passed"] for r in rows),
                reference_sha256=hashlib.sha256(args.reference.read_bytes()).hexdigest())
    print(result,flush=True)
    args.output.write_text(json.dumps(dict(**result,results=rows),ensure_ascii=False,indent=2),"utf8")
    return int(bool(issues or bad or not rows or not result["positives"]))


if __name__=="__main__":
    raise SystemExit(main())
