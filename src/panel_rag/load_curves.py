"""Read *labelled* breakpoints, never interpolate a percentage from pixel distance.

Supported evidence: model-specific text factors, paired AC/DC voltage axes, and
a single AC series plot. A detected plot without a provable binding stays open.
"""
from __future__ import annotations

import re
from decimal import Decimal

from .selection import Fact, LoadRule, NUMBER


def _words(page):
    return [((a+c)/2,(b+d)/2,s) for a,b,c,d,s,*_ in page.get_text("words")]


def _segments(page):
    # Exclude dashed guides, thin grid lines, and non-stroked chart furniture.
    for path in page.get_drawings():
        if (path.get("width") or 0)<.45 or (path.get("dashes") or "").replace(" ","") not in ("","[]0"):
            continue
        for item in path["items"]:
            if item[0]=="l":
                a,b=sorted(item[1:3],key=lambda p:p.x)
                yield a.x,a.y,b.x,b.y
            elif item[0]=="re" and item[1].height<.5:
                r=item[1]
                yield r.x0,r.y0,r.x1,r.y0


def _axis(words,x,y,slack):
    # Use a unique printed y-axis label next to the actual line endpoint.
    ticks=[(a,b,v) for a,b,v in words if x-20<a<x-1.8 and abs(b-y)<=slack and v.isdigit()]
    if len(ticks)!=1 or not 0<int(ticks[0][2])<=100:
        return None
    return ticks[0][2]


def _breakpoints(words,segments,ticks,base,slack):
    """Prove a rising segment and a 100% plateau, or a labelled AC/DC step."""
    x0,low=ticks[0]
    x2,high=ticks[-1]
    plateaus=[(a,b) for a,b,c,d in segments if x0+slack<a<x2-slack and abs(c-x2)<slack
              and abs(b-d)<.55 and base-220<b<base-10 and _axis(words,x0,b,slack)=="100"]
    if len(plateaus)!=1:
        return None
    x1,top=plateaus[0]
    knee=[v for x,v in ticks[1:-1] if abs(x-x1)<slack]
    if len(knee)!=1:
        return None
    parts=[(b,d) for a,b,c,d in segments if abs(a-x0)<slack and abs(c-x1)<slack]
    rise=[b for b,d in parts if b>top+slack and abs(d-top)<.9]
    if len(rise)==1 and len(parts)==1:
        floor=_axis(words,x0,rise[0],slack)
        if floor and int(floor)<100:
            return "ramp",low,knee[0],high,floor
    # The two traces in a step plot must have their own AC and DC leaders.
    bottom=[b for b,d in parts if b>top+slack and abs(d-b)<.55]
    if len(bottom)!=1 or not any(abs(b-top)<.8 and abs(d-top)<.8 for b,d in parts):
        return None
    bottom=bottom[0]
    if not any(abs(a-x1)<1 and abs(c-x1)<1 and abs(min(b,d)-top)<1
               and abs(max(b,d)-bottom)<1 for a,b,c,d in segments):
        return None
    def leader(mode):
        return [(a,b) for a,b,c,d in segments for x,y,s in words
                if s.upper()==mode and x0<=a<=x1+1 and x1<c<x2 and 0<x-c<10 and abs(d-y)<2]
    ac,dc=leader("AC"),leader("DC")
    floor=_axis(words,x0,bottom,slack)
    if (len(ac)==len(dc)==1 and abs(ac[0][1]-top)<1 and abs(dc[0][0]-x1)<1
            and top+1<dc[0][1]<=bottom+1 and floor and int(floor)<100):
        return "step",low,knee[0],high,floor
    return None


def _headings(lines,top,bottom):
    """Expand shorthand only from the last full code in this heading column."""
    groups={}
    for box,text in sorted(lines,key=lambda p:p[0][1]):
        if not top<box[1]<bottom or not re.fullmatch(r"[A-Z0-9., /_-]+",text) or not re.search(r"[A-Z].*\d",text):
            continue
        key=next((k for k in groups if abs(box[0]-k)<2),box[0])
        groups[key]=(groups.get(key,"")+" "+text).strip()
    return groups


def _expand(text):
    prefix=""
    for name in re.split(r"[,、]\s*",text):
        name=name.strip()
        if name.startswith("-"):
            if prefix:
                yield prefix+name
        else:
            prefix=name.rpartition("-")[0]
            yield name


def _paired_axes(page,lines,products,heading,top):
    words=_words(page)
    segments=list(_segments(page))
    labels=sorted((x,y,s[1:3].lower()) for x,y,s in words if y>top and re.fullmatch(r"\((?:AC|DC)V\)",s,re.I))
    groups=_headings(lines,top,min((y for _,y,_ in labels),default=top+80))
    bound=set()
    for x,title in groups.items():
        targets=set(_expand(title)) & products.keys()
        if not targets:
            continue
        right=min((k for k in groups if k>x),default=page.rect.width)
        axes=[(a,b,m) for a,b,m in labels if x<=a<right]
        if sorted(m for _,_,m in axes)!=["ac","dc"]:
            continue
        for a,b,mode in axes:
            ticks=sorted((cx,t) for cx,cy,t in words if a+5<cx<right and abs(b-cy)<1.35 and t.isdigit())
            result=None
            if len(ticks)==3 and int(ticks[0][1])<int(ticks[1][1])<int(ticks[2][1]):
                result=_breakpoints(words,segments,ticks,b,2.5)
            if result is None:
                continue
            kind,lo,knee,hi,floor=result
            if kind=="step" and mode=="ac":
                kind="flat"
            for name in targets:
                rule=LoadRule(kind,mode,lo,knee,hi,floor)
                products[name].facts.append(Fact("load_rule",title+" ／ "+mode.upper()+" "+", ".join(v for _,v in ticks)+" V",
                                                heading,page.number+1,rule=rule))
                bound.add((name,mode))
    for name,product in products.items():
        for mode in ("ac","dc"):
            if (name,mode) not in bound:
                product.facts.append(Fact("load_rule","曲線と型式・軸の対応が未確認",heading,page.number+1,
                                          rule=LoadRule("unknown",mode)))


def _series_axes(page,products):
    words=_words(page)
    headers=[s for x,y,s in words if y<page.rect.height*.2 and
             any(0<a-x<100 and abs(b-y)<6 and t.lower()=="series" for a,b,t in words)]
    owners=[s for s in headers if all(name.startswith(s+"-") for name in products)]
    if len(owners)!=1:
        return False
    found=False
    segments=list(_segments(page))
    for x,y,s in words:
        if s.upper() not in ("(VAC)","(V)") or not any(t.upper()=="INPUT" and 0<x-a<85 and abs(b-y)<3 for a,b,t in words):
            continue
        freq=[t for a,b,t in words if re.fullmatch(r"\d+(?:\.\d+)?Hz",t,re.I) and 0<a-x<55 and abs(b-y)<3]
        if len(freq)!=1:
            continue
        if not any(t.upper()=="LOAD" and x-170<a<x and y-170<b<y for a,b,t in words):
            continue
        found=True
        ticks=sorted({(a,v) for a,b,v in words if x-125<a<x+125 and 7<y-b<30 and v.isdigit()})
        result=_breakpoints(words,segments,ticks,y,2.55) if len(ticks)>=3 else None
        rule=LoadRule("unknown","ac")
        if result and result[0]=="ramp":
            rule=LoadRule(result[0],"ac",*result[1:])
        for product in products.values():
            product.facts.append(Fact("load_rule",owners[0]+" ／ "+" ".join(t for a,b,t in words if abs(b-y)<3 and abs(a-x)<90),
                                     f"Input voltage / Load (%) · {s} {freq[0]}",page.number+1,rule=rule))
    return found


def _factor_notes(page,products):
    blocks=page.get_text("blocks")
    for x,y,_,_,text,*_ in blocks:
        if not re.search(r"DC power input.*?reduce the load.*?coefficients",text,re.I|re.S):
            continue
        low=[s for a,b,_,_,s,*_ in blocks if 0<y-b<28 and 0<=x-a<60 and "derating" in s.lower()]
        for template,factor in re.findall(rf"(?m)^([A-Z0-9._@□-]+):\s*({NUMBER})\s*$",text):
            pattern=re.sub("[@□]","[A-Z0-9]",re.escape(template))
            for model,product in products.items():
                if not re.fullmatch(pattern,model):
                    continue
                rule=LoadRule("factor","dc",percent=str(Decimal(factor)*100))
                product.facts.append(Fact("load_rule",f"{template}: {factor}","DC power input / load coefficient",
                                          page.number+1,rule=rule))
                if len(low)==1 and (m:=re.search(rf"less than ({NUMBER}) VAC.*?({NUMBER})%/V",low[0],re.I)):
                    rule=LoadRule("slope","ac",full=m[1],percent=m[2])
                    product.facts.append(Fact("load_rule",low[0].strip(),"AC input / derating",page.number+1,rule=rule))


def attach_load_rules(pdf,products,text_lines):
    for page in pdf:
        raw=page.get_text()
        if re.search(r"input voltage\s+vs\.?\s+output current",raw,re.I):
            lines=text_lines(page)
            found=False
            for box,title in lines:
                if re.search(r"input voltage\s+vs\.?\s+output current",title,re.I):
                    _paired_axes(page,lines,products,title,box[1]+1)
                    found=True
            if not found:
                _unresolved(page,products)
        if re.search(r"output derating\s+vs\.?\s+input voltage|static characteristics",raw,re.I):
            if not _series_axes(page,products) and re.search(r"input voltage",raw,re.I) and re.search("load",raw,re.I):
                _unresolved(page,products)
        if re.search(r"DC power input",raw,re.I):
            _factor_notes(page,products)


def _unresolved(page,products):
    for product in products.values():
        for mode in ("ac","dc"):
            product.facts.append(Fact("load_rule","入力別の負荷制限あり。型式・軸が未確定",
                                      "負荷曲線",page.number+1,rule=LoadRule("unknown",mode)))
