from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from database import report_summary
from database.assistant_facts import shortfall_answer
from database.coverage import _normalize_observed_summary
from test_coverage_analysis_api import client


def test_preview_uses_verified_diagnosis_and_preserves_summary_dash(monkeypatch):
    row = observed(monkeypatch, ["암", "고액암", "1,000만", "0", "-1,000만", "미가입"])
    preview = report_summary.preview_row(row)
    assert (preview["current"], preview["amount_text"], preview["current_amount"],
            preview["shortage_amount"], preview["status"]) == ("0원", "-", 0, 10_000_000, "미가입")
    unknown = report_summary.preview_row({**row, "kb_diagnosis": None})
    assert unknown["current_amount"] is None and unknown["shortage_amount"] is None


def test_breakdown_requires_identified_columns_and_matching_sum(monkeypatch):
    header = ["분류", "기준담보", "합계", "생명보험", "손해보험", "KB손해보험", "공제/체신"]
    values = ["암", "일반암", "1억", "4,000만", "3,000만", "3,000만", "-"]
    table = [header, values]
    page = SimpleNamespace(extract_tables=lambda: [table])
    monkeypatch.setattr(report_summary.pdfplumber, "open", lambda _: nullcontext(SimpleNamespace(pages=[page])))
    def read():
        return _normalize_observed_summary(report_summary.read_report_summary("synthetic.pdf", [(1,"전체 보장 현황 기준담보")]))[0]
    assert read()["kb_breakdown"] == {"생명보험":40_000_000, "손해보험":30_000_000, "KB손해보험":30_000_000}
    values[2] = "2억"
    assert "kb_breakdown" not in read()
    values[2] = "1억"
    header[3] = "기타"
    assert "kb_breakdown" not in read()


def test_motor_rows_group_only_within_same_contract_period():
    from database.router import _coverage_document_policies
    row = {"standard_name_raw": "자동차보험", "insurer": "가상", "product_name": "자동차",
           "start_date": "2026-09-09", "end_date": "2027-09-09"}
    later = {**row, "start_date": "2026-09-29", "end_date": "2027-09-29"}
    policies, _ = _coverage_document_policies([row, dict(row), later], "", [{"product_name": "보유 계약"}])
    assert [(p["start_date"], p["end_date"]) for p in policies if p.get("identity_review_required")] == [
        ("2026-09-09", "2027-09-09"), ("2026-09-29", "2027-09-29")]


def observed(monkeypatch, diagnosis, *, extra=(), current="-", title="전체 담보 진단 현황"):
    summary = [["암", "고액암", current, "-", "-", "-", "-"]]
    pages = [SimpleNamespace(extract_tables=lambda: [summary]),
             SimpleNamespace(extract_tables=lambda: [[diagnosis, *extra]])]
    monkeypatch.setattr(report_summary.pdfplumber, "open", lambda _: nullcontext(SimpleNamespace(pages=pages)))
    rows = report_summary.read_report_summary("synthetic.pdf", [(1, "전체 보장 현황 기준담보"), (2, title)])
    return _normalize_observed_summary(rows)[0]


def answer(row, basis="보험사 원본"):
    row = {**row, "name": row["source_coverage_name"], "basis": basis, "current_amount": row["amount"]}
    return shortfall_answer("고액암 부족액은?", "가상", [row])


@pytest.mark.parametrize(("current", "difference", "status", "gap"), [
    ("0", "-5,000만", "미가입", "50,000,000"), ("0원", "−5,000만", "미가입", "50,000,000"),
    ("2,000만", "– 3,000만", "부족", "30,000,000"), ("5,000만", "0", "적정", "0"),
    ("7,000만", "+2,000만", "충분", "0"),
])
def test_printed_difference_and_summary_dash(monkeypatch, current, difference, status, gap):
    row = observed(monkeypatch, ["암", "고액암", "5,000만", current, difference, status])
    assert row["amount"] is None and row["amount_text"] == "-"
    reply = answer(row)
    assert f"진단표 기준 부족액 {gap}원" in reply and "진단 2쪽" in reply and "요약표 가입금액 -" in reply
    assert "진단표 기준 부족액" not in answer(row, "모아둠 기준")


@pytest.mark.parametrize("diagnosis", [
    ["암", "고액암", "5,000만", "0", "-", "미가입"],
    ["암", "고액암", "5,000만", "0", "5,000만", "미가입"],
    ["암", "고액암", "5,000만", "0", "+5,000만", "미가입"],
    ["암", "고액암", "5,000만", "0", "-3,000만", "미가입"],
    ["암", "고액암", "5,000만", "0", "-5,000만", "충분"],
    ["암", "고액암", "5,000만", "0", "미가입", "0", "0", "0"],
    ["암", "일반암", "5,000만", "0", "-5,000만", "미가입"],
])
def test_unknown_breakdown_or_another_rider_cannot_supply_difference(monkeypatch, diagnosis):
    row = observed(monkeypatch, diagnosis)
    assert "kb_diagnosis" not in row and "계산할 수 없습니다" in answer(row)


def test_conflicting_printed_rows_and_summary_are_not_merged(monkeypatch):
    first = ["암", "고액암", "5,000만", "100만", "-4,900만", "부족"]
    second = ["암", "고액암", "5,000만", "200만", "-4,800만", "부족"]
    for row in (observed(monkeypatch, first, extra=[second]), observed(monkeypatch, first, current="300만"),
                observed(monkeypatch, first, title="회사별 담보진단")):
        assert "kb_diagnosis" not in row


def test_saved_report_answers_the_combined_question(client, monkeypatch):
    from database import coverage
    monkeypatch.setattr(coverage, "rag_search", lambda *args, **kwargs: {"hits": []})
    name = "한가람"
    cust = client.post("/customers", json={"name": name}).json()["id"]
    client.post(f"/customers/{cust}/policies", json={"status": "ACTIVE", "product_name": "가상상품"}).raise_for_status()
    row = observed(monkeypatch, ["암", "고액암", "5,000만", "0", "-5,000만", "미가입"])
    client.post(f"/customers/{cust}/coverage-analysis/recalculate", json={
        "observed_summary": [row], "source_hash": "synthetic-kb", "persist": True}).raise_for_status()
    response = client.post("/assistant/ask", json={"question": f"{name} 유지 중인 계약 건수와 고액암 부족액을 알려줘."})
    response.raise_for_status()
    reply = response.json()["answer"]
    assert "1건" in reply and "진단표 기준 부족액 50,000,000원" in reply and "진단 2쪽" in reply
