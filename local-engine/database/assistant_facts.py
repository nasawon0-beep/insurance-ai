"""Answer contract and shortfall questions using the customer's saved figures."""
import re

from .report_money import parse_amount, verified_kb_diagnosis


def _compact(value):
    return re.sub(r"[\s()·_-]+", "", str(value or "")).casefold()


_DIAGNOSIS_LABELS = {
    "일반암": {"일반암", "일반암진단비"},
    "유사암": {"유사암", "유사암진단비"},
    "고액암": {"고액암", "고액암진단비"},
    "뇌혈관": {"뇌혈관질환", "뇌혈관진단비", "뇌혈관질환진단비"},
}


def consultation_parts(question, policies):
    """Separate contract metrics from requested coverage, in either spoken order."""
    def intents(text):
        q = _compact(text)
        for p in policies:
            product = _compact(p.get("product_name"))
            if product:
                q = q.replace(product, "")
        contract = any(k in q for k in ("보험료", "월납", "만기", "만료", "몇건", "몇개", "건수", "계약수"))
        coverage = any(k in q for k in ("부족", "권장액", "권장금액", "가입금액", "보장금액", "보장액", "보장돼", "보장되", "진단비", "치료비", "수술비"))
        return contract, coverage

    if intents(question) != (True, True):
        return None
    for sep in re.finditer(r"[，,;]\s*|(?<=와)\s+|(?<=과)\s+|(?<=랑)\s+|(?<=고)\s+|(?<=및)\s+", question):
        left, right = question[:sep.start()], question[sep.end():]
        a, b = intents(left), intents(right)
        if a == (True, False) and b == (False, True):
            return left, right
        if b == (True, False) and a == (False, True):
            return right, left
    return None


def contract_scope_specified(question, policies):
    q = _compact(question)
    if any(k in q for k in ("이상품", "해당상품", "이계약", "해당계약", "내가가입시킨", "내계약")):
        return True
    return any(_compact(p.get(k)) and _compact(p[k]) in q
               for p in policies for k in ("product_name", "insurer"))


def contract_answer(question, customer_name, policies, *, monthly_premium, is_lump_sum, policy_line):
    q = _compact(question)
    premium = any(k in q for k in ("보험료", "월납", "납입금", "얼마내"))
    expiry = any(k in q for k in ("만기", "만료", "종료", "언제끝"))
    count = any(k in q for k in ("몇건", "몇개", "건수", "계약수", "개수"))
    active_only = any(k in q for k in ("유지", "유효", "정상계약", "현재가입", "지금가입", "살아있는", "납입중"))
    if not (premium or expiry or count and any(k in q for k in ("계약", "보험", "가입", "상품"))):
        return None
    # Match stored labels before filtering status, so a named proposal or lapsed
    # product cannot silently become another product's expiry or premium.
    names = {_compact(p.get("product_name")) for p in policies} - {""}
    named = {name for name in names if name in q}
    named = {name for name in named if not any(name != other and name in other for other in named)}
    insurers = {_compact(p.get("insurer")) for p in policies} - {""}
    insurer = {name for name in insurers if name in q}
    if expiry and not named and not insurer:
        # An unfamiliar product before '만기' needs clarification. Do not return
        # a plausible date for a different product.
        before = re.split(r"만기|만료|종료", question.replace(customer_name, ""), maxsplit=1)[0]
        generic = re.fullmatch(
            r"(?:(?:가장|제일|먼저|처음|빠른|가까운|다가오는|다음|예정|언제|고객님?|월보험료|보험료|유지중인?|"
            r"가입한|가입된|가입시킨|지금|현재|보험사별|상품별|계약별|전체|모든|계약|상품|보험|알려줘|"
            r"그분|그|내가|내|님|에서|중|의|이|가|은|는|와|과|및|,|\?))*", _compact(before))
        if not generic and policies:
            return "조회할 상품을 확인해 주세요. 등록된 상품명: " + ", ".join(dict.fromkeys(p["product_name"] for p in policies if p.get("product_name")))
    selected = [p for p in policies if (not named or _compact(p.get("product_name")) in named)
                and (not insurer or _compact(p.get("insurer")) in insurer)
                and p.get("document_status", "CONFIRMED") == "CONFIRMED"]
    active = [p for p in selected if p.get("status") == "ACTIVE"]
    if (named or insurer) and not selected:
        return f"{customer_name} 고객의 해당 상품에서 가입확정된 계약을 찾지 못했습니다."
    lines = []
    if count:
        counted = active if active_only else selected
        lines.append(f"{'유지 중인' if active_only else '가입확정된'} 계약은 {len(counted)}건입니다.")
    if premium:
        if any(p.get("premium") is None and not is_lump_sum(p.get("payment_cycle")) for p in active):
            lines.append("보험료가 미입력된 계약이 있어 전체 월납 환산액을 확인할 수 없습니다.")
        else:
            lines.append(f"유지 중인 계약의 월납 환산 보험료는 {sum(monthly_premium(p) for p in active):,}원입니다.")
        if any(k in q for k in ("얼마내", "얼마씩내", "실제납입", "실제출금", "자동이체", "통장에서", "빠져나")):
            lines.append("월납 환산액에는 납입이 끝난 유지 계약도 포함될 수 있습니다. 실제 출금액은 납입 내역에서 확인해 주세요.")
    if expiry:
        dated = active if active_only or not (named or insurer) else selected
        individual = bool(named or insurer) or any(k in q for k in ("각각", "상품별", "계약별", "모두", "전부", "목록"))
        if individual and dated:
            lines.extend(f"{p.get('product_name') or '상품명 미입력'} 만기: {p.get('end_date') or '미입력'}" for p in dated)
        else:
            dates = [p["end_date"] for p in dated if p.get("end_date")]
            if dates:
                first = min(dates)
                lines.append(f"등록된 만기 중 가장 빠른 날은 {first}입니다.")
                lines.extend(policy_line(p) for p in dated if p.get("end_date") == first)
            else:
                lines.append("해당 계약의 등록된 만기일을 찾지 못했습니다.")
    return f"{customer_name} 고객\n" + "\n".join(lines)


def shortfall_answer(question, customer_name, items, *, combined=False):
    q = _compact(question)
    gap_requested = any(word in q for word in ("부족", "모자", "차액", "더필요", "차이"))
    if not gap_requested and not combined:
        return None
    rest = q.replace(_compact(customer_name), "")
    exact = [r for r in items if _compact(r.get("name")) and _compact(r["name"]) in rest]
    matched = [r for r in exact if not any(_compact(r["name"]) != _compact(other["name"]) and
               _compact(r["name"]) in _compact(other["name"]) for other in exact)]
    for term, labels in _DIAGNOSIS_LABELS.items():
        if term not in rest:
            continue
        # Disease names alone denote diagnosis cover. A named surgery or treatment
        # benefit must not acquire the separate diagnosis row.
        if re.search(re.escape(term) + r"(?:질환)?(?:의)?(?:수술|치료|입원|통원|일당)", rest):
            continue
        for row in items:
            if _compact(row.get("name")) in labels and row not in matched:
                matched.append(row)
    specific = [key for key in ("일반암", "유사암", "고액암", "소액암", "재진단암", "전이암", "갑상선암", "뇌혈관", "뇌출혈", "뇌경색", "급성심근경색") if key in rest]
    if specific:
        matched = [r for r in matched if any(key in _compact(r["name"]) for key in specific)]
    if not matched and not specific and not any(word in rest for word in ("진단비", "치료비", "입원비", "수술비", "특약")):
        tokens = re.findall(r"[가-힣A-Za-z0-9]+", question.replace(customer_name, ""))
        matched = [r for r in items if any(
            token in _compact(r.get("name")) for token in ("암", "뇌", "심장", "치아", "골절", "입원", "수술")
            if any(t.startswith(token) for t in tokens))]
    if not matched and items and re.fullmatch(
        r"(?:님의?|고객님의?|고객의?|전체|모든|각|보장별|담보별|보장|담보|분석|항목|권장액|대비|부족한|부족액|부족금액|부족분|"
        r"보험사|원본|모아둠|기준|각각|목록|얼마|알려줘|보여줘|이야|야|는|은|이|가|을|를|[?.!])+", rest):
        matched = items
    if not matched:
        return f"{customer_name} 고객의 보장분석에서 해당 담보를 찾지 못했습니다. 확인할 담보명을 알려주세요."
    lines = []
    for row in matched:
        cur = _stored_won(row.get("current_amount", row.get("current")))
        goal = _stored_won(row.get("recommended_amount", row.get("recommended")))
        unknown = row.get("amount_status") not in (None, "", "known", "explicit_zero")
        if row.get("basis") == "모아둠 기준":
            unknown = row.get("gap_amount") is None
        basis = f" · {row['basis']}" if row.get("basis") else ""
        page = f" · 원본 {row['source_page']}쪽" if row.get("source_page") else ""
        goal_page = row.get("recommendation_page")
        if goal_page and goal_page != row.get("source_page"):
            page += f" · 권장·진단 {goal_page}쪽"
        diagnosis = None
        if row.get("basis") == "보험사 원본" and row.get("report_format") == "KB":
            diagnosis = verified_kb_diagnosis(row.get("kb_diagnosis"), goal, row.get("source_status"))
        if gap_requested and diagnosis and cur in (None, diagnosis["current"]):
            gap = max(0, -diagnosis["difference"])
            summary_note = f" · 요약표 가입금액 {row.get('amount_text') or '공란'}" if unknown or cur is None else ""
            if row.get("source_page"):
                summary_note += f" · 원본 {row['source_page']}쪽"
            lines.append(f"{row['name']}: 진단표 기준 부족액 {gap:,}원 (권장 {goal:,}원, 가입 {diagnosis['current']:,}원)"
                         f" · 원본 판정 {row['source_status']} · KB 권장·진단 {diagnosis['page']}쪽{summary_note}")
        elif gap_requested and (unknown or cur is None or goal is None):
            status = f" · 원본 판정 {row['source_status']}" if row.get("source_status") else ""
            if goal is not None and goal_page and goal_page != row.get("source_page"):
                status += f" · 진단표 권장액 {goal:,}원"
            lines.append(f"{row['name']}: 가입금액 또는 권장금액 확인이 필요해 부족액을 계산할 수 없습니다.{status}{basis}{page}")
        elif gap_requested:
            lines.append(f"{row['name']}: 부족액 {max(0, goal-cur):,}원 (권장 {goal:,}원, 가입 {cur:,}원){basis}{page}")
        else:
            current = "확인 필요" if unknown or cur is None else f"{cur:,}원"
            target = "확인 필요" if goal is None else f"{goal:,}원"
            lines.append(f"{row['name']}: 가입금액 {current} · 권장금액 {target}{basis}{page}")
    lines.extend(f"{term}: 보장분석에서 해당 담보를 찾지 못했습니다."
                 for term in specific if not any(term in _compact(r["name"]) for r in matched))
    return f"{customer_name} 고객의 보장분석 기준입니다.\n" + "\n".join(lines)


def _stored_won(value):
    return parse_amount(value, "원" if re.fullmatch(r"[\d,]+", str(value)) else None)
