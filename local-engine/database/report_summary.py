"""Read source totals and their assessment criteria from the same report."""
from __future__ import annotations

import re
from collections import defaultdict

import pdfplumber
from pdfplumber.utils import cluster_objects

from .policy_coverages import compact, infer_amount_status, normalize_standard_name, parse_amount
from hashlib import sha256
from .report_money import KB_SUMMARY_COLUMNS, report_unit, verified_kb_breakdown, verified_kb_diagnosis


ASSESSMENTS = {"충분", "부족", "미가입", "적정", "확인필요"}
# A similar catalogue label does not establish the same coverage or rate range.
KB_DISTINCT = {
    "상해80%미만후유장해", "질병80%미만후유장해", "장기요양간병비",
    "간병인/간호간병상해일당", "간병인/간호간병질병일당", "고액암",
    "벌금(대인/스쿨존/대물)", "가족/일상/자녀배상", "3대비급여실손",
}


def meritz_contract_list(path: str, pages: list[tuple[int, str]]) -> list[dict] | None:
    """Return None for an absent list and an empty list for a verified empty table."""
    candidates = [number for number, text in pages if "보유계약리스트" in compact(text)]
    if not candidates:
        return None
    contracts = []
    found = False
    cycles = {"매월납": "MONTHLY", "월납": "MONTHLY", "년납": "YEARLY", "연납": "YEARLY", "일시납": "SINGLE"}
    with pdfplumber.open(path) as pdf:
        for number in candidates:
            for ti, table in enumerate(pdf.pages[number - 1].extract_tables()):
                if not table or table[0] != ["회사", "보장기간", "만기연령", "납입기간", "납입횟수", "보험료", "기납입보험료"]:
                    continue
                found = True
                for ri, cells in enumerate(table[2:], 2):
                    if len(cells) != 7:
                        continue
                    company, _, product = (cells[0] or "").partition("\n")
                    dates = re.findall(r"\d{4}\.\d{2}\.\d{2}", cells[1] or "")
                    if not company or not product or not dates:
                        continue
                    cycle, _, term = (cells[3] or "").partition("/")
                    premium = re.fullmatch(r"([\d,]+)원", compact(cells[5]))
                    contracts.append({
                        "insurer": company.strip(), "product_name": "".join(product.splitlines()).strip(),
                        "issued_date": dates[0].replace(".", "-"),
                        "end_date": dates[1].replace(".", "-") if len(dates) > 1 and not dates[1].startswith("9999.") else None,
                        "insured_period": cells[2] or None, "payment_period": term.strip() or None,
                        "payment_cycle": cycles.get(cycle.strip()),
                        "premium_won": int(premium[1].replace(",", "")) if premium else None,
                        "source_page": number, "source_table": ti, "source_row": ri,
                    })
    return contracts if found else None


def _compact_meritz_cards(page, number: int) -> list[dict]:
    # A horizontal band has up to three independent cards. Bind the title
    # and amounts by their left edge so an unreadable neighbour cannot shift them.
    lines = cluster_objects(page.extract_words(), "top", tolerance=3)
    rows = []
    for heading, values in zip(lines, lines[1:]):
        values = sorted(values, key=lambda word: word["x0"])
        starts = [i for i, word in enumerate(values) if word["text"] == "보장"]
        for i, end in zip(starts, starts[1:] + [len(values)]):
            cell = values[i:end]
            amounts = re.fullmatch(r"보장\s+(.+?)\s+권장금액\s+(.+)", " ".join(w["text"] for w in cell))
            if not amounts:
                continue
            left = cell[0]["x0"]
            right = values[end]["x0"] if end < len(values) else page.width
            title = sorted((w for w in heading if left-3 <= w["x0"] < right-3), key=lambda w: w["x0"])
            if not title or abs(title[0]["x0"]-left) > 3:
                continue
            match = re.fullmatch(r"(.+?)\s+(\S+)\s+\d[\d,.]*\s*%", " ".join(w["text"] for w in title))
            if not match or match[2] not in ASSESSMENTS or "%" in match[1]:
                continue
            raw, status = match.groups()
            current, goal = amounts.groups()
            amount = parse_amount(current)
            rows.append(dict(source_type="observed_summary", coverage_name=raw, source_coverage_name=raw,
                             amount=amount, amount_text=current, amount_status=infer_amount_status(amount, current),
                             recommended_amount_text=goal, recommended_amount=parse_amount(goal), source_status=status,
                             source_page=number, source_table=0, source_row=len(rows), recommendation_page=number,
                             report_format="메리츠"))
    return rows


def _kb_diagnosis(row, page, unit, goal):
    token = row[4]
    sign = token[:1]
    signed = sign in ("+", "-", "−", "–")
    magnitude = parse_amount(token[1:] if signed else token, unit)
    if magnitude is None or (magnitude and not signed):
        return None
    difference = -magnitude if sign in ("-", "−", "–") else magnitude
    return verified_kb_diagnosis(
        {"page": page, "current": parse_amount(row[3], unit), "difference": difference}, goal, row[5])


def read_report_summary(path: str, pages: list[tuple[int, str]]) -> list[dict]:
    summary = []
    goals = defaultdict(list)
    diagnoses = defaultdict(list)
    compact_pages = []
    with pdfplumber.open(path) as pdf:
        for number, text in pages:
            title = compact(text)
            if title.startswith("간편보장분석") and "컨설팅전" in title[:45]:
                compact_pages.append(number)
            meritz = "보장별상세내역" in title and "권장금액" in title
            kb_total = "전체보장현황" in title and "기준담보" in title
            kb_goal = "진단현황" in title or "담보진단" in title
            if not (meritz or kb_total or kb_goal):
                continue
            pdf_page = pdf.pages[number - 1]
            # This KB form prints the column headings in a shared background image.
            known_layout = kb_total and any(
                img.get("srcsize") == (1654, 2339) and
                sha256(img["stream"].get_rawdata()).hexdigest() == "dccede3676d876974126aec3648397ac6a23b8f3ac3136f33645c7b4c5b8443e"
                for img in getattr(pdf_page, "images", ())
            )
            for ti, table in enumerate(pdf_page.extract_tables()):
                columns = None
                if kb_total:
                    for cells in table:
                        labels = tuple(compact(c or "") for c in cells[3:])
                        if len(cells) == 7 and set(labels) == set(KB_SUMMARY_COLUMNS):
                            columns = labels
                            break
                    if columns is None and known_layout:
                        columns = KB_SUMMARY_COLUMNS
                header = next((cells for cells in table if len(cells) >= 4 and
                               ("권장금액" in compact(cells[2] or "") or
                                any("기준담보" in compact(c or "") for c in cells))), [])
                meritz_table = meritz and bool(header) and "가입금액" in compact(header[3] or "")
                current_unit = report_unit(text, (header[3 if meritz_table else 2] or "") if header else "")
                goal_unit = report_unit(text, (header[2] or "") if header else "")
                group = None
                for ri, cells in enumerate(table):
                    row = [" ".join((cell or "").split()) for cell in cells]
                    if len(row) < 6 or not row[1]:
                        continue
                    raw = row[1]
                    goal = status = None
                    goal_page = None
                    if meritz_table and row[5] in ASSESSMENTS:
                        current, goal, status = row[3], row[2], row[5]
                        goal_page = number
                        standard = raw
                    elif kb_total and len(row) == 7 and all(re.fullmatch(r"[\d,.억만천백십원+–\-\s]*", c) for c in row[3:]):
                        current = row[2]
                        standard = raw if compact(raw) in KB_DISTINCT else normalize_standard_name(None, raw)
                    elif kb_goal and len(row) in (6, 8):
                        assessment = row[5] if len(row) == 6 else row[4]
                        target = parse_amount(row[2], goal_unit)
                        if len(row) == 6 and "전체담보진단현황" in title:
                            # The eight-column insurer breakdown has no signed difference column.
                            diagnoses[compact(raw)].append(_kb_diagnosis(row, number, report_unit(text), target))
                        if assessment in ASSESSMENTS or assessment == "과다":
                            goals[compact(raw)].append((row[2], target, assessment, number))
                        continue
                    else:
                        continue
                    value = parse_amount(current, current_unit)
                    breakdown = None
                    if kb_total and columns and not meritz_table:
                        values = {label: parse_amount(cell, current_unit) for label, cell in zip(columns, row[3:])
                                  if cell not in ("", "-", "–")}
                        breakdown = verified_kb_breakdown(values, value)
                    group = row[0] or group
                    summary.append(dict(source_type="observed_summary", coverage_name=standard,
                        source_coverage_name=raw, source_group=group, amount=value, amount_text=current,
                        amount_status=infer_amount_status(value, current), recommended_amount_text=goal,
                        recommended_amount=parse_amount(goal, goal_unit), source_status=status, source_page=number,
                        source_table=ti, source_row=ri, recommendation_page=goal_page,
                        report_format="메리츠" if meritz_table else "KB",
                        **({"kb_breakdown": breakdown} if breakdown else {})))
        if not summary:
            for number in compact_pages:
                summary.extend(_compact_meritz_cards(pdf.pages[number-1], number))
    for item in summary:
        matches = goals.get(compact(item["source_coverage_name"]), [])
        if item["report_format"] == "KB" and matches and len({(v, s) for _, v, s, _ in matches}) == 1:
            goal, value, status, page = matches[0]
            item.update(recommended_amount_text=goal, recommended_amount=value,
                        source_status=status, recommendation_page=page)
            candidates = diagnoses.get(compact(item["source_coverage_name"]), [])
            if candidates and all(candidates):
                first = candidates[0]
                if (all((d["current"], d["difference"]) == (first["current"], first["difference"]) for d in candidates)
                        and item["amount"] in (None, first["current"])):
                    item["kb_diagnosis"] = first
    return summary


def preview_row(item: dict) -> dict:
    amount, goal = item["amount"], item["recommended_amount"]
    diagnosis = item.get("kb_diagnosis")
    display = item["amount_text"] or None
    if diagnosis and amount is None:
        amount = diagnosis["current"]
        display = f"{amount:,}원"
    known = amount is not None and item["amount_status"] in ("known", "explicit_zero")
    known = known or bool(diagnosis)
    status = item["source_status"] if known else "확인필요"
    return {**item, "name": item["source_coverage_name"], "current": display,
            "recommended": item["recommended_amount_text"], "current_amount": amount,
            "status": status or "확인필요", "pct": round(100 * amount / goal) if known and goal else None,
            "shortage_amount": max(goal - amount, 0) if known and goal is not None else None}
