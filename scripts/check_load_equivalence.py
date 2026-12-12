"""Metamorphic load tests with a manually transcribed, hash-bound reference.
Run independently of the selector's limit implementation. No network or LLM.
"""
import argparse
import hashlib
import json
from collections import Counter
from decimal import Decimal as D
from pathlib import Path

from panel_rag.registry import DocumentRegistry
from panel_rag.selection import compare, parse_request
from panel_rag.selection_catalog import POWER, registered_catalog


def audit(library, reference, power_only, derating=None):
    docs = DocumentRegistry(library / "documents.json").list_documents()
    products, issues, results = {}, [], []
    groups = json.loads(reference.read_text("utf8"))
    extra = json.loads(derating.read_text("utf8")) if derating else {}
    for doc in docs:
        if not power_only and doc.category != POWER:
            continue
        path = library / "uploads" / (doc.document_id + ".pdf")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != doc.sha256:
            issues.append([doc.file_name, "原本指紋不一致"])
            continue
        items = registered_catalog(path, digest, POWER, library / "selection")
        if not items:
            issues.append([doc.file_name, "読取なし"])
        for p in items:
            if (digest, p.model) in products:
                issues.append([p.model, "重複"])
            products[digest,p.model] = p
    count = len(products)
    ratios = Counter()
    for group in groups:
        for model, v, a, w, page, inputs, order in group["rows"]:
            p = products.pop((group["sha256"], model), None)
            if not p:
                issues.append([model, "抽出漏れ・資料違い"])
                continue
            voltage, rated, capacity = map(D, (v, a, w))
            full = voltage * rated
            ratios["class_above" if capacity > full else "class_below" if capacity < full else "equal"] += 1
            # All three reference sets have terminating decimal divisions where class < V*I.
            samples = [("",rated,capacity,page),(inputs,rated,capacity,page)]
            for scope,upper,confirmed,source_page in extra.pop(model,[]):
                samples.append((scope,D(upper),D(confirmed),source_page))
            for scope,amps,common,source_page in samples:
                edges = {amps, min(amps,common/voltage)}
                previous = 2
                for i in sorted({n+d for n in edges for d in map(D, ("-.001", "0", ".001"))}):
                    watts = i * voltage
                    expected = "対象外" if watts > amps*voltage else "要確認" if watts > common else "条件一致"
                    buy = order and expected == "条件一致"
                    prefix = f"DC電源 {v}V {scope} "
                    amp, power = f"必要電流{i:f}A", f"必要電力{watts:f}W"
                    variants = [amp, power, amp+" "+power, power+" "+amp,
                                f"必要な出力電流{i*1000:f}mA", f"必要な出力電力{watts/1000:f}kW"]
                    observed = []
                    for variant in variants:
                        req = parse_request(prefix + variant)
                        c = compare(req, p)
                        observed.append((c.status, c.orderable))
                        if source_page not in {f.page for _,_,facts in c.checks for f in facts}:
                            issues.append([model,prefix+variant,"出典ページ欠落",source_page])
                        if req.unresolved or sum(r.load for r in req.conditions) != (2 if variant in variants[2:4] else 1):
                            issues.append([model, prefix + variant, "要求の解釈失敗"])
                    level = max({"対象外":0, "要確認":1, "条件一致":2}[s] for s,_ in observed)
                    results.append(dict(model=model, prefix=prefix, variants=variants, actual=observed,
                                        expected=[expected,buy], inconsistent=len(set(observed))>1,
                                        promotion=level>previous, bad=sum(x!=(expected,buy) for x in observed),
                                        false_matches=sum(s=="条件一致" and s!=expected for s,_ in observed),
                                        leaks=sum(b and not buy for _,b in observed),
                                        positives=sum(s==expected=="条件一致" for s,_ in observed)))
                    previous = level
    issues.extend([m, "参照なし"] for _,m in products)
    issues.extend([m, "低減検査の対象を抽出できず"] for m in extra)
    summary = dict(models=count, reference_rows=sum(len(g["rows"]) for g in groups), ratios=dict(ratios),
                   reference_sha256=hashlib.sha256(reference.read_bytes()).hexdigest(), unverified=issues,
                   derating_sha256=hashlib.sha256(derating.read_bytes()).hexdigest() if derating else None,
                   groups=len(results), cases=sum(len(r["actual"]) for r in results))
    for key in ("bad","inconsistent","promotion","false_matches","leaks","positives"):
        summary[key] = sum(r[key] for r in results)
    return summary, results


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library", type=Path, required=True)
    ap.add_argument("--reference", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--power-only", action="store_true")
    ap.add_argument("--derating",type=Path,help="Independently checked input, upper A, supported W and page")
    args = ap.parse_args()
    summary, results = audit(args.library, args.reference, args.power_only, args.derating)
    print(summary)
    args.output.write_text(json.dumps(dict(**summary,results=results),ensure_ascii=False,indent=2), "utf8")
    raise SystemExit(int(bool(summary["bad"] or summary["promotion"] or summary["unverified"] or not summary["positives"])))
