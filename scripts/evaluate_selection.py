"""Replay condition-based selection against separately downloaded, hash-pinned PDFs."""
import argparse
import hashlib
import json
from pathlib import Path

from panel_rag.models import DocumentRecord
from panel_rag.selection_catalog import select_equipment


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents",type=Path,nargs="+",required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--dataset",type=Path,default=Path("benchmarks/equipment_selection.json"))
    args=parser.parse_args()
    dataset=json.loads(args.dataset.read_text("utf-8"))
    records={}
    paths={}
    for s in dataset["sources"]:
        path=next((folder/s["file"] for folder in args.documents if (folder/s["file"]).is_file()),None)
        if not path or hashlib.sha256(path.read_bytes()).hexdigest()!=s["sha256"]:
            parser.error("PDF missing or different revision: "+s["file"])
        paths[s["id"]]=path
        records[s["id"]]=DocumentRecord(s["id"],s["sha256"],s["file"],s["pages"],0,"",s["category"])
    class Originals:
        document_path=staticmethod(paths.get)
    results=[]
    for case in dataset["cases"]:
        scope=[records[k] for k in case["documents"]]
        request,candidates,unchecked=select_equipment(Originals(),scope,case["query"])
        found=sorted(c.product.model for _,c in candidates if c.status=="条件一致")
        ok=found==sorted(case["matches"])
        inspected=[]
        for expected in case.get("inspect",[]):
            pair=next(((d,c) for d,c in candidates if d.document_id==expected["doc"]
                       and c.product.model==expected["model"]),None)
            if not pair:
                inspected.append({"model":expected["model"],"found":False})
                ok=False
                continue
            _,c=pair
            proof={req.key:sorted({f.page for f in facts}) for req,_,facts in c.checks}
            reasons={req.key:status for req,status,_ in c.checks}
            parts=[[a.code,a.quantity,a.page] for a in c.product.parts]
            ok=ok and c.status==expected["status"] and all(n in proof.get(k,[]) for k,n in expected.get("pages",{}).items())
            ok=ok and all(reasons.get(k)==v for k,v in expected.get("reasons",{}).items())
            if "parts" in expected: ok=ok and parts==expected["parts"]
            if "order_page" in expected: ok=ok and c.product.order_page==expected["order_page"]
            inspected.append(dict(model=c.product.model,status=c.status,pages=proof,reasons=reasons,
                                  parts=parts,order_page=c.product.order_page))
        results.append(dict(id=case["id"],passed=ok,matches=found,inspect=inspected,
                            unresolved=request.unresolved,unparsed_documents=unchecked))
        print(case["id"],ok,len(found),flush=True)
    report={"dataset_sha256":hashlib.sha256(args.dataset.read_bytes()).hexdigest(),
            "passed":sum(r["passed"] for r in results),"total":len(results),"results":results}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),"utf-8")
    return 0 if report["passed"]==report["total"] else 1


if __name__=="__main__":
    raise SystemExit(main())
