"""Selection-only readers. Bind literal cells to a model before interpreting quantities."""
from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal

from .selection import (Fact, NUMBER, Product, normalized, voltage_intervals,
                        STEADY_ROLE, PEAK_ROLE, mixed_output_roles)
from .equipment_names import equipment_words

POWER = "電源"


def _paired_limit(text, label, value, page):
    """Bind two explicit roles to two values in the same order, never by magnitude."""
    unknown = Fact("limit_unknown", value, label, page)
    # Accept a role pair before or after the quantity. Unparsed qualifiers
    # could restrict a channel, duty cycle or temperature.
    role = rf"({STEADY_ROLE}|{PEAK_ROLE})"
    pair = re.search(rf"{role}\s*[/,・]\s*{role}", text)
    if not pair:
        return unknown
    steady = [i for i, token in enumerate(pair.groups()) if re.fullmatch(STEADY_ROLE,token)]
    if len(steady)!=1:
        return unknown
    quantity = re.sub(r"[\s():.-]+"," ",text[:pair.start()]+" "+text[pair.end():]).strip()
    if re.fullmatch(r"(?:dc )?(?:output )?(?:power|wattage)|(?:直流)?(?:出力)?電力",quantity):
        key, unit = "power", "k?w"
    elif re.fullmatch(r"(?:dc )?(?:output )?current|(?:直流)?(?:出力)?電流",quantity):
        key, unit = "output_current", "m?a"
    else:
        return unknown
    cells = re.fullmatch(rf"({NUMBER})\s*({unit})?\s*[/,・]\s*({NUMBER})\s*({unit})",
                         equipment_words(value).strip(),re.I)
    if not cells:
        return unknown
    values = [cells[1]+" "+(cells[2] or cells[4]),cells[3]+" "+cells[4]]
    numbers = [normalized(Fact(key,v,"",page)) for v in values]
    index = steady[0]
    if None in numbers or not 0 < numbers[index] <= numbers[1-index]:
        return unknown
    return Fact("limit_w" if key=="power" else "limit_a",values[index],label,page,(value,))


def output_constraint(label, value, page):
    """Interpret a model-bound label and its own cell, retaining ambiguous limits.

    Token roles allow word order, punctuation and abbreviations to vary. Extra
    qualifications (temperature, channel, mounting, etc.) preclude a flat limit.
    """
    text = equipment_words(label).casefold()
    text=re.sub(r"\b([pi])[_ ]?out\b",lambda m:"output "+("power" if m[1]=="p" else "current"),text)
    original=value
    # A qualifier may live in the value cell rather than the heading.
    if re.search(r"output|power|出力|電力",text):
        suffix=re.fullmatch(rf"({NUMBER}\s*(?:kw|w|ma|a))\s*[(\[]?\s*"
                            r"(max(?:imum)?\.?|continuous|cont\.?|permanent|最大|連続)\s*[)\]]?",value,re.I)
        if suffix:
            text+=" "+suffix[2].casefold()
            value=suffix[1]
    if re.search(r"\binput\b|入力",text):
        # Input power is unrelated. An *output* ceiling conditional on
        # the input, by contrast, cannot be silently dropped.
        if re.search(r"\boutput\b|出力",text) and re.search(
                r"\b(?:power|load|current|derating|limited)\b|電力|負荷|電流|低減",text):
            return Fact("limit_unknown",original,label,page)
        return None
    if (mixed_output_roles(text)
            and re.search(r"\b(?:output|power|current|wattage)\b|出力|電流|電力",text)
            and not re.search(r"\b(?:loss|consumption|dissipation|ripple|efficiency)\b|損失|消費",text)):
        return _paired_limit(text,label,original,page)
    if re.search(r"\b(?:inrush|peak|surge|loss(?:es)?|dissipation|consumption|efficiency|"
                 r"indicator|led|standby|pulse|boost|intermittent|short.circuit|ripple|protection)\b"
                 r"|損失|消費|ピーク|突入|瞬時|ブースト|保護", text):
        return None
    def unresolved():
        return Fact("limit_unknown",original,label,page)
    if re.search(r"\bderat(?:e|ing|ed)\b|負荷低減|ディレーティング",text):
        return unresolved()
    if not re.search(r"\b(?:output|continuous|steady.state|power|wattage|load)\b|出力|連続|負荷",text):
        return None
    if not re.search(r"\b(?:continuous|cont|permanent|sustained|steady.state|max(?:imum)?|limit(?:ed|ation)?|cap|"
                     r"ceiling|exceed|restricted|available|allowable|up to|reduce[ds]?)\b|[≤<]|連続|最大|以下|制限|上限",text):
        if re.search(r"output\s+(?:power|current|wattage)|出力(?:電力|電流)",text) and not re.search(
                r"peak|boost|surge|突入|ピーク|ブースト",value,re.I):
            return unresolved()
        return None
    if re.search(r"voltage|周波数|電圧|frequency|temperature rise",text) and not re.search(
            r"power|wattage|current|電流|電力",text):
        return None
    if not value:
        # A self-contained sentence can establish a value, never borrow the next row.
        match = re.search(rf"({NUMBER}\s*(?:kw|w|ma|a))\s*[.。]?$",text)
        if not match:
            return unresolved()
        value=match[1]
        text=text[:match.start(1)]
    unit = re.search(r"[\[(]\s*(kw|w|ma|a)\s*[\])]",text)
    if unit and re.fullmatch(NUMBER, value.strip()):
        value=value.strip()+" "+unit[1].upper()
    text = re.sub(r"[\[(]\s*(?:kw|w|ma|a)\s*[\])]"," ",text)
    tokens=re.sub(r"[\s.,:;_()\[\]–—\-／/]+"," ",text).strip()
    rest=re.sub(r"\b(?:must not exceed|shall not exceed|up to|limited to|output|dc|cont|continuous|"
                r"steady state|permanent|sustained|max(?:imum)?|power|current|wattage|load|limit|ceiling|allowable|is|total|the)\b"
                r"|最大|連続|出力|電流|電力|上限|以下|直流|制限|≤|<=","",tokens).strip()
    match=re.fullmatch(rf"({NUMBER})\s*(kw|w|ma|a)",equipment_words(value).strip(),re.I)
    if rest or not match or Decimal(match[1])<=0:
        return unresolved()
    amp=match[2].lower().endswith("a")
    if (amp and re.search("power|wattage|電力",tokens)) or (not amp and re.search("current|電流",tokens)):
        return unresolved()
    return Fact("limit_a" if amp else "limit_w",value,label,page,
                (original,) if original and original!=value else ())


def matrix_evidence(raw, facts):
    """A cover can be undecodable. Require a regulated supply and a complete model column."""
    labels = ("input", "output", "dc voltage", "rated current", "rated power",
              "line regulation", "load regulation")
    if not all(re.search(r"\b"+label+r"\b",raw,re.I) for label in labels):
        return []
    fields = defaultdict(set)
    for f in facts:
        fields[f["model"]].add(f["property"])
    required = {"input_voltage","output_voltage","output_current","power"}
    return [f for f in facts if required <= fields[f["model"]]]


def summary_outputs(table, page, products):
    """A second MODEL row starts a new section. Do not infer DC from the document title."""
    rows = table.extract()
    for r, header in enumerate(rows):
        if not any((v or "").strip().casefold() in ("model","型式") for v in header):
            continue
        for i in range(r+1,len(rows)):
            row = rows[i]
            if any((v or "").strip().casefold() in ("model","型式","specifications") for v in row):
                break
            labels = [j for j,v in enumerate(row) if re.fullmatch(r"DC\s+OUTPUT|直流出力",(v or "").strip(),re.I)]
            if len(labels)!=1:
                continue
            for col,model in enumerate(header):
                if col<=labels[0] or not model or model.strip() not in products or header.count(model)!=1:
                    continue
                a,b = table.rows[r].cells[col],table.rows[i].cells[col]
                if not a or not b or abs(a[0]-b[0])>1 or abs(a[2]-b[2])>1:
                    continue
                # Parenthesized peak currents must never become steady-state ratings.
                cell = (row[col] or "").strip()
                m = re.fullmatch(rf"({NUMBER})\s*V\s*{NUMBER}(?:\({NUMBER}\))?\s*A",cell,re.I)
                if not m:
                    continue
                product = products[model.strip()]
                volts = {Decimal(v[1]) for f in product.facts if f.page==page and f.key=="output_voltage"
                         and (v:=re.fullmatch(rf"({NUMBER})\s*V",f.value.strip(),re.I))}
                if volts!={Decimal(m[1])}:
                    continue
                restrictions = tuple(v for v in row[labels[0]+1:col] if v and re.match(r"^(?:ACIN|DCIN|入力)",v,re.I))
                # The summary confirms polarity of this exact specification. Keep the
                # summary cell and any input qualifiers as separate evidence.
                product.facts.append(Fact("output_voltage",cell,row[labels[0]],page,restrictions,page))
                # A separate maximum is not the series' nominal capacity.
                # Keep only a literal W cell under the very same model span.
                for j in range(r+1,len(rows)):
                    limit=rows[j]
                    if any((v or "").strip().casefold() in ("model","型式","specifications") for v in limit):
                        break
                    name=limit[labels[0]] or ""
                    if not re.search(r"\b(?:max(?:imum)?|cont(?:inuous)?|limit|derating)\b|最大|連続|制限",name,re.I):
                        continue
                    box=table.rows[j].cells[col]
                    value=(limit[col] or "").strip()
                    bound=output_constraint(name,value,page)
                    if not bound:
                        continue
                    if not box or abs(a[0]-box[0])>1 or abs(a[2]-box[2])>1 or restrictions:
                        product.facts.append(Fact("limit_unknown",value,name,page,restrictions,page))
                    elif bound.key=="limit_w" and re.fullmatch(r"MAX(?:IMUM)?\s+OUTPUT\s+(?:WATTAGE|POWER)\s*\[W\]",name.strip(),re.I):
                        product.facts.append(Fact("power",bound.value,name,page,restrictions,page))
                    else:
                        product.facts.append(bound)


def _covering(table, rows, start, end, col, row_box):
    """Accept one physical cell spanning the entire row, never fill down an empty cell."""
    candidates = [rows[i][col] for i in range(start,end+1)
                  if (b:=table.rows[i].cells[col]) and b[1]<=row_box[1]+.5 and b[3]>=row_box[3]-.5]
    return candidates[0] if len(candidates)==1 else None


def order_rows(table, page):
    """Order-number tables with a literal product description, output V and A."""
    rows = table.extract()
    cols = {}
    for i,row in enumerate(rows):
        labels = {" ".join(v.casefold().split()):j for j,v in enumerate(row) if v}
        if "description" in labels or "order #" in labels:
            cols = labels if {"description","order #","output voltage","output current"} <= labels.keys() else {}
            start = i+1
            continue
        if not cols:
            continue
        desc, order = cols["description"],cols["order #"]
        model, code = (row[desc] or "").strip(),(row[order] or "").strip()
        box, num = table.rows[i].cells[desc],table.rows[i].cells[order]
        if not (box and num and abs(box[1]-num[1])<.6 and abs(box[3]-num[3])<.6
                and re.fullmatch(r"[0-9]{5,12}",code)
                and re.fullmatch(r"[A-Z0-9][A-Z0-9 ./_-]*",model) and re.search(r"\d",model)
                and re.search(r"[A-Z]",model) and not re.search(r"\bNEW\b",model)):
            continue
        def value(name):
            return _covering(table,rows,start,i,cols[name],box) if name in cols else None
        volts, amps = value("output voltage"),value("output current")
        if not volts or not amps:
            continue
        voltage = Fact("output_voltage",volts,"Output Voltage",page)
        current = Fact("output_current",amps,"Output Current",page)
        if not list(voltage_intervals(voltage,"dc")) or normalized(current) is None:
            continue
        facts = [voltage,current,Fact("order_code",code,"Order #",page)]
        if incoming:=value("input voltage"):
            facts.append(Fact("rated_input_voltage",incoming,"Input Voltage",page))
        if phase:=value("phase"):
            facts.append(Fact("input_phase",phase,"Phase",page))
        yield Product(model,POWER,facts,order_page=page)


def manual_outputs(lines, page, code):
    """One clearly named manual and one aligned technical-data column on the same page."""
    header = [m[1] for _,s in lines if (m:=re.fullmatch(
        rf"({code}(?:,\s*{code})*)\s+(?i:(?:installation|instruction|user) manual|operating instructions)",s))]
    anchors = [b for b,s in lines if s.casefold()=="technical data"]
    if len(header)!=1 or len(anchors)!=1:
        return
    models = [s.strip() for s in header[0].split(",")]
    body = " ".join(v for _,v in lines)
    if not re.search(r"\bpower supply\b",body,re.I) or len(set(models))!=len(models):
        return
    if len(models)>1:
        # A title alone cannot establish that another variant shares the same data.
        if len(models)!=2 or not re.search(re.escape(models[1])+r" (?:device )?is the same as (?:the )?"+
                re.escape(models[0])+r"(?: but with (?:conformal |protective )?(?:coated (?:pc-)?boards|coating))?\.",body,re.I):
            return
    x,y = anchors[0][:2]
    labels = [(b,s) for b,s in lines if abs(b[0]-x)<1.5 and b[1]>y]
    owners = [(b,s) for b,s in labels if s.casefold()=="output voltage"]
    if len(owners)!=1:
        return
    def right(box):
        return sorted((b[0],v) for b,v in lines if b[0]>box[2] and abs(b[1]-box[1])<1.2)
    box,label = owners[0]
    row = right(box)
    if len(row)!=2 or row[1][1].lower()!="nominal" or not re.fullmatch(rf"DC\s*{NUMBER}\s*V",row[0][1],re.I):
        return
    facts = [Fact("output_voltage",row[0][1],label,page,("Nominal",),page)]
    for b,name in labels:
        if not box[1]<b[1]<box[1]+130:
            continue
        cells = right(b)
        if len(cells)!=2 or abs(cells[0][0]-row[0][0])>1.5:
            continue
        if re.fullmatch(r"Input voltage (?:AC|DC)",name,re.I):
            facts.append(Fact("rated_input_voltage",cells[0][1],name,page,(cells[1][1],),page))
        if name.casefold()=="output current":
            stop = min((z[1] for z,_ in labels if z[1]>b[1]+1),default=b[1]+1)
            for z,v in lines:
                if abs(z[0]-row[0][0])<1.5 and b[1]-1<=z[1]<stop-1 and re.search(r"\d\s*A$",v,re.I):
                    notes = tuple(n for _,n in right(z))
                    if notes:
                        facts.append(Fact("output_current",v,name,page,notes,page))
    if not any(f.key=="output_current" for f in facts):
        return
    for model in models:
        yield Product(model,POWER,list(facts))
