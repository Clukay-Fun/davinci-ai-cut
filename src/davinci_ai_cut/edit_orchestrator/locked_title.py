"""Local, lossless title layout and conservative conflicts with comparable claims."""

import re
from decimal import Decimal
from unicodedata import category, normalize

from .baseline import require

_NUM = r"[零〇一二两三四五六七八九十百千万亿\d]+"
_ATOM = re.compile(
    rf"[负+＋−－-]?[¥￥$]?(?:{_NUM}(?:[,.，．点]{_NUM})*(?:[多余][百千万亿]*)?)"
    r"(?:美元|人民币|欧元|港元|元|块|%|％|年|月|日|号|人|次)?"
    r"|[a-zA-Z0-9]+"
    r"|[不没无未非勿别][得会可应能是有要需]?"
)
_PAUSE = "，。！？；：、,!?;:"
_BOUNDARY = ("为什么", "为何", "怎么", "如何", "却", "但", "还是", "是否", "能否", "如果")


def display_text(text: str) -> str:
    """Remove exactly the optional user line boundary. Preserve spacing and punctuation."""
    lines = re.split(r"\r?\n", text)
    require(
        len(lines) <= 2
        and all(line.strip() for line in lines)
        and all(
            category(c)[0] != "C" and category(c) not in ("Zl", "Zp")
            for line in lines
            for c in line
        ),
        "锁定标题需要一至两行可显示文字",
    )
    return "".join(lines)


def layout(text: str, rows: int, printing: dict | None) -> list[str]:
    """Split the original string at a legal seam, never a normalized copy of it."""
    from davinci_ai_cut.subtitle_style.captions import advance_width

    original = re.split(r"\r?\n", text)
    text = display_text(text)
    require(rows in (1, 2), "锁定标题需要样片支持一至两行")
    require(len(original) <= rows, "锁定标题硬换行与样片行数冲突")
    spacing = printing["title"]["spacing"] if printing else 1
    limit = 0.91 if printing else 0.815

    def width(line):
        return advance_width(line, 0.075) * spacing

    if rows == 1:
        require(width(text) <= limit, "锁定标题超过单行排印范围")
        return [text]
    # A space between a monetary value and its unit is not a legal line boundary.
    positions = [i for i, c in enumerate(text) if not c.isspace()]
    compact = "".join(text[i] for i in positions)
    protected = {i for m in _ATOM.finditer(text) for i in range(m.start() + 1, m.end())}
    protected.update(
        i
        for token in (_AMOUNT, _DATE)
        for m in token.finditer(compact)
        for i in range(positions[m.start()] + 1, positions[m.end() - 1] + 1)
    )
    candidates = []
    seams = [len(original[0])] if len(original) == 2 else range(1, len(text))
    for i in seams:
        if i in protected or category(text[i]).startswith("M"):
            continue
        left, right = text[:i].rstrip(), text[i:].lstrip()
        if not left or not right or right[0] in _PAUSE + "》”）)]」" or left[-1] in "《“（([「":
            continue
        a, b = width(text[:i]), width(text[i:])
        if max(a, b) > limit:
            continue
        # Prefer a whole clause and then a word boundary to an arbitrary midpoint.
        seam = 2
        if left[-1] in _PAUSE:
            seam = 0
        elif right.startswith(_BOUNDARY) or text[i - 1].isspace():
            seam = 1
        candidates.append((seam, abs(a - b), i))
    require(candidates, "锁定标题无法安全分行或超出字号下限")
    index = min(candidates)[-1]
    return [text[:index], text[index:]]


# These checks flag explicit contradictions, not a missing literal quotation. A user
# can supply a distinct title. Unknown actors, omissions or paraphrases are not proof
# of the opposite. No diagnostic changes either side of the comparison.
_AMOUNT = re.compile(
    rf"(?P<number>[-负−]?{_NUM}(?:[.]\d+)?)(?:多|余)?(?P<unit>[百千万亿]{{0,2}})(?:多|余)?"
    r"(?P<currency>美元|欧元|港元|元|块)"
)
_DATE = re.compile(
    r"(?P<year>\d{4})(?:[年./-](?P<month>\d{1,2})(?:[月./-](?P<day>\d{1,2})[日号]?|月)?|年)"
    r"|(?P<m>\d{1,2})月(?P<d>\d{1,2})[日号]"
)
_PREDICATE = re.compile(
    r"打赏|转回|转账|转给|退款|退还|返还|支付|付款|借款|贷款|借给|借入|借出|收款|"
    r"欠款|欠|还款|偿还|汇款|赔偿|金额|罚款|集资|判决|判刑|判处|签约|签订|到期|生效|"
    r"违法|犯罪|构成|成立|承担|同意|允许|可以|有罪|有权|有效|负责|担保|归还"
)
_ROLE = (
    r"甲方|乙方|丙方|原告|被告|主播|打赏人|用户|观众|买方|卖方|债权人|债务人|"
    r"公司|银行|借款人|出借人|父亲|母亲|父母|儿子|女儿|爸爸|妈妈|姐姐|妹妹|哥哥|弟弟|"
    r"丈夫|妻子|配偶|夫妻|担保人|保证人|[一-龥]某|[甲乙丙丁AB]"
)
ROLE = re.compile(_ROLE)
_FLOW = re.compile(
    rf"(?P<left>{_ROLE})(?:向|给)(?P<right>{_ROLE})(?P<verb>转账|打赏|付款|汇款|支付|借款|还款)"
    rf"|(?P<from>{_ROLE})(?P<action>起诉|欠|转给|借给|打赏|支付给|汇给|还给|给)(?P<to>{_ROLE})"
)
_SCALE = {"十": 10, "百": 100, "千": 1000, "万": 10000, "亿": 100000000}


def _amount(match):
    raw = match["number"].replace("负", "-").replace("−", "-") + match["unit"]
    raw = raw.translate(str.maketrans("零〇一二两三四五六七八九", "001223456789"))
    # Compare numeric values, so 30万元, 三十万元 and 300000元 agree.
    total = section = Decimal(0)
    digits = ""
    for c in raw.removeprefix("-"):
        if c not in _SCALE:
            digits += c
            continue
        scale = _SCALE[c]
        if scale < 10000:
            section += Decimal(digits or "1") * scale
        else:
            total += (section + Decimal(digits or "0")) * scale
            section = Decimal(0)
        digits = ""
    value = (total + section + Decimal(digits or "0")) * (-1 if raw.startswith("-") else 1)
    return value, match["currency"].replace("块", "元")


def _context(clause, match):
    # A transcript may have no punctuation for the entire take. Do not let a
    # distant speaker or an earlier transaction stand in for the local one.
    start, end = match.span()
    before = list(_PREDICATE.finditer(clause, max(0, start - 8), start))
    after = _PREDICATE.search(clause, end, end + 8)
    predicate = before[-1] if before else None
    if after and (not predicate or after.start() - end < start - predicate.end()):
        predicate = after
    if not predicate:
        return clause[max(0, start - 6) : start] + "#" + clause[end : end + 6], ()
    a, b = min(start, predicate.start()), max(end, predicate.end())
    roles = tuple(re.findall(_ROLE, clause[max(0, a - 6) : b]))
    return predicate[0], roles


def _claims(text):
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))|[ \t]", "", normalize("NFKC", text))
    text = text.replace("无罪", "不有罪").replace("无效", "不有效").replace("无权", "不有权")
    facts = {}
    for clause in re.split(r"[,。!?;:、\r\n]", text):
        if not clause:
            continue
        for m in _FLOW.finditer(clause):
            left, right = m["left"] or m["from"], m["right"] or m["to"]
            action = m["verb"] or m["action"]
            if action == "借款":
                left, right, action = right, left, "借给"
            if action == "转给":
                action = "转账"
            if left != right:
                facts.setdefault(("RELATION", action, *sorted((left, right))), set()).add(left)
        for m in _PREDICATE.finditer(clause):
            subject = re.sub(
                r"(?:已经|已|尚未|未曾|从未|没有|并未|并不|不|没|未|不得|禁止|可以|必须)+$",
                "",
                clause[: m.start()],
            )
            negative = bool(re.search(r"(?:不|没|没有|未|未曾|不得|禁止)$", clause[: m.start()]))
            facts.setdefault(("NEGATION", m[0], subject), set()).add(negative)
        for kind, pattern in (("AMOUNT", _AMOUNT), ("DATE", _DATE)):
            for m in pattern.finditer(clause):
                if kind == "AMOUNT":
                    value = _amount(m)
                else:
                    value = tuple(
                        int(v) if v else None
                        for v in (m["year"], m["month"] or m["m"], m["day"] or m["d"])
                    )
                anchor, actors = _context(clause, m)
                facts.setdefault((kind, anchor), set()).add((actors, value))
    return facts


def conflicts(title_text: str, body_text: str) -> list[str]:
    """Stable reason codes for direct, comparable disagreements, never replacement text."""
    title, body = _claims(display_text(title_text)), _claims(body_text)
    issues = set()
    for key in title.keys() & body.keys():
        kind = key[0]
        if kind in ("NEGATION", "RELATION"):
            if not title[key] <= body[key]:
                issues.add(kind)
            continue
        for actors, value in title[key]:
            comparable = [v for who, v in body[key] if not actors or not who or who == actors]
            if not comparable:
                continue
            if kind == "DATE":
                if all(
                    any(a and b and a != b for a, b in zip(value, other, strict=True))
                    for other in comparable
                ):
                    issues.add(kind)
            elif value not in comparable:
                issues.add(kind)
    return [f"TITLE_{kind}_CONFLICT" for kind in sorted(issues)]
