"""Conservative condition matching over model-bound evidence, independent of RAG ranking."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from decimal import Decimal, localcontext

from .equipment_names import equipment_words


LABELS = {
    "input_voltage": "入力電圧", "output_voltage": "出力電圧", "output_current": "定格出力電流",
    "diameter": "取付径", "color": "操作部の色", "operation": "動作", "contacts": "接点構成",
    "illumination": "照光", "lamp_voltage": "照光電圧",
    "power": "定格出力容量", "shape": "操作部形状", "contact_rating": "接点定格",
    "required_current": "必要な出力電流", "required_power": "必要な出力電力",
    "rated_input_voltage": "定格入力電圧", "operating_input_voltage": "動作入力範囲",
    "light_source": "光源", "profile": "操作面", "lamp_frequency": "照光電源周波数",
}
INPUT_KEYS = ("input_voltage", "rated_input_voltage", "operating_input_voltage")
NUMBER = r"\d+(?:\.\d+)?"
SPAN = rf"({NUMBER})(?:\s*(?:~|〜|～|–|—|-|to|\.{{2,3}})\s*({NUMBER}))?"
STEADY_ROLE = r"\b(?:continuous|cont|permanent|sustained|steady[ -]state)\b\.?|連続"
PEAK_ROLE = r"\b(?:peak|boost|surge|pulse|intermittent)\b|ピーク|瞬時|ブースト|短時間"


def mixed_output_roles(label):
    text=equipment_words(label).casefold()
    return bool(re.search(STEADY_ROLE,text) and re.search(PEAK_ROLE,text))


@dataclass(frozen=True)
class Requirement:
    key: str
    original: str
    value: str
    mode: str = ""
    high: str = ""
    relation: str = ""
    alternatives: tuple[str, ...] = ()
    load: bool = False

    @property
    def label(self):
        if self.load:
            return LABELS["required_current" if self.key=="output_current" else "required_power"]
        return LABELS[criterion(self.key)]


@dataclass
class Request:
    family: str
    conditions: list[Requirement]
    unresolved: list[str]
    browse: bool = False

    def __post_init__(self):
        # Validate the entire list, including structured form input, before
        # selecting any alternative. The empty DC polarity filter is valid.
        for r in self.conditions:
            if r.key not in ("power","output_current","diameter",*INPUT_KEYS,"output_voltage","lamp_voltage"):
                continue
            values = (r.value, *r.alternatives, *((r.high,) if r.high else ()))
            if not r.value and r.mode and len(values)==1:
                continue
            if any(not Decimal(v).is_finite() or Decimal(v)<=0 for v in values):
                self.unresolved.append("すべての条件に正の数値を指定してください")
                break


def scale(n, exponent):
    """A metric prefix shifts the decimal point without rounding."""
    t=Decimal(n).as_tuple()
    return Decimal((t.sign,t.digits,t.exponent+exponent))


def product_watts(volts, amps):
    with localcontext() as ctx:
        ctx.prec = len(volts.as_tuple().digits)+len(amps.as_tuple().digits)
        return volts*amps


def contact_spec(text):
    """An operational contact point is atomic. Never split its voltage into a lamp rating."""
    m = re.fullmatch(rf"((?:AC|DC)-\d+)[\s·,/、・]+({NUMBER})\s*V[\s·,/、・]+({NUMBER})\s*(m?A)",
                     equipment_words(text).strip(), re.I)
    if m:
        amps = Decimal(m[3]) / (1000 if m[4].lower()=="ma" else 1)
        return f"{m[1].upper()} · {Decimal(m[2]).normalize():f} V · {amps.normalize():f} A"


def _bind_load_bounds(conditions, demand_words):
    """An explicit demand can lend its role to the other end of a range.

    Only written bounds participate. A default '以上' on a single load is
    not a lower endpoint, and a nameplate filter is never a load endpoint.
    """
    errors=[]
    for key in ("power","output_current"):
        bounds=[r for r in conditions if r.key==key and not r.alternatives
                and r.original.endswith(("以上","以下")) and r.relation in ("以上","以下")
                and not r.original.startswith(("定格","容量","出力容量"))]
        if not any(re.match(demand_words,r.original) for r in bounds):
            continue
        lower=[r for r in bounds if r.relation=="以上"]
        upper=[r for r in bounds if r.relation=="以下"]
        if not lower or not upper:
            continue
        if len(lower)!=1 or len(upper)!=1:
            errors.append("必要負荷の上下限を一組で指定してください")
            continue
        lo,hi=lower[0],upper[0]
        merged=Requirement(key," ".join(r.original for r in bounds),lo.value,
                           high=hi.value,relation="範囲",load=True)
        conditions[conditions.index(bounds[0])]=merged
        conditions.remove(bounds[1])
    return errors


def parse_request(text: str) -> Request:
    text = equipment_words(text).lower().replace("直流", "dc").replace("交流", "ac")
    power = bool(re.search("電源|power suppl|入力|出力|動作範囲|許容電圧", text))
    button = bool(re.search("押しボタン|push[ -]?button|照光", text))
    family = "押しボタン・表示灯" if button and not power else "電源" if power and not button else ""
    dc_supply=bool(re.search(r"dc\s*電源",text))
    conditions = []
    def consume(pattern, build):
        nonlocal text
        def replace(m):
            conditions.append(build(m))
            return " "
        text = re.sub(pattern, replace, text)

    if button:
        consume(rf"(?:接点定格\s*[:=]?\s*)?((?:ac|dc)-\d+[\s·,/、・]+{NUMBER}\s*v[\s·,/、・]+{NUMBER}\s*m?a)(?![a-z0-9])",
                lambda m: Requirement("contact_rating",m[0],contact_spec(m[1])))
        text=re.sub(r"接点構成(?=\s*\d)|操作部形状(?=\s*(?:丸|角|円|正方|長方))|操作部の色(?=\s*[緑赤黄青白])"
                    r"|動作(?:方式)?(?=\s*(?:モーメンタリ|維持形|保持形|自動復帰))"," ",text)
    magnitude = rf"(?P<lo>{NUMBER})(?:\s*[~〜～-]\s*(?P<hi>{NUMBER}))?"
    voltage_forms = [rf"(?P<mode>dc|ac)\s*{magnitude}\s*v?",rf"{magnitude}\s*v\s*(?P<mode>dc|ac)"]
    role = (r"(?P<role>(?:動作可能|動作|許容)(?:入力)?(?:電圧)?(?:範囲)?|"
            r"入力(?:電圧)?(?:の)?(?:動作可能|動作|許容)範囲|(?:定格)?(?:入力|出力)|照光|ランプ|led)(?:電圧)?")
    def voltage(m):
        key = {"入力":"input_voltage","定格入力":"rated_input_voltage","出力":"output_voltage",
               "定格出力":"output_voltage"}.get(m["role"],"lamp_voltage")
        if re.search("動作|許容", m["role"]):
            key = "operating_input_voltage"
        return Requirement(key,m[0],m["lo"],m["mode"],m["hi"] or "")
    # Start at the first role *or* quantity; successive postfix clauses like
    # "AC100入力 DC24出力" must not bind the first role to the second voltage.
    voltage_patterns=[re.compile(pattern) for volts in voltage_forms for pattern in
                      (role+r"\s*(?:は|が|[:=])?\s*"+volts,volts+r"\s*(?:の)?\s*"+role+r"(?!電流|電力|容量)")]
    while True:
        found=[m for pattern in voltage_patterns if (m:=pattern.search(text))]
        if not found: break
        m=min(found,key=lambda m:m.start())
        conditions.append(voltage(m))
        text=text[:m.start()]+" "+text[m.end():]
    # A single unqualified voltage following the explicit DC supply noun is
    # an output. Never guess a role for multiple voltages or a named input.
    if dc_supply and not any(c.key=="output_voltage" for c in conditions) and not re.search("入力|照光|接点|交流|ac",text):
        bare = rf"(?<![a-z0-9.])(?:(?:定格)?出力(?:電圧)?\s*)?(?:dc\s*)?({NUMBER})\s*v(?![a-z])"
        if len(re.findall(bare, text)) == 1:
            consume(bare, lambda m: Requirement("output_voltage", m[0], m[1], "dc"))
    consume(r"(\d+)\s*(?:no|a)\s*[+/・-]?\s*(\d+)\s*(?:nc|b)",lambda m: Requirement("contacts",m[0],f"{m[1]}NO+{m[2]}NC"))
    if family=="押しボタン・表示灯":
        consume(r"(\d+)\s*(?:no|a)(?![a-z0-9])",lambda m: Requirement("contacts",m[0],f"{m[1]}NO+0NC"))
        consume(r"(\d+)\s*(?:nc|b)(?![a-z0-9])",lambda m: Requirement("contacts",m[0],f"0NO+{m[1]}NC"))
    # A plain lower bound is the legacy required-load shorthand. A paired
    # lower + upper constraint describes a nameplate interval in either order.
    sep = r"\s*(?:もしくは|または|又は|or|／|/)\s*"
    # A bare '必要' can be typed before a quantity or range with an explicit unit.
    text=re.sub(rf"必要\s*(?={NUMBER}\s*(?:(?:[~〜～–—-]|から)\s*{NUMBER}\s*)?(k?w|m?a)(?![a-z0-9]))",
                lambda m:"必要電力" if m[1].endswith("w") else "必要電流",text)
    # Bind a suffix to the entire list, never only to its last alternative.
    text=re.sub(rf"(?:連続(?:で)?)?((?:{NUMBER}\s*(?:k?w|m?a)?{sep})*{NUMBER}\s*(?:k?w|m?a))\s*(?:が)?必要(?!電|な|出力|負荷)",
                lambda m: ("必要電力" if m[1].endswith("w") else "必要電流")+m[1],text)
    for noun,unit in (("電力","w"),("電流","a")):
        repeated=rf"必要(?:な)?(?:出力)?{noun}"
        text=re.sub(rf"({repeated}\s*{NUMBER}\s*[km]?{unit})({sep}){repeated}",r"\1\2",text)
    text=re.sub(rf"必要(?:な)?負荷\s*(?={NUMBER}\s*k?w)","必要電力",text)
    demand_words=r"必要(?:な)?|要求|実負荷|負荷|連続(?:で)?(?:必要(?:な)?)?"
    amp_role=rf"(?P<role>(?:定格|{demand_words})?(?:出力)?電流)?"
    def amps(n,unit):
        return format(scale(n,-3 if unit=="ma" else 0),"f")
    def demand(m):
        return bool(re.match(demand_words,m["role"] or ""))
    def current_range(m):
        return Requirement("output_current",m[0].strip(),amps(m[2],m[3] or m[5]),high=amps(m[4],m[5]),
                           relation="範囲",load=demand(m))
    consume(rf"(?<![a-z0-9.]){amp_role}\s*(?:は|が|[:=])?\s*({NUMBER})\s*(ma|a)?"
            rf"\s*(?:~|〜|～|–|—|-|から)\s*({NUMBER})\s*(ma|a)(?![0-9a-z])",current_range)
    def amp_options(m):
        values=[]
        unit=""
        for n,suffix in reversed(re.findall(rf"({NUMBER})\s*(ma|a)?",m["values"])):
            unit=suffix or unit
            values.insert(0,amps(n,unit))
        return Requirement("output_current",m[0].strip(),values[0],alternatives=tuple(values[1:]),
                           load=not (m["role"] or "").startswith("定格"))
    consume(rf"(?<![a-z0-9.]){amp_role}\s*(?P<values>(?:{NUMBER}\s*(?:ma|a)?{sep})+{NUMBER}\s*m?a)(?![a-z])",
            amp_options)
    amp_pattern=rf"(?<![a-z0-9.]){amp_role}\s*(?:は|が|[:=])?\s*({NUMBER})\s*(ma|a)(?![0-9a-z])\s*(以上|以下)?"
    paired=any(m[4]=="以下" and not demand(m) for m in re.finditer(amp_pattern,text))
    def amperage(m):
        role,number,unit,op=m.groups()
        rated=(role or "").startswith("定格") or (not demand(m) and (op=="以下" or (paired and op=="以上")))
        return Requirement("output_current",m[0].strip(),amps(number,unit),
                           relation=op or ("=" if rated else "以上"),load=not rated)
    consume(amp_pattern,amperage)
    text=re.sub(r"(?<=w)\s*(?:の)?(?:容量)?区分(?:の機種)?"," ",text)
    text=re.sub(r"容量区分|定格容量区分","容量",text)
    power_role = rf"(?P<role>(?:(?:{demand_words}|定格)?(?:出力)?(?:容量|電力)|実負荷|負荷))?"
    def power_range(m):
        lo = watts_value(m[2]+(m[3] or m[5]))
        hi = watts_value(m[4]+m[5])
        return Requirement("power",m[0].strip(),format(lo,"f"),high=format(hi,"f"),relation="範囲",load=demand(m))
    consume(rf"(?<![a-z0-9.]){power_role}\s*(?:は|が|[:=])?\s*({NUMBER})\s*(k?w)?"
            rf"\s*(?:~|〜|～|–|—|-|から)\s*({NUMBER})\s*(k?w)(?![a-z])",power_range)
    watts = rf"(?P<values>(?:{NUMBER}\s*(?:k?w)?{sep})*{NUMBER}\s*k?w)(?![a-z])"
    def capacity(m):
        pairs = re.findall(rf"({NUMBER})\s*(k?w)?", m["values"])
        unit = ""
        values = []
        for n, suffix in reversed(pairs):
            unit = suffix or unit
            values.insert(0, format(watts_value(n + unit),"f"))
        return Requirement("power", m[0].strip(), values[0], relation=m["op"] or ("以上" if demand(m) and len(values)==1 else "="),
                           alternatives=tuple(values[1:]),load=demand(m))
    consume(rf"(?<![a-z0-9.]){power_role}\s*(?:は|が|[:=])?\s*{watts}\s*(?P<op>以上|以下)?", capacity)
    consume(rf"(?:[φø]|取付け?(?:穴|孔)?径\s*[φø]?)\s*({NUMBER})\s*(?:mm)?",lambda m: Requirement("diameter",m[0],m[1]))
    for pattern,key,value in [
        ("丸形|丸型|円形","shape","round"), ("角形|角型","shape","angular"),
        ("正方形","shape","square"), ("長方形","shape","rectangular"),
        ("非照光|無照光","illumination","off"),("照光","illumination","on"),
        ("モーメンタリ[ー]?|自動復帰|momentary","operation","momentary"),
        ("オルタネイト|オルタネート|維持形|保持形|maintained","operation","maintained"),
        ("緑色?|green","color","green"),("赤色?|red","color","red"),
        ("黄色?|yellow","color","yellow"),("青色?|blue","color","blue"),
        ("白色?|white","color","white"),
    ]:
        consume(pattern,lambda m,k=key,v=value: Requirement(k,m[0],v))
    rest = re.sub(r"(?:dc\s*)?電源|スイッチング|押しボタン(?:スイッチ)?|選定して(?:ください)?|を探(?:す|して(?:ください)?)|候補|比較して(?:ください)?|を選定|かつ|の|で|を|[。、，,？?\s・]+"," ",text)
    unresolved = list(dict.fromkeys(rest.split()))
    unresolved.extend(_bind_load_bounds(conditions,demand_words))
    if re.search(r"[-−–—]",rest) and any(c.key in ("power","output_current") for c in conditions):
        unresolved.append("負の値や符号を確認し、正の数値を指定してください")
    invalid = [c for c in conditions if c.high and Decimal(c.high)<Decimal(c.value)]
    if invalid:
        if any(Decimal(c.high)<=0 for c in invalid):
            unresolved.append("正の数値を指定してください")
        unresolved.extend("範囲の上下限を確認　"+c.original for c in invalid)
        conditions = [c for c in conditions if c not in invalid]
    if any(c.relation in ("以上", "以下") and c.alternatives for c in conditions):
        unresolved.append("複数容量のうち、範囲指定を適用する値")
        conditions = [c for c in conditions if not (c.alternatives and c.relation in ("以上","以下"))]
    if dc_supply and not any(c.key=="output_voltage" and c.mode=="dc" for c in conditions):
        conditions.append(Requirement("output_voltage", "直流出力", "", mode="dc"))
    if not family: unresolved.append("機器カテゴリ")
    browse=bool(not conditions and not unresolved and family)
    if not conditions and not browse: unresolved.append("選定条件")
    return Request(family,conditions,unresolved,browse)


def is_selection_query(text: str) -> bool:
    """Preserve named-model lookups. An unhandled condition stays visible in selection."""
    from .lexical import subjects
    request=parse_request(text)
    has_noun=re.search(r"電源|押しボタン|push[ -]?button",equipment_words(text),re.I)
    # Numeric validation messages repeat the original units and are not model names.
    residue=" ".join(s for s in request.unresolved if not s.startswith("範囲の上下限を確認"))
    if request.family=="押しボタン・表示灯":
        residue=re.sub(r"\b(?:ac|dc)-\d+\b"," ",residue)
    residual_ids=subjects(residue)
    named=any(not re.fullmatch(r"ip\d{2}[a-z]?|ik\d+|\d+(?:v|w|kw|hz|mm|a)",s,re.I) for s in residual_ids)
    return bool(request.family and not named and (has_noun or (request.conditions and not request.unresolved)))


@dataclass(frozen=True)
class LoadRule:
    """Literal ticks or text from one model's input/load specification."""
    kind: str
    mode: str
    low: str = ""
    full: str = ""
    high: str = ""
    percent: str = ""


@dataclass(frozen=True)
class Fact:
    key: str
    value: str
    label: str
    page: int
    scope: tuple[str,...] = ()
    binding_page: int = 0
    rule: LoadRule | None = None


@dataclass(frozen=True)
class Part:
    code: str
    quantity: int
    page: int
    role: str = ""


@dataclass
class Product:
    model: str
    family: str
    facts: list[Fact] = field(default_factory=list)
    order_page: int = 0
    parts: tuple[Part,...] = ()
    # A series heading alone never establishes an orderable SKU.
    series_only: bool = False
    separate_order: bool = False


def criterion(key: str) -> str:
    """Bare input requests have the same nominal basis as the default form."""
    return "rated_input_voltage" if key=="input_voltage" else key


_RANGE = re.compile(r"\(\s*(?:voltage range|入力電圧範囲|電圧範囲)\s*[:：]\s*([^)]+)\)", re.I)


def input_facts(fact: Fact):
    """Expose two views of a compound cell without losing its original wording."""
    if fact.key not in INPUT_KEYS:
        yield fact
        return
    if fact.key == "input_voltage":
        if re.fullmatch(r"input\s*/\s*voltage\s*\[v\]",fact.label,re.I):
            # The matrix gives units but does not distinguish nominal, operating
            # and specially derated input ranges. Retain the complete footnote.
            fact = replace(fact,key="input_reference")
        elif re.match(r"^(?:(?:input\s+)?voltage range|operating|allowable|動作|許容|入力電圧範囲)", fact.label, re.I):
            fact = replace(fact, key="operating_input_voltage")
        elif re.match(r"^(?:(?:rated )?input(?: voltage)?(?:\s*$|\s*[\n(*])|(?:定格)?入力電圧)", fact.label, re.I):
            fact = replace(fact, key="rated_input_voltage")
        else:
            return
    yield fact
    if fact.key == "rated_input_voltage" and _RANGE.search(equipment_words(fact.value)):
        yield replace(fact, key="operating_input_voltage")


def voltage_intervals(fact: Fact, mode: str):
    """Read modality from a quantity or its column, never from an unrelated note."""
    raw = equipment_words(fact.value).lower()
    if fact.key == "operating_input_voltage" and (nested := _RANGE.search(raw)):
        raw = nested[1]
    raw = raw.replace("vac/vdc","v ac/dc").replace("vdc/vac","v dc/ac")
    raw = re.sub(r"\([^()]*\)|\[[^\[\]]*\]", " ", raw)
    modes = r"(?:ac/dc|dc/ac|ac|dc)"
    pattern = rf"(?<![a-z\d.])(?:({modes})\s*)?{SPAN}\s*v\s*({modes})?(?![a-z\d])"
    for m in re.finditer(pattern,raw):
        qualifier = m[1] or m[4]
        if not qualifier:
            explicit = re.findall(r"(?:\b(ac|dc)\s+(?:voltage|output)\b|\bv(ac|dc)\b)",fact.label.lower())
            qualifier = "/".join(a or b for a,b in explicit)
            if fact.label.strip()=="直流出力":
                qualifier = "dc"
        if mode in qualifier.split("/"):
            yield Decimal(m[2]), Decimal(m[3] or m[2])


def watts_value(text: str) -> Decimal | None:
    m = re.fullmatch(rf"({NUMBER})\s*(kw|w)", equipment_words(text).strip(), re.I)
    return scale(m[1], 3 if m[2].lower()=="kw" else 0) if m else None


ENUMS = {
    "color": {"green":r"\bgreen\b|緑", "red":r"\bred\b|赤", "yellow":r"\byellow\b|黄",
              "blue":r"\bblue\b|青", "white":r"\bwhite\b|白"},
    "operation": {"momentary":r"spring[ -]return|momentary|モーメンタリ|自動復帰",
                  "maintained":r"maintained|alternate action|維持形|保持形|オルタネ"},
    "illumination": {"on":r"\billuminated\b|照光", "off":r"non[- ]illuminated|非照光|無照光"},
    "profile": {"flush":r"\bflush\b|平形", "raised":r"\braised\b|突形"},
    "light_source": {"LED":r"\bled\b", "incandescent":r"incandescent|白熱"},
}
SHAPES = {"round":"round", "丸形":"round", "丸型":"round", "square":"square",
          "角形":"angular", "角型":"angular", "正方形":"square", "rectangular":"rectangular", "長方形":"rectangular"}


def normalized(fact: Fact):
    """Hashable engineering value. None is not proof, even for identical raw strings."""
    raw = equipment_words(fact.value).strip().lower()
    key = fact.key
    if key in ("power","output_current","output_voltage") and re.search(
            r"peak|boost|surge|pulse|inrush|momentary|intermittent|ピーク|瞬時|突入|ブースト|短時間",
            " ".join((fact.label,*fact.scope)), re.I):
        return None
    if re.search(r"\b(?:except|excluding|not|only if)\b|除く|不可|非対応|以外|ではない", raw):
        return None
    if key.endswith("voltage"):
        return tuple(sorted({(mode,lo,hi) for mode in ("ac","dc")
                             for lo,hi in voltage_intervals(fact,mode)})) or None
    # A limit_* cell is already bound to the continuous side by the reader.
    # Its original heading can still contain the word "peak".
    if key in ("power","limit_w"):
        return watts_value(raw)
    if key == "contact_rating":
        return contact_point(raw)
    if key == "lamp_frequency":
        m = re.search(r"(?<![\d.-])(\d+(?:\s*/\s*\d+)*)\s*hz\b", raw)
        return "/".join(sorted(set(x.strip() for x in m[1].split("/")))) + " Hz" if m else None
    if key == "shape":
        return SHAPES.get(raw)
    if key in ("output_current","limit_a","diameter"):
        units = r"(mm)" if key=="diameter" else r"(ma|a)"
        m = re.fullmatch(rf"({NUMBER})\s*{units}",raw)
        return scale(m[1], -3 if m[2]=="ma" else 0) if m else None
    if key == "contacts":
        clean = raw.replace(".", "").replace("(", "").replace(")", "")
        m = re.fullmatch(r"(\d+)\s*(?:no|a)\s*[-+/・]?\s*(\d+)\s*(?:nc|b)",clean)
        if m:
            return f"{m[1]}NO+{m[2]}NC"
        single = re.fullmatch(r"(\d+)\s*(no|nc|a|b)",clean)
        if single:
            return f"{single[1]}NO+0NC" if single[2] in ("no","a") else f"0NO+{single[1]}NC"
    if key == "illumination" and re.search(ENUMS[key]["off"],raw):
        return "off"
    found = [v for v,pattern in ENUMS.get(key,{}).items() if re.search(pattern,raw)]
    return found[0] if len(found)==1 else None


def matches(req: Requirement, fact: Fact) -> bool | None:
    if fact.key == "input_voltage":
        views = [view for view in input_facts(fact) if view.key==criterion(req.key)]
        if not views:
            return None
        fact = views[0]
    if criterion(req.key) != fact.key:
        return None
    actual = normalized(fact)
    if actual is None:
        return None
    if req.key.endswith("voltage"):
        intervals = [(a,b) for mode,a,b in actual if mode == req.mode]
        if not intervals:
            return False
        if not req.value:
            return True
        low,high = Decimal(req.value),Decimal(req.high or req.value)
        if req.key in INPUT_KEYS:
            return any(a<=low<=high<=b for a,b in intervals)
        return any((a,b)==(low,high) for a,b in intervals)
    if req.key in ("power","output_current","diameter"):
        target = Decimal(req.value)
        if req.relation=="範囲": return target<=actual<=Decimal(req.high)
        if req.relation=="以上": return actual>=target
        if req.relation=="以下": return actual<=target
        return any(actual == Decimal(v) for v in (req.value, *req.alternatives))
    if req.key == "contact_rating" and actual.rsplit(" · ", 1)[0] != req.value.rsplit(" · ", 1)[0]:
        return None
    if req.key == "shape":
        if actual == "angular" and req.value in ("square","rectangular"):
            return None
        if req.value=="angular":
            return actual != "round"
    return actual == req.value


@dataclass(frozen=True)
class CurrentLimit:
    cap: Decimal | None
    reason: str
    sources: tuple[Fact,...]
    watts: Decimal | None = None
    below_full: bool = False
    partial: bool = False
    voltage: Decimal | None = None
    uncertain_class: bool = False


@dataclass
class Candidate:
    product: Product
    checks: list[tuple[Requirement,str,list[Fact]]]
    status: str
    current_limit: CurrentLimit | None = None
    supply_limit: CurrentLimit | None = None

    @property
    def orderable(self):
        p = self.product
        return bool(self.status=="条件一致" and (not self.current_limit or self.current_limit.cap is not None)
                    and (p.order_page or (p.separate_order and p.parts)))


def contact_point(text: str) -> str | None:
    """One utilization category, voltage and current from one operational rating."""
    m = re.fullmatch(rf"({NUMBER})\s*a\s+at\s+({NUMBER})\s*v,?\s*((?:ac|dc)-\d+)"
                     r"(?:,\s*\w+)?(?:\s+conforming to [\w /.-]+)?", text.strip(), re.I)
    if not m:
        return None
    return f"{m[3].upper()} · {Decimal(m[2]).normalize():f} V · {Decimal(m[1]).normalize():f} A"


_LIMIT_HINT = re.compile(r"\bderat(?:e|ing)\b|負荷率?|ディレーティング|(?:\bload|output current)\s*(?:≤|<|max|limit|must|reduce|\d+\s*%)",re.I)
_LOAD_LIMIT = re.compile(
    rf"(?:load|output current|負荷率?)\s*(?:≤|<=|max\.?)\s*({NUMBER})\s*%\s*(?:at|@|when)\s*"
    rf"(?:(ac|dc)\s*)?{SPAN}\s*v\s*(ac|dc)?(?:\s+input)?[.]?",re.I)


def parse_load_limit(note):
    note = re.sub(rf"^((?:AC|DC)\s*{NUMBER}(?:\s*[~〜～-]\s*{NUMBER})?\s*V)\s*(?:の)?時(?:は|の)?\s*"
                  rf"負荷率?\s*({NUMBER})\s*%\s*以下[。]?$",r"Load ≤ \2% at \1",note,flags=re.I)
    return _LOAD_LIMIT.fullmatch(note)


def curve_bound(rule: LoadRule, low: Decimal, high: Decimal):
    """Upper bound established by labels. A rising segment proves <100%, not a number."""
    if rule.kind=="unknown":
        return None,False,"曲線と型式・軸の対応が未確認"
    if rule.kind=="factor":
        return Decimal(rule.percent),False,f"入力係数 {Decimal(rule.percent)/100:f}"
    if rule.kind=="slope":
        if low>=Decimal(rule.full):
            return Decimal(100),False,f"{rule.full} V未満の低入力制限なし"
        return None,True,f"{rule.full} V未満は{rule.percent}%/Vの負荷低減。基準条件を確認"
    if not Decimal(rule.low)<=low<=high<=Decimal(rule.high):
        return None,False,"曲線の対象範囲外"
    if rule.kind=="flat" or low>=Decimal(rule.full):
        start=rule.low if rule.kind=="flat" else rule.full
        return Decimal(100),False,f"{start}～{rule.high} Vで100%"
    if rule.kind=="step" or low==Decimal(rule.low):
        return Decimal(rule.percent),False,f"{low:f} Vで{rule.percent}%"
    return None,True,f"{rule.full} Vで100%。指定範囲に100%未満の区間あり。途中の値は補間しません"


def current_limit(evidence: list[Fact], requirements: list[Requirement]) -> CurrentLimit | None:
    """Only model-bound text can establish a limit. Never interpolate a graph."""
    inputs = [r for r in requirements if r.key in INPUT_KEYS]
    has_demand = any(r.load for r in requirements)
    notes = {}
    for f in evidence:
        if f.key not in (*INPUT_KEYS, "output_current","power"):
            continue
        clauses = [*f.scope, *re.findall(r"\(([^()]+)\)", equipment_words(f.value))]
        if _LIMIT_HINT.search(re.sub(r"\([^()]*\)", "", f.value)):
            clauses.append(f.value)
        for clause in clauses:
            note = " ".join(equipment_words(clause).split())
            if (has_demand and f.key in ("output_current","power")
                    and re.search(r"(?:°\s*C|ambient|temperature|mounting|orientation|取付|取付け|周囲温度)",note,re.I)):
                return CurrentLimit(None,f"温度・取付条件別の電流を原本で確認してください。{note}（p.{f.page}）",(f,))
            if _LIMIT_HINT.search(note):
                notes.setdefault((note,f.page), f)
    if not (inputs or has_demand):
        return None
    active = []
    for (note,page), fact in notes.items():
        m = parse_load_limit(note)
        if not m or bool(m[2])==bool(m[5]) or not 0 < Decimal(m[1]) <= 100:
            return CurrentLimit(None,f"負荷制限の適用条件を確定できません。{note}（p.{page}）",(fact,))
        mode = (m[2] or m[5]).lower()
        lo,hi = Decimal(m[3]),Decimal(m[4] or m[3])
        if hi < lo:
            return CurrentLimit(None,f"負荷制限の電圧範囲を確認してください（p.{page}）。",(fact,))
        if not inputs:
            # A nominal-only search is independent of restrictions outside the
            # documented nominal envelope (e.g. a DC-only exception on an AC supply).
            ratings = [f for f in evidence if f.key=="rated_input_voltage" and normalized(f)]
            if ratings and not any(a<=hi and b>=lo for f in ratings for a,b in voltage_intervals(f,mode)):
                continue
            return CurrentLimit(None,f"入力電圧を指定して負荷制限を確認してください。{note}（p.{page}）",(fact,))
        for r in inputs:
            if r.mode != mode:
                continue
            low,high = Decimal(r.value),Decimal(r.high or r.value)
            if low<=hi and high>=lo:
                active.append((Decimal(m[1]),fact,note))
    annotations = []
    uncertain = False
    below_full = False
    unknown_segment = False
    for f in evidence:
        if not f.rule:
            continue
        for req in inputs:
            if req.mode!=f.rule.mode:
                continue
            bound,reduced,detail = curve_bound(f.rule,Decimal(req.value),Decimal(req.high or req.value))
            annotations.append((f,f"{f.label}（p.{f.page}） {req.mode.upper()} {detail}"))
            if bound is None:
                below_full |= reduced
                uncertain |= not reduced
                if reduced:
                    # A written ceiling can corroborate ONLY a known floor in this same
                    # interval. Never use another curve's or another input's limit.
                    covered = f.rule.kind=="ramp" and any(
                        p<=Decimal(f.rule.percent) and (m:=parse_load_limit(note))
                        and (m[2] or m[5]).lower()==req.mode
                        and Decimal(m[3])<=Decimal(req.value)<=Decimal(m[4] or m[3])
                        for p,_,note in active)
                    unknown_segment |= not covered
            elif not 0<bound<=100:
                uncertain = True
            elif bound<100:
                active.append((bound,f,detail))
    if not active and not annotations:
        return None
    currents = [f for f in evidence if f.key=="output_current" and current_applies(f,requirements)]
    ratings = {normalized(f) for f in currents}
    proofs = tuple(dict.fromkeys([*currents, *(f for _,f,_ in active), *(f for f,_ in annotations)]))
    info=" ／ ".join(dict.fromkeys(s for _,s in annotations))
    if uncertain or unknown_segment:
        return CurrentLimit(None,info+"。電流上限は原本で確認してください。",proofs,
                            below_full=below_full and not uncertain,partial=below_full and not uncertain)
    if not active:
        # The chart establishes full load for the input only, at its stated conditions.
        active.append((Decimal(100),annotations[0][0],""))
    if len(ratings)!=1 or None in ratings or len({p for p,_,_ in active})!=1:
        return CurrentLimit(None,info+" 同じ型式の定格電流と適用負荷率を一意に確認できません。",proofs)
    percent,source,note = active[0]
    if not source.rule and any(f.rule.kind=="step" and f.rule.full==r.value for f,_ in annotations
                               for r in inputs if r.mode==f.rule.mode):
        info+="。境界のため、より厳しい表の上限を適用"
    rated = ratings.pop()
    cap = rated*percent/100
    explanation = (("" if source.rule else f"{note}（p.{source.page}）　") + info +
                   f"　定格 {rated:f} A（p.{currents[0].page}） × {percent.normalize():f}% ＝ 上限 {cap:f} A")
    return CurrentLimit(cap,explanation,proofs,below_full=percent<100)


def current_applies(fact: Fact, requirements: list[Requirement]) -> bool:
    """Accept a conditional current only at an explicitly covered input voltage."""
    if fact.key != "output_current" or not fact.scope:
        return True
    inputs = [req for req in requirements if req.key in INPUT_KEYS]
    for condition in fact.scope:
        condition = equipment_words(condition).lower().strip()
        if parse_load_limit(condition):
            continue  # checked against the input and rated current together
        if not re.fullmatch(
            rf"(?:at\s+|input\s*:?\s*|入力\s*)?{SPAN}\s*v\s*(?:ac|dc)(?:\s+input)?",
            condition,
        ):
            return False
        if not inputs or not all(matches(req, Fact(criterion(req.key), condition, "Input voltage", fact.page))
                                 is True for req in inputs):
            return False
    return True


def continuous(fact):
    return fact.key=="power" and bool(re.search(
        r"continuous|steady.state|max(?:imum)?\s+output\s+(?:power|wattage)|連続|最大出力電力",fact.label,re.I))


def fixed_output(evidence, requirements, restriction):
    """A class is a filter, never sufficient proof of continuous watts.

    Return an applicable limit and a separate absolute ceiling. A curve without
    a readable percentage can only reduce the latter, never prove feasibility.
    """
    currents=[f for f in evidence if f.key=="output_current" and current_applies(f,requirements)]
    volts=[f for f in evidence if f.key=="output_voltage"]
    powers=[f for f in evidence if f.key=="power"]
    bounds=[f for f in evidence if f.key in ("limit_w","limit_a","limit_unknown")]
    sources=tuple(dict.fromkeys([*volts,*currents,*powers,*bounds,*(restriction.sources if restriction else ())]))
    ratings={normalized(f) for f in currents}
    rated=next(iter(ratings)) if len(ratings)==1 else None
    points={point for f in volts for point in normalized(f) or ()}
    voltage=None
    if len(points)==1:
        mode,lo,hi=next(iter(points))
        # Some ordering tables state DC in a separate, model-bound header.
        if mode=="dc" and lo==hi and all(normalized(f) or
                ((m:=re.fullmatch(rf"({NUMBER})\s*v",f.value.strip(),re.I)) and Decimal(m[1])==lo)
                for f in volts):
            voltage=lo
    multi=any(f.key=="output_scope" for f in evidence) or len(points)>1 or any(
        re.search(r"可変|調整|adjustable|multiple|multi.output|channel|ch\s*\d|複数出力|出力\s*\d",
                  " ".join([f.label,*f.scope]),re.I) for f in [*volts,*currents,*powers])
    if multi or any(lo!=hi for mode,lo,hi in points):
        if any(r.load for r in requirements):
            return CurrentLimit(None,"可変・複数出力のため、対象出力と連続負荷の対応を確認してください",sources),None
        voltage=None
    def rated_power(f):
        return bool(re.fullmatch(r"(?:rated (?:output )?power|定格出力電力)",f.label.strip(),re.I))
    classes={normalized(f) for f in powers if not continuous(f) and not rated_power(f)}
    explicit={normalized(f) for f in powers if continuous(f) or rated_power(f)}
    watt_limits={normalized(f) for f in bounds if f.key=="limit_w"}
    explicit.update(watt_limits)
    amperes={normalized(f) for f in bounds if f.key=="limit_a"}
    unknown=[f for f in bounds if f.key=="limit_unknown"]
    uncertain=(unknown or len(classes)>1 or None in classes or None in explicit or None in amperes or
               any(s and not parse_load_limit(s) for f in powers for s in f.scope))
    if restriction:
        reason=restriction.reason
    else:
        reason="入力未指定・定格基準" if not any(r.key in INPUT_KEYS for r in requirements) else "定格基準"
    raw="、".join(f"{f.label} {f.scope[0] if f.key.startswith('limit_') and f.scope else f.value}（p.{f.page}）"
                  for f in [*powers,*bounds])
    if raw:
        reason+="　"+raw
    # Hard ceilings prove exclusion. A class in an ordering table is not
    # itself a maximum. Do not promote an unconfirmed gap to usable power.
    hard=[normalized(f) for f in powers if (continuous(f) or rated_power(f))
          and not f.scope and normalized(f) is not None]
    hard.extend(watt_limits-{None})
    current_bounds=[x for x in (rated,restriction.cap if restriction else None,*amperes) if x is not None and x>0]
    if voltage and current_bounds:
        hard.append(product_watts(voltage,min(current_bounds)))
    absolute=min(hard) if hard else None
    if restriction and restriction.cap is None:
        return replace(restriction,sources=sources,reason=reason,voltage=voltage),absolute
    cap=min(current_bounds) if rated and current_bounds else None
    watts=None
    gap=False
    if uncertain or (not voltage and (explicit or bounds)):
        cap=None
        reason+="　出力上限の値・適用条件を確定できません。原本で確認してください"
    elif cap and voltage:
        steady=any(re.search(r"\b(?:continuous|rated)\b|連続|定格",f.label,re.I) for f in currents)
        if not powers and not bounds and not steady:
            cap=None
            reason+="　出力電流の欄だけでは連続定格を確認できません。定格・連続出力の資料を確認してください"
        else:
            watts=absolute
            reason+=f"　同一出力 {voltage:f} V × {cap:f} A ＝ {product_watts(voltage,cap):f} W"
            common=min(classes) if classes else None
            # A coefficient on the load ratio does not tell us which of two
            # conflicting catalogue bases applies. Confirm the overlap only.
            if common and restriction and any(f.rule and f.rule.kind=="factor" for f in restriction.sources):
                common=common*(restriction.cap/rated)
            if common and common<absolute and not explicit:
                gap=True
                watts=common
                reason+=f"　容量区分と定格積に差があり、{watts:f} W 超～{absolute:f} W は連続供給の裏付けが不足するため要確認"
            # This quotient is display-only. Decide the current request by
            # multiplying its exact decimal by the output voltage below.
            cap=min(cap,watts/voltage)
            reason+=f"　連続電力の計算上限 {watts.normalize():f} W"+("（確認できる範囲）" if gap else "")
            reason+="　電圧・電流の根拠 "+", ".join(f"p.{page}" for page in sorted({f.page for f in volts+currents}))
    elif any(r.load for r in requirements):
        reason+="　同一出力の固定DC電圧・連続電流または適用条件を確定できません"
    return CurrentLimit(cap,reason,sources,watts,bool(restriction and restriction.below_full),
                        voltage=voltage,uncertain_class=gap),absolute


def load_status(supply, absolute, key, target, evidence):
    """One test in W for the two representations of a fixed DC load."""
    if key=="output_current" and supply.voltage is None:
        if supply.cap is None:
            return "未確認"
        return "一致" if target<=supply.cap else "不一致"
    watts=product_watts(supply.voltage,target) if key=="output_current" else target
    if absolute is not None and watts>absolute:
        return "不一致"
    if supply.watts is not None and watts<=supply.watts:
        return "一致"
    if supply.below_full and watts==_full_power(evidence):
        return "不一致"
    return "未確認"


def compare(request: Request, product: Product) -> Candidate:
    checks=[]
    evidence = list(dict.fromkeys(f for original in product.facts for f in input_facts(original)))
    limit = current_limit(evidence,request.conditions) if product.family=="電源" else None
    supply,absolute=(fixed_output(evidence,request.conditions,limit)
                     if product.family=="電源" else (None,None))
    for req in request.conditions:
        key = criterion(req.key)
        facts=[f for f in evidence if f.key==key]
        if key=="power" and not req.load:
            facts=[f for f in facts if not continuous(f)]
        if key in INPUT_KEYS:
            same_mode = [f for f in facts if list(voltage_intervals(f,req.mode))]
            facts = same_mode or facts
        applicable = [f for f in facts if current_applies(f, request.conditions)]
        demand=req.load
        target=min(map(Decimal,(req.high or req.value,*req.alternatives))) if demand else None
        # A load given as a range or maximum must be supported at its worst case.
        probe=replace(req,key=key,value=str(target),relation="以上") if demand else req
        outcomes={matches(probe,f) for f in applicable} - {None}
        if req.key == "contact_rating" and outcomes == {True}:
            applicable = [f for f in applicable if matches(req, f) is True]
            outcomes = {True}
        status="一致" if outcomes=={True} else "不一致" if outcomes=={False} else "未確認"
        proof = applicable or facts
        if demand and supply:
            proof = list(dict.fromkeys([*proof,*supply.sources]))
            status=load_status(supply,absolute,key,target,evidence)
        if key == "rated_input_voltage" and status == "一致":
            # Keep corroborating range pages as typed references, never as proof
            # of a missing rating. A contradictory range needs manual review.
            operating_req = replace(req, key="operating_input_voltage")
            ranges = [f for f in evidence if f.key=="operating_input_voltage" and matches(operating_req, f) is not None]
            if any(not matches(operating_req,f) for f in ranges):
                status = "未確認"
            proof = [*proof, *ranges]
        checks.append((req,status,proof))
    if any(status=="不一致" for _,status,_ in checks): status="対象外"
    elif (request.family!=product.family or request.unresolved or (not checks and not request.browse)
          or not product.facts or product.series_only or (limit and limit.cap is None and not limit.partial)
          # An ambiguous pair cannot establish which value belongs to the
          # continuous rating. Other conditional limits affect load checks
          # in fixed_output, not an independent voltage or nameplate lookup.
          or any(f.key=="limit_unknown" and mixed_output_roles(f.label) for f in evidence)
          or any(status!="一致" for _,status,_ in checks)): status="要確認"
    else: status="条件一致"
    return Candidate(product,checks,status,supply if limit else None,supply)


def _full_power(evidence):
    currents={normalized(f) for f in evidence if f.key=="output_current"}
    volts={lo for f in evidence if f.key=="output_voltage" and normalized(f)
           for mode,lo,hi in normalized(f) if mode=="dc" and lo==hi}
    if len(currents)==len(volts)==1 and None not in currents:
        return currents.pop()*volts.pop()
