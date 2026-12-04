"""Parse a complete report cell into whole won, preserving unreadable values."""
import re
from decimal import Decimal


UNIT = {"원": 1, "천원": 1_000, "만원": 10_000, "백만원": 1_000_000, "억원": 100_000_000}
KB_SUMMARY_COLUMNS = ("KB손해보험", "손해보험", "생명보험", "공제/체신")


def verified_kb_breakdown(value, total):
    if type(total) is not int or not isinstance(value, dict) or not value:
        return None
    if any(k not in KB_SUMMARY_COLUMNS or type(v) is not int or v < 0 for k, v in value.items()):
        return None
    return value if sum(value.values()) == total else None
_UNIT_NAME = "|".join(UNIT)
_NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
_PART = re.compile(rf"({_NUMBER})\s*([천백십]?)")
_SMALL = {"천": 1000, "백": 100, "십": 10, "": 1}


def report_unit(page_text: str, header: str = "") -> str | None:
    column = re.search(rf"[（(]\s*(?:단위\s*[:：]?\s*)?({_UNIT_NAME})\s*[)）]", header)
    if column:
        return column[1]
    units = set(re.findall(rf"단위\s*[:：]\s*({_UNIT_NAME})", page_text))
    return units.pop() if len(units) == 1 else None


def _small_group(text: str) -> Decimal | None:
    total = Decimal(0)
    previous = None
    while text:
        part = _PART.match(text)
        if not part:
            return None
        scale = _SMALL[part[2]]
        value = Decimal(part[1].replace(",", "")) * scale
        if previous is not None and (scale >= previous or value >= previous):
            return None
        total += value
        previous = scale
        text = text[part.end():].strip()
    return total


def parse_amount(amount_text: str | None, unit: str | None = None) -> int | None:
    text = str(amount_text if amount_text is not None else "").strip()
    if not text or len(text) > 80 or sum(ch.isdigit() for ch in text) > 20:
        return None
    explicit_won = text.endswith("원")
    if explicit_won:
        text = text[:-1].strip()
    if not text:
        return None
    has_large_unit = "억" in text or "만" in text
    total = Decimal(0)
    for marker, scale in (("억", 100_000_000), ("만", 10_000)):
        if marker in text:
            leading, _, text = text.partition(marker)
            value = _small_group(leading.strip()) if leading.strip() else None
            if value is None or (marker == "만" and total and value >= 10_000):
                return None
            total += value * scale
            text = text.strip()
    tail = _small_group(text)
    if tail is None or (total and tail >= (10_000 if "만" in str(amount_text) else 100_000_000)):
        return None
    total += tail
    if not explicit_won and not has_large_unit and total:
        if unit not in UNIT:
            return None
        total *= UNIT[unit]
    if total != total.to_integral_value() or total > 9_007_199_254_740_991:
        return None
    return int(total)


def verified_kb_diagnosis(value, goal, status):
    """Validate a printed KB difference against both amounts on the diagnosis row."""
    if not isinstance(value, dict) or type(goal) is not int or goal < 0:
        return None
    page, current, difference = (value.get(k) for k in ("page", "current", "difference"))
    if any(type(n) is not int for n in (page, current, difference)) or page < 1 or current < 0:
        return None
    valid_status = {"미가입"} if current == 0 and difference < 0 else set()
    valid_status.update({"부족"} if difference < 0 else {"적정", "충분", "과다"})
    if difference != current - goal or status not in valid_status:
        return None
    return {"page": page, "current": current, "difference": difference}
