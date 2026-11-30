from types import SimpleNamespace

from test_coverage_analysis_api import client


def test_compact_meritz_missing_left_card_does_not_shift_neighbours():
    from database.report_summary import _compact_meritz_cards

    def word(text, x, y):
        return {"text": text, "x0": x, "top": y}

    words = [
        word("질병사망", 20, 10), word("미가입", 60, 10), word("0%", 90, 10),
        word("일반암", 210, 10), word("진단비", 248, 10), word("부족", 280, 10), word("50%", 310, 10),
        word("보장", 210, 30), word("500만원", 245, 30), word("권장금액", 280, 30), word("1,000만원", 335, 30),
    ]
    rows = _compact_meritz_cards(SimpleNamespace(width=440, extract_words=lambda: words), 2)
    assert [(r["source_coverage_name"], r["amount"], r["recommended_amount"], r["source_page"]) for r in rows] == [
        ("일반암 진단비", 5_000_000, 10_000_000, 2)
    ]


def test_unconfirmed_shortage_and_reviewed_zero(client, monkeypatch):
    from database import coverage

    monkeypatch.setattr(coverage, "rag_search", lambda *args, **kwargs: {"hits": []})
    cid = client.post("/customers", json={"name": "합성검수"}).json()["id"]
    path = f"/customers/{cid}/coverage-analysis"
    payload = {"force": True, "source_hash": "coverage-local-fixture", "observed_summary": [{
        "coverage_name": "질병사망", "amount_text": "-", "amount_status": "unknown_dash",
        "source_status": "미가입", "source_page": 3, "recommended_amount": 100_000_000,
    }]}

    def read():
        response = client.get(path, params={"audience": "internal", "include_sufficient": True})
        assert response.status_code == 200
        return next(i for g in response.json()["categories"] for i in g["items"] if i["coverage_name"] == "질병사망")

    assert client.post(path + "/recalculate", json=payload).status_code == 200
    row = read()
    assert (row["gap_amount"], row["coverage_ratio"], row["status"]) == (None, None, "확인필요")
    item_path = path + "/" + row["id"]
    assert client.patch(item_path, json={"internal_memo": "금액 재확인"}).status_code == 200
    assert read()["gap_amount"] is None
    assert client.patch(item_path, json={"current_amount": 0}).status_code == 200
    assert client.post(path + "/recalculate", json=payload).status_code == 200
    row = read()
    assert (row["amount_status"], row["gap_amount"], row["status"]) == ("explicit_zero", 100_000_000, "미가입")
