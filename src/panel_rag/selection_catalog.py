"""Read selection evidence from registered originals. Keep each document's models separate."""
from __future__ import annotations

import hashlib
import json
import re
from tempfile import NamedTemporaryFile
from collections import Counter, defaultdict
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

import pymupdf

from .categories import UNCATEGORIZED
from .equipment_names import equipment_words
from .matrix_binding import read_document, read_explicit_page
from .power_tables import manual_outputs, matrix_evidence, order_rows, summary_outputs, output_constraint
from .load_curves import attach_load_rules
from .selection import LoadRule
from .selection import Fact, Part, Product, Request, compare, contact_point, parse_request, input_facts, normalized

CODE = r"(?=[A-Z0-9.-]*[A-Z])(?=[A-Z0-9.-]*[0-9])[A-Z0-9]+(?:[-.][A-Z0-9]+)*"
POWER = "電源"
BUTTON = "押しボタン・表示灯"
FIELDS = {
    "product or component type":"illumination", "bulb type":"illumination","照光方式":"illumination",
    "mounting diameter":"diameter", "barrel size":"diameter","取付径":"diameter",
    "operator profile":"color","operator color":"color","操作部色":"color",
    "type of operator":"operation","action":"operation","動作方式":"operation",
    "contacts type and composition":"contacts","contact type":"contacts","接点構成":"contacts",
    "illumination voltage":"lamp_voltage","lamp voltage":"lamp_voltage","照光電圧":"lamp_voltage",
    "input voltage":"rated_input_voltage","入力電圧":"rated_input_voltage","output voltage":"output_voltage",
    "rated input voltage":"rated_input_voltage", "定格入力電圧":"rated_input_voltage",
    "operating input voltage":"operating_input_voltage", "動作入力電圧":"operating_input_voltage",
    "input voltage range":"operating_input_voltage","入力電圧範囲":"operating_input_voltage",
    "light source":"light_source","光源":"light_source","operator type":"profile",
    "出力電圧":"output_voltage","rated output current":"output_current","定格出力電流":"output_current",
    "output capacity":"power", "rated output power":"power", "定格出力容量":"power",
    "定格出力電力":"power", "continuous output current":"output_current",
    "shape of signaling unit head":"shape", "operator shape":"shape", "操作部形状":"shape",
    "contact rating":"contact_rating", "接点定格":"contact_rating",
}


def text_lines(page):
    """Horizontal PDF text only; ignore vertical disclaimers in the page margin."""
    rows=[]
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines",[]):
            if abs(line["dir"][1])>.02 or line["dir"][0]<0: continue
            value=" ".join("".join(s["text"] for s in line["spans"]).split())
            if value: rows.append((line["bbox"],value))
    return rows


def operational_ratings(page, binding_page):
    for block in page.get_text("blocks"):
        lines = block[4].splitlines()
        if not lines or lines[0].strip().casefold() not in (
            "[ie] rated operational current", "rated operational current", "接点定格"
        ):
            continue
        for value in lines[1:]:
            if contact_point(value) is None:
                break
            yield Fact("contact_rating", value, lines[0], page.number + 1, binding_page=binding_page)


def sheet_product(page, family):
    lines=text_lines(page)
    top=[v for b,v in lines if b[1]<page.rect.height*.19]
    code_rx=rf"(?:Product datasheet\s+|Data sheet\s*[-—:]\s*|注文型式[:：]\s*)?({CODE})(?: Cut Sheet)?"
    codes={m[1] for s in top if (m:=re.fullmatch(code_rx,s))}
    if len(codes)!=1: return None
    model=codes.pop()
    if not any(re.search("data ?sheet|cut sheet|注文型式",v,re.I) for v in top): return None
    # Reject multi-product spec sheets. Codes in another model heading cannot
    # be the owner of the first heading's properties.
    if any(m[1].casefold()!=model.casefold() for _,s in lines
           if (m:=re.fullmatch(rf"(?:model|型式|注文型式)\s*[:：]\s*({CODE})",s,re.I))):
        return None
    # A second unlabelled stand-alone heading breaks the first model's scope.
    for box,value in lines:
        if value==model or not re.fullmatch(CODE,value): continue
        if not any(b!=box and abs(b[1]-box[1])<1.6 and b[2]<box[0] for b,_ in lines):
            return None
    pairs=[]
    qualifiers=[]
    standalone=[]
    for box,label in lines:
        right=sorted((b[0],v) for b,v in lines if b[0]>=box[2]+1 and abs(b[1]-box[1])<1.6)
        if right:
            pairs.append((label,right[0][1]))
            if len(right)>1 and family==POWER and output_constraint(label,right[0][1],page.number+1):
                qualifiers.append(Fact("limit_unknown"," / ".join(s for _,s in right),label,page.number+1))
        elif (m:=re.fullmatch(r"([^:：]+)[:：]\s*(.+)",label)): pairs.append(m.groups())
        elif not any(b[2]<box[0] and abs(b[1]-box[1])<1.6 for b,_ in lines):
            standalone.append(label)
    def field(name): return [v.lower() for label,v in pairs if label.lower()==name]
    types=field("product or component type")+field("item")+field("機器種別")
    if family==BUTTON and not any(re.fullmatch(r"(?:illuminated |non-illuminated )?push[ -]?button|(?:照光)?押しボタン",equipment_words(v)) for v in types): return None
    if family==POWER and not any(re.search(r"power suppl|電源",v) for v in types): return None
    product=Product(model,family)
    if family==POWER and any(re.search(r"multi[- ]?output|dual[- ]?output|adjustable output|可変出力|多出力|複数出力",v,re.I)
                             for v in types):
        product.facts.append(Fact("output_scope"," / ".join(types),"出力別の対応未確定",page.number+1))
    num=page.number+1
    if family==POWER:
        product.facts.extend(qualifiers)
        for label,value in [*pairs,*((s,"") for s in standalone)]:
            if label.lower() in FIELDS:
                continue
            if constraint:=output_constraint(label,value,num):
                product.facts.append(constraint)
            elif re.fullmatch(r"(?:notes?|remarks?|注意|備考)\s*\d*",label,re.I):
                if note:=output_constraint(value,"",num):
                    product.facts.append(note)
    light=bool(field("light source") or field("bulb type"))
    description = " ".join(value for _, value in lines)
    for label,v in pairs:
        key=FIELDS.get(label.lower())
        if light and family == BUTTON:
            if label.casefold() == "[us] rated supply voltage":
                key = "lamp_voltage"
            elif label.casefold() == "voltage rating":
                # On a mixed contact/lamp sheet a generic voltage needs a
                # second, local statement attaching it to the operator.
                operator_voltage = (
                    r"\boperator:\s*(?:(?!\b(?:contact|rating)\b)[^.;:]){0,120}?"
                    + re.escape(v) + r"\s*,\s*full voltage\b"
                )
                if re.search(operator_voltage, description, re.I):
                    key = "lamp_voltage"
        if key and not (family == POWER and key == "illumination"):
            product.facts.append(Fact(key,v,label,num))
            extra = {"illumination":"light_source", "color":"profile", "lamp_voltage":"lamp_frequency"}.get(key)
            if extra and normalized(subfield := Fact(extra,v,label,num)) is not None:
                product.facts.append(subfield)
    if (any(re.search(r"\bcomplete\s+(?:illum\w*\s+)?push[ -]?button|完成品|注文型式",s,re.I) for s in top)
        or any(v in ("complete product","complete unit") for v in field("device presentation")+field("design of the product"))):
        product.order_page=num
    product.separate_order=any(re.fullmatch(r"order (?:all )?components separately|全構成品を個別手配",s,re.I) for _,s in lines)
    if product.separate_order: product.order_page=0
    return product


def component_list(expression: str, page: int):
    """An additive bill of materials for one unit. Alternatives/ellipsis are ambiguous."""
    counts=Counter()
    for item in expression.split("+"):
        m=re.fullmatch(rf"\s*(?:([1-9]\d*)\s*[×x*]\s*)?({CODE})(?:\s*[×x*]\s*([1-9]\d*))?\s*",item)
        if not m or (m[1] and m[3]): return ()
        counts[m[2]]+=int(m[1] or m[3] or 1)
    return tuple(Part(code,qty,page) for code,qty in counts.items())


def assemblies(page):
    """A complete-unit reference immediately above a same-column additive expression."""
    text=page.get_text()
    if not re.search(r"complete units|構成品一覧|部品構成|部品組合せ|bill of materials",text,re.I): return {}
    if not re.search(r"push[ -]?buttons?|押しボタン",equipment_words(text),re.I): return {}
    lines=text_lines(page)
    result=defaultdict(set)
    for box,formula in lines:
        if "+" not in formula: continue
        inline=re.fullmatch(rf"({CODE})\s*=\s*(.+)",formula)
        if inline:
            model,expression=inline.groups()
        else:
            if not (formula.startswith("(") and formula.endswith(")")): continue
            # Require the immediately preceding line in the same reference column.
            above=[(b[1],v) for b,v in lines if abs(b[0]-box[0])<=1.5 and 0<box[1]-b[1]<=1.5*(box[3]-box[1])]
            if not above: continue
            highest=max(y for y,_ in above)
            owners=[v for y,v in above if y==highest]
            if len(owners)!=1 or not re.fullmatch(CODE,owners[0]): continue
            model,expression=owners[0],formula[1:-1]
        parts=component_list(expression,page.number+1)
        if parts: result[model].add(parts)
    return result


def model_row_voltages(page):
    """A MODEL group spanning rows with literal '24V DC output' and order codes."""
    found=[]
    for table in page.find_tables().tables:
        rows=table.extract()
        for ri,row in enumerate(rows):
            for col,label in enumerate(row):
                if not label or not (m:=re.fullmatch(r"(\d+(?:\.\d+)?\s*V\s*(?:DC|AC))\s+output",label.strip(),re.I)): continue
                box=table.rows[ri].cells[col]
                if not box: continue
                y=(box[1]+box[3])/2
                if not any((v or "").strip().casefold() in ("model","型式","形名")
                           and b and b[0]<box[0] and b[1]<=y<=b[3]
                           for r,values in enumerate(rows[:ri+1])
                           for v,b in zip(values[:col],table.rows[r].cells[:col])): continue
                for model,b in zip(row[col+1:],table.rows[ri].cells[col+1:]):
                    if model and b and re.fullmatch(CODE,model.strip()) and abs(b[1]-box[1])<1 and abs(b[3]-box[3])<1:
                        found.append((model.strip(),Fact("output_voltage",m[1],label,page.number+1)))
    return found


@lru_cache(maxsize=48)
def read_catalog(path: Path, digest: str, family: str):
    """Digest is the registration identity; never combine sources by filename or family prefix."""
    products={}
    recipes=defaultdict(list)
    sheet_owners = {}
    with pymupdf.open(path) as pdf:
        if not pdf.is_pdf: raise ValueError("PDF形式を確認できません。")
        first=equipment_words(pdf[0].get_text()).lower()
        power_title=bool(re.search(r"power\s+suppl(?:y|ies)|電源",first))
        for page in pdf:
            raw=page.get_text()
            if family==BUTTON:
                for model,variants in assemblies(page).items(): recipes[model].extend(variants)
            if re.search(r"data\s*sheet|cut sheet|注文型式",raw,re.I):
                product=sheet_product(page,family)
                if product:
                    sheet_owners[page.number] = product.model
                    previous=products.setdefault(product.model,product)
                    if previous is not product: previous.facts.extend(product.facts)
            if family!=POWER: continue
            if re.search(r"\bthe power supply is\b",raw,re.I): power_title=True
            if re.search(r"manual|operating instructions",raw,re.I) and re.search(r"technical data",raw,re.I):
                for product in manual_outputs(text_lines(page),page.number+1,CODE):
                    products.setdefault(product.model,product)
            if (re.search(r"(?:AC|DC)\s+Input\s+to\s+DC\s+Output",raw,re.I)
                    and re.search(r"power suppl(?:y|ies)",raw,re.I) and re.search(r"order\s*#",raw,re.I)
                    and re.search(r"output\s+voltage",raw,re.I) and re.search(r"output\s+current",raw,re.I)):
                for table in page.find_tables().tables:
                    for product in order_rows(table,page.number+1):
                        previous = products.setdefault(product.model,product)
                        if previous is not product:
                            previous.facts.extend(product.facts)
                            if len({f.value for f in previous.facts if f.key=="order_code"})!=1:
                                previous.order_page = 0
                                previous.series_only = True
            if not power_title and not re.search(r"line regulation",raw,re.I):
                continue
            if re.search(r"\bmodel\b|part\s*number|型式|形名",raw,re.I) and re.search(r"output|出力",raw,re.I):
                facts = read_explicit_page(path,page.number+1,include_rated_input=True)
                for fact in (facts if power_title else matrix_evidence(raw,facts)):
                    add_power_fact(products,page.number+1,fact)
                if power_title and re.search(r"DC\s+OUTPUT|直流出力",raw,re.I):
                    for table in page.find_tables().tables:
                        summary_outputs(table,page.number+1,products)
                if re.search(r"V\s*(?:DC|AC)\s+output",raw,re.I):
                    for model,bound in model_row_voltages(page):
                        products.setdefault(model,Product(model,POWER)).facts.append(bound)
        if family == BUTTON:
            # A continuation page must be bracketed by two headings naming the
            # same exact product. Stop at any intervening datasheet/model heading.
            current = None
            pending = []
            for page in pdf:
                text = page.get_text()
                if re.search(r"data\s*sheet|cut sheet|注文型式", text, re.I):
                    headings = {v for b,v in text_lines(page) if b[1] < page.rect.height*.19}
                    owner = sheet_owners.get(page.number)
                    if owner is None and current in headings:
                        owners = {v for v in headings if re.fullmatch(CODE, v)}
                        if owners == {current}:
                            owner = current
                    if owner is not None:
                        product = products[owner]
                        if owner == current:
                            product.facts.extend(pending)
                        binding_page = page.number + 1
                        product.facts.extend(operational_ratings(page, binding_page))
                    current, pending = owner, []
                elif current:
                    if re.search(r"(?im)^\s*(?:model|型式)\s*[:：]", text):
                        current, pending = None, []
                    else:
                        pending.extend(operational_ratings(page, binding_page))
    if family==POWER and products and power_title:
        for page,facts in read_document(path).items():
            for fact in facts: add_power_fact(products,page,fact)
    if family==POWER and products:
        with pymupdf.open(path) as pdf:
            attach_load_rules(pdf,products,text_lines)
    for model,variants in recipes.items():
        by_parts={tuple(sorted((p.code,p.quantity) for p in parts)) for parts in variants}
        product=products.setdefault(model,Product(model,BUTTON))
        if len(by_parts)==1: product.parts=variants[0]
    for product in products.values():
        product.facts = list(dict.fromkeys(view for f in product.facts for view in input_facts(f)))
    return tuple(products.values())


def add_power_fact(products,page,fact):
    if fact["property"] not in ("input_voltage","rated_input_voltage","output_voltage","output_current","power"): return
    model=fact["model"]
    if not re.fullmatch(CODE,model,re.I): return
    product=products.setdefault(model,Product(model,POWER))
    binding=fact.get("binding") or {}
    bound=Fact(fact["property"],fact["value"],fact["original_label"],page,
               tuple(fact["conditions"]),binding.get("page",page))
    if bound not in product.facts: product.facts.append(bound)
    if "literal catalogue model" in fact.get("provenance",""):
        product.order_page=page


CATALOG_VERSION = 13  # re-read mixed continuous/peak rows, including unresolved pairs


def _encode(products):
    records = [asdict(p) for p in products]
    for p, record in zip(products, records):
        for f, row in zip(p.facts, record["facts"]):
            row["normalized"] = normalized(f)
            row["unit"] = ("V" if f.key.endswith("voltage") else
                           {"power":"W","output_current":"A","diameter":"mm"}.get(f.key))
    return json.dumps(records, ensure_ascii=False, default=str, sort_keys=True)


def _decode(records):
    for row in records:
        facts = []
        for item in row.pop("facts"):
            item.pop("unit")
            item.pop("normalized")
            item["scope"] = tuple(item["scope"])
            if item.get("rule"):
                item["rule"] = LoadRule(**item["rule"])
            facts.append(Fact(**item))
        parts = tuple(Part(**part) for part in row.pop("parts"))
        yield Product(**row, facts=facts, parts=parts)


def registered_catalog(path, digest, family, directory):
    """Use only hash-verified originals. Discard stale or truncated derived data."""
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("登録時の原本と一致しません。")
    identity = f"{CATALOG_VERSION}:{family}:{digest}"
    target = directory / (hashlib.sha256(identity.encode()).hexdigest() + ".json")
    try:
        cached = json.loads(target.read_text("utf-8"))
        records = cached["products"]
        if cached["source"] == identity and cached["checksum"] == hashlib.sha256(
            json.dumps(records, ensure_ascii=False, sort_keys=True).encode()).hexdigest():
            return tuple(_decode(records))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    products = read_catalog(path, digest, family)
    data = _encode(products)
    payload = {"source":identity, "checksum":hashlib.sha256(data.encode()).hexdigest(),
               "products":json.loads(data)}
    try:
        directory.mkdir(exist_ok=True, parents=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as fp:
            json.dump(payload, fp, ensure_ascii=False)
        Path(fp.name).replace(target)
    except OSError:
        # Read-only library: the freshly extracted results are still valid.
        pass
    return products


def select_equipment(service, documents, text: str | Request):
    request=text if isinstance(text, Request) else parse_request(text)
    results=[]
    unchecked=[]
    for doc in documents:
        if not request.family or doc.category not in (request.family,UNCATEGORIZED): continue
        path=service.document_path(doc.document_id)
        if path is None:
            unchecked.append(f"{doc.file_name}（原本なし）")
            continue
        try:
            cache_dir = getattr(service, "selection_dir", None)
            products = (registered_catalog(path, doc.sha256, request.family, cache_dir)
                        if isinstance(cache_dir, Path) else read_catalog(path,doc.sha256,request.family))
        except (ValueError, RuntimeError, OSError) as exc:
            unchecked.append(f"{doc.file_name}（読取エラー・{type(exc).__name__}）")
            continue
        if not products: unchecked.append(f"{doc.file_name}（型式・仕様の対応を確定できず）")
        results.extend((doc,compare(request,p)) for p in products)
    return request,results,unchecked
