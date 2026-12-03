"""
AI 문의 (자연어 CRM 질의) 테스트.

LLM 호출(assistant._call_llm)은 전부 목으로 대체한다 — 느리고 비결정적이라.
컨텍스트 조립·집계·이름 매핑·폴백만 결정적으로 검증한다.
"""
import base64
import json
import re

import pytest

pytest.importorskip("httpx")

_TEST_KEY_B64 = base64.b64encode(b"0" * 32).decode("ascii")


@pytest.fixture
def client(tmp_path, monkeypatch):
    from database import crypto

    monkeypatch.setenv("CUSTOMER_DB_PATH", str(tmp_path / "c.sqlite3"))
    monkeypatch.setenv("CUSTOMER_DB_KEY_B64", _TEST_KEY_B64)
    crypto.reset_cache()
    from fastapi.testclient import TestClient
    import main

    yield TestClient(main.app)
    crypto.reset_cache()


def _conn():
    from database.db import connect, init_schema

    conn = connect()
    init_schema(conn)
    return conn


def _seed_customer(client, **kw):
    body = {"name": "홍길동", **kw}
    r = client.post("/customers", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _seed_policy(client, cid, **kw):
    r = client.post(f"/customers/{cid}/policies", json=kw)
    assert r.status_code == 201, r.text
    return r.json()


# ---------- 컨텍스트 조립 ----------

def test_build_context_excludes_rrn(client):
    from database import assistant

    c = _seed_customer(
        client,
        name="이영희",
        address="서울시 강남구 테헤란로 123",
        memo="콜드콜에서 만남, 암보험 관심",
        birth_date="1990-01-01",
    )
    # rrn 은 별도 PATCH (본 payload 와 분리 — 422 회귀 방지 원칙)
    assert client.patch(
        f"/customers/{c['id']}", json={"rrn": "900101-1234567"}
    ).status_code == 200

    conn = _conn()
    try:
        ctx = assistant.build_context(conn)
    finally:
        conn.close()

    # 주민번호(원문·13자리)는 컨텍스트 어디에도 없어야 한다
    assert "900101-1234567" not in ctx
    assert "9001011234567" not in ctx
    assert "1234567" not in ctx
    assert re.search(r"\d{6}[-\s]?\d{7}", ctx) is None
    # 주소·메모는 들어간다
    assert "서울시 강남구 테헤란로 123" in ctx
    assert "콜드콜에서 만남" in ctx


def test_aggregate_premium_sum_divides_yearly(client):
    from database import assistant

    c = _seed_customer(client, name="최유진")
    _seed_policy(client, c["id"], insurer="한화생명", product_name="월납상품",
                 premium=45000, payment_cycle="MONTHLY", status="ACTIVE")
    _seed_policy(client, c["id"], insurer="삼성화재", product_name="연납상품",
                 premium=120000, payment_cycle="YEARLY", status="ACTIVE")
    _seed_policy(client, c["id"], insurer="교보생명", product_name="일시납상품",
                 premium=5000000, payment_cycle="일시납", status="ACTIVE")
    _seed_policy(client, c["id"], insurer="현대해상", product_name="실효상품",
                 premium=99999, payment_cycle="MONTHLY", status="LAPSED")

    conn = _conn()
    try:
        hints = assistant._aggregate_hints(conn)
    finally:
        conn.close()

    # 45,000 + 120,000/12(=10,000) = 55,000 (일시납·비활성 제외)
    assert "55,000원" in hints
    assert "5,000,000" not in hints
    assert "5,055,000" not in hints


# ---------- answer() ----------

def _mock_llm(monkeypatch, payload, capture=None):
    from database import assistant

    def fake(prompt, model):
        if capture is not None:
            capture.append(prompt)
        return payload

    monkeypatch.setattr(assistant, "_call_llm", fake)


def test_answer_maps_used_customers(client, monkeypatch):
    seeded = _seed_customer(client, name="이영희")
    _mock_llm(monkeypatch, {
        "answer": "이영희 고객의 월 보험료는 45,000원입니다.",
        "used_customer_names": ["이영희"],
        "grounded": True,
        "no_data": False,
    })
    r = client.post("/assistant/ask", json={"question": "이영희 보험료 얼마 내?"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["used_customers"][0]["name"] == "이영희"
    assert body["used_customers"][0]["id"] == seeded["id"]
    assert body["no_data"] is False
    assert body["grounded"] is True
    assert body["data_scope"] == "filtered"


def test_named_customer_rejects_wrong_llm_used_customer(client, monkeypatch):
    seeded = _seed_customer(client, name="고영임")
    _seed_customer(client, name="정병용")
    _mock_llm(monkeypatch, {
        "answer": "확인했습니다.",
        "used_customer_names": ["정병용"],
        "grounded": True,
        "no_data": False,
    })

    r = client.post("/assistant/ask", json={"question": "고영임님"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["used_customers"] == [{"id": seeded["id"], "name": "고영임"}]


def test_named_coverage_analysis_uses_only_requested_customer(client, monkeypatch):
    c = _seed_customer(client, name="고영임")
    _seed_customer(client, name="정병용")
    client.post(f"/customers/{c['id']}/consultations", json={
        "title": "보장분석",
        "coverage_json": json.dumps([
            {"name": "암진단비", "status": "부족", "current": "1,000만원", "recommended": "5,000만원"},
        ]),
    })
    captured: list[str] = []
    _mock_llm(monkeypatch, {
        "answer": "정병용 데이터입니다.",
        "used_customer_names": ["정병용"],
        "grounded": True,
        "no_data": False,
    }, capture=captured)

    r = client.post("/assistant/ask", json={"question": "고영임님 보장분석"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert captured == []
    assert body["routing_type"] == "db_direct"
    assert body["used_customers"] == [{"id": c["id"], "name": "고영임"}]
    assert "고영임" in body["answer"]
    assert "정병용" not in body["answer"]


def test_answer_no_data_clears_customers(client, monkeypatch):
    _seed_customer(client, name="이영희")
    _mock_llm(monkeypatch, {
        "answer": "해당 정보를 찾지 못했습니다.",
        "used_customer_names": ["이영희"],
        "grounded": False,
        "no_data": True,
    })
    r = client.post("/assistant/ask", json={"question": "김에이비씨 보험료?"})
    assert r.status_code == 200
    body = r.json()
    assert body["no_data"] is True
    assert body["used_customers"] == []


def test_answer_nonjson_fallback(client, monkeypatch):
    _seed_customer(client, name="이영희")
    _mock_llm(monkeypatch, {})  # JSON 파싱 실패 시뮬
    r = client.post("/assistant/ask", json={"question": "아무거나"})
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == "답변을 생성하지 못했습니다."
    assert body["used_customers"] == []
    assert body["grounded"] is False
    assert body["no_data"] is False


def test_history_included_in_prompt(client, monkeypatch):
    _seed_customer(client, name="이영희")
    captured: list[str] = []
    _mock_llm(
        monkeypatch,
        {"answer": "네.", "used_customer_names": [], "grounded": True, "no_data": False},
        capture=captured,
    )
    r = client.post("/assistant/ask", json={
        "question": "그럼 만기는?",
        "history": [
            {"role": "user", "content": "이전질문XYZ"},
            {"role": "assistant", "content": "이전답변ABC"},
        ],
    })
    assert r.status_code == 200
    assert len(captured) == 1
    prompt = captured[0]
    assert "[이전 대화]" in prompt
    assert "사용자: 이전질문XYZ" in prompt
    assert "AI: 이전답변ABC" in prompt


def test_answer_filters_named_customer_and_keeps_roster(client, monkeypatch):
    _seed_customer(client, name="김철수")
    _seed_customer(client, name="박영희")
    captured: list[str] = []
    _mock_llm(monkeypatch, {"answer": "네.", "used_customer_names": [],
              "grounded": True, "no_data": False}, capture=captured)
    body = client.post("/assistant/ask", json={"question": "김철수 연락처 알려줘"}).json()
    customer_block = captured[0].split("[고객 데이터]\n", 1)[1].split("[전체 고객 명단]", 1)[0]
    assert "■ 김철수" in customer_block
    assert "■ 박영희" not in customer_block
    assert "[전체 고객 명단]" in captured[0]
    assert body["data_scope"] == "filtered"


@pytest.mark.parametrize("question", ["김철수 계약 목록", "김철수 총 보험료"])
def test_exact_name_overrides_broad_wording(client, monkeypatch, question):
    _seed_customer(client, name="김철수")
    _seed_customer(client, name="박영희")
    captured: list[str] = []
    _mock_llm(monkeypatch, {"answer": "네.", "used_customer_names": [],
              "grounded": True, "no_data": False}, capture=captured)
    body = client.post("/assistant/ask", json={"question": question}).json()
    assert captured == []
    assert body["routing_type"] == "db_direct"
    assert body["used_customers"][0]["name"] == "김철수"
    assert body["data_scope"] == "filtered"


def test_global_question_keeps_all_customers(client, monkeypatch):
    _seed_customer(client, name="김철수")
    _seed_customer(client, name="박영희")
    captured: list[str] = []
    _mock_llm(monkeypatch, {"answer": "2명입니다.", "used_customer_names": [],
              "grounded": True, "no_data": False}, capture=captured)
    body = client.post("/assistant/ask", json={"question": "전체 고객 몇 명"}).json()
    assert "■ 김철수" in captured[0] and "■ 박영희" in captured[0]
    assert body["data_scope"] == "all"


def test_exact_full_name_precedes_suffix_match(client, monkeypatch):
    _seed_customer(client, name="김철수")
    _seed_customer(client, name="이철수")
    captured: list[str] = []
    _mock_llm(monkeypatch, {"answer": "네.", "used_customer_names": [],
              "grounded": True, "no_data": False}, capture=captured)
    body = client.post("/assistant/ask", json={"question": "김철수 보험료"}).json()
    assert captured == []
    assert body["routing_type"] == "db_direct"
    assert body["used_customers"][0]["name"] == "김철수"
    assert body["data_scope"] == "filtered"


def test_suffix_match_used_only_without_exact_name(client, monkeypatch):
    _seed_customer(client, name="김철수")
    _seed_customer(client, name="이철수")
    captured: list[str] = []
    _mock_llm(monkeypatch, {"answer": "네.", "used_customer_names": [],
              "grounded": True, "no_data": False}, capture=captured)
    body = client.post("/assistant/ask", json={"question": "철수 계약"}).json()
    customer_block = captured[0].split("[고객 데이터]\n", 1)[1].split("[전체 고객 명단]", 1)[0]
    assert "■ 김철수" in customer_block and "■ 이철수" in customer_block
    assert body["data_scope"] == "filtered"


def test_answer_uses_customer_named_in_history(client, monkeypatch):
    _seed_customer(client, name="김철수")
    _seed_customer(client, name="박영희")
    captured: list[str] = []
    _mock_llm(monkeypatch, {"answer": "네.", "used_customer_names": [],
              "grounded": True, "no_data": False}, capture=captured)
    client.post("/assistant/ask", json={
        "question": "그 고객 만기는?",
        "history": [{"role": "user", "content": "김철수 보험 알려줘"}],
    })
    assert captured == []


def test_answer_filters_to_own_policies_when_asked(client, monkeypatch):
    c = _seed_customer(client, name="최유진")
    _seed_policy(client, c["id"], insurer="한화생명", product_name="내가판매한상품",
                 premium=45000, is_own=True)
    _seed_policy(client, c["id"], insurer="삼성화재", product_name="타사이관상품",
                 premium=30000, is_own=False)

    captured: list[str] = []
    _mock_llm(
        monkeypatch,
        {"answer": "내가판매한상품 하나입니다.", "used_customer_names": ["최유진"],
         "grounded": True, "no_data": False},
        capture=captured,
    )
    r = client.post("/assistant/ask", json={"question": "최유진 내가 가입시킨거 뭐야"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["own_only"] is True

    assert captured == []
    # DB 직접 응답에서도 내 계약 필터가 적용되어야 한다.
    assert "내가판매한상품" in body["answer"]
    assert "타사이관상품" not in body["answer"]


def test_own_regex_does_not_falsely_trigger_on_third_person_direct(monkeypatch):
    """'고객이 직접 가입한' 처럼 1인칭이 아닌 '직접' 은 내 계약 필터를 켜면 안 된다."""
    from database.assistant import _is_own_only_question

    assert _is_own_only_question("최유진 내가 가입시킨거 뭐야") is True
    assert _is_own_only_question("제가 직접 가입시킨 계약만 보여줘") is True
    assert _is_own_only_question("내가 판매한 상품 목록") is True
    assert _is_own_only_question("최유진이 직접 가입한 보험 뭐야") is False
    assert _is_own_only_question("고객이 직접 가입한 계약 알려줘") is False
    assert _is_own_only_question("최유진 보험료 얼마 내?") is False


def test_classify_question_routes_by_question_type():
    from database.assistant import _classify_question

    assert _classify_question("홍길동 보험료 얼마야?") == "db_direct"
    assert _classify_question("암보험 약관 면책 조건 알려줘") == "rag"
    assert _classify_question("이 상담 내용 요약해줘") == "summarize"
    assert _classify_question("다음 상담 전략 추천해줘") == "local_llm"


def test_classify_question_routes_flexible_db_keywords():
    from database.assistant import _classify_question

    cases = [
        "나상원 암 보장 얼마나 있어?",
        "나상원 뇌혈관질환 진단비 얼마?",
        "나상원 어떤 보험 가입했어?",
        "나상원 월 보험료 얼마야?",
        "나상원 심장 관련 보장 있나?",
    ]
    for question in cases:
        assert _classify_question(question) == "db_direct"

    # RAG 키워드는 DB 키워드보다 우선한다.
    assert _classify_question("나상원 암 보장내용 약관 알려줘") == "rag"
    # 고객 지정 없는 보험 일반 질문은 DB 직접 조회로 보내지 않는다.
    assert _classify_question("암보험이란?") != "db_direct"
    assert _classify_question("보험료는 얼마인가요?") == "local_llm"


def test_summarize_question_uses_light_model(client, monkeypatch):
    _seed_customer(client, name="합성고객")
    captured: list[tuple[str, str]] = []

    def fake(prompt, model):
        captured.append((prompt, model))
        return {"answer": "요약했습니다.", "used_customer_names": [], "grounded": True, "no_data": False}

    from database import assistant
    monkeypatch.setattr(assistant, "_call_llm", fake)
    monkeypatch.setattr(assistant, "_resolve_assistant_model", lambda *args, **kwargs: "synthetic-light-model")

    body = client.post("/assistant/ask", json={"question": "최근 상담 내용 요약해줘"}).json()
    assert body["routing_type"] == "summarize"
    assert body["model"] == "synthetic-light-model"
    assert captured[0][1] == "synthetic-light-model"


def test_rag_question_routes_to_rag_answer(client, monkeypatch):
    from database import assistant

    def fake_rag(question):
        return {
            "question": question,
            "answer": "약관 답변입니다.",
            "model": "qwen2.5:14b",
            "grounded": True,
            "abstained": False,
            "sources": [],
        }

    monkeypatch.setattr(assistant, "_rag_answer", fake_rag)
    body = client.post("/assistant/ask", json={"question": "이 약관의 가입조건 설명해줘"}).json()
    assert body["routing_type"] == "rag"
    assert body["model"] == "qwen2.5:14b"
    assert body["data_scope"] == "rag"
    assert body["answer"] == "약관 답변입니다."


def test_normal_question_keeps_all_policies_with_markers(client, monkeypatch):
    c = _seed_customer(client, name="최유진")
    _seed_policy(client, c["id"], insurer="한화생명", product_name="내가판매한상품", is_own=True)
    _seed_policy(client, c["id"], insurer="삼성화재", product_name="타사이관상품", is_own=False)

    captured: list[str] = []
    _mock_llm(
        monkeypatch,
        {"answer": "두 건입니다.", "used_customer_names": ["최유진"],
         "grounded": True, "no_data": False},
        capture=captured,
    )
    r = client.post("/assistant/ask", json={"question": "최유진 보험 뭐 있어?"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["own_only"] is False

    assert captured == []
    assert body["routing_type"] == "db_direct"
    assert "내가판매한상품" in body["answer"] and "타사이관상품" in body["answer"]


def test_assistant_context_shows_policyholder(client, monkeypatch):
    """계약자 ≠ 피보험자 계약: 계약 라인에 '계약자: X' + 역질문용 요약 라인이 들어간다."""
    c = _seed_customer(client, name="안우성")
    _seed_policy(
        client, c["id"],
        insurer="NH농협생명", product_name="NH올원더풀간병안심요양보험",
        policyholder_name="손유진",
    )

    captured: list[str] = []
    _mock_llm(
        monkeypatch,
        {"answer": "네.", "used_customer_names": [], "grounded": True, "no_data": False},
        capture=captured,
    )
    r = client.post("/assistant/ask", json={"question": "손유진이 계약자인 계약 뭐야"})
    assert r.status_code == 200, r.text
    prompt = captured[0]
    assert "계약자: 손유진" in prompt
    assert "계약자 손유진 → 피보험자 안우성" in prompt


def test_assistant_ask_response_shape(client, monkeypatch):
    _mock_llm(monkeypatch, {
        "answer": "등록된 고객이 없습니다.",
        "used_customer_names": [],
        "grounded": True,
        "no_data": False,
    })
    body = client.post("/assistant/ask", json={"question": "고객 몇 명?"}).json()
    assert set(body) >= {
        "answer", "used_customers", "data_scope", "model", "no_data", "grounded"
    }
    assert isinstance(body["answer"], str)
    assert isinstance(body["used_customers"], list)
    assert isinstance(body["no_data"], bool)
    assert isinstance(body["grounded"], bool)


def test_assistant_ask_empty_question_422(client):
    assert client.post("/assistant/ask", json={"question": ""}).status_code == 422


def test_assistant_ask_blank_question_422(client):
    assert client.post("/assistant/ask", json={"question": "   "}).status_code == 422


def test_customer_db_coverage_question_skips_llm(client, monkeypatch):
    """고객 상세 DB 질문은 qwen 호출 없이 coverage_json으로 즉시 답한다."""
    from database import assistant

    c = _seed_customer(client, name="나상원")
    _seed_policy(
        client,
        c["id"],
        insurer="테스트생명",
        product_name="건강보험",
        premium=50000,
        payment_cycle="MONTHLY",
        status="ACTIVE",
    )
    r = client.post(f"/customers/{c['id']}/consultations", json={
        "title": "보장분석",
        "coverage_json": json.dumps([
            {"name": "뇌진단비", "status": "충분", "current": "3,000만원", "recommended": "2,000만원"},
            {"name": "암진단비", "status": "부족", "current": "1,000만원"},
        ], ensure_ascii=False),
    })
    assert r.status_code == 201, r.text

    def fail_llm(prompt, model):  # pragma: no cover - 호출되면 테스트 실패
        raise AssertionError("LLM must not be called for DB coverage questions")

    monkeypatch.setattr(assistant, "_call_llm", fail_llm)
    r = client.post("/assistant/ask", json={
        "question": "나상원 뇌진단비 얼마있어?",
        "customer_id": c["id"],
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model"] == "db_direct"
    assert body["grounded"] is True
    assert "뇌진단비" in body["answer"]
    assert "3,000만원" in body["answer"]


def test_customer_db_premium_question_skips_llm(client, monkeypatch):
    from database import assistant

    c = _seed_customer(client, name="나상원")
    _seed_policy(client, c["id"], premium=60000, payment_cycle="MONTHLY", status="ACTIVE")
    _seed_policy(client, c["id"], premium=120000, payment_cycle="YEARLY", status="ACTIVE")
    _seed_policy(client, c["id"], premium=99999, payment_cycle="MONTHLY", status="LAPSED")

    monkeypatch.setattr(
        assistant,
        "_call_llm",
        lambda prompt, model: (_ for _ in ()).throw(AssertionError("LLM must not be called")),
    )
    r = client.post("/assistant/ask", json={
        "question": "나상원 보험료",
        "customer_id": c["id"],
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model"] == "db_direct"
    assert "70,000원" in body["answer"]


def test_qualified_contract_facts_and_model_free_total(client, monkeypatch):
    from database import assistant
    monkeypatch.setattr(assistant, "_resolve_assistant_model", lambda *a, **kw: pytest.fail("numeric lookup used Ollama"))
    cid = _seed_customer(client, name="한가람")["id"]
    for name, status, document, amount, cycle, end in [
        ("푸른건강", "ACTIVE", "CONFIRMED", 42000, "MONTHLY", "2031-06-30"),
        ("보라안심", "ACTIVE", "CONFIRMED", 216000, "YEARLY", "2034-09-30"),
        ("옛계약", "LAPSED", "CONFIRMED", 99000, "MONTHLY", "2029-01-01"),
        ("새제안", "ACTIVE", "PROPOSED", 88000, "MONTHLY", "2028-01-01"),
    ]:
        _seed_policy(client, cid, product_name=name, status=status, document_status=document,
                     premium=amount, payment_cycle=cycle, end_date=end)
    def ask(q):
        return client.post("/assistant/ask", json={"question":q, "customer_id":cid}).json()["answer"]
    assert "2건" in ask("지금 유지 중인 계약만 몇 건이야?")
    assert "2034-09-30" in ask("보라안심 만기일은?")
    assert "2031" not in ask("없는상품 만기는?")
    assert "2028" not in ask("새제안 만기는?")
    mixed = ask("월 보험료와 가장 빠른 만기를 같이 알려줘")
    assert "60,000원" in mixed and "2031-06-30" in mixed
    total = client.post("/assistant/ask", json={"question":"월 보험료 다 합치면 얼마야?"}).json()
    assert total["route"] == "db_direct" and "60,000원" in total["answer"]


def test_same_name_confirmation_applies_to_every_route(client):
    first = _seed_customer(client, name="서다온", birth_date="1971-02-10")
    second = _seed_customer(client, name="서다온", birth_date="1992-09-30")
    for c, amount in [(first, 9000), (second, 19000)]:
        _seed_policy(client, c["id"], premium=amount, payment_cycle="MONTHLY")
    for question in ["서다온 보험료 얼마야?", "서다온 상담 요약", "서다온 약관상 면책은?"]:
        reply = client.post("/assistant/ask", json={"question": question}).json()
        assert {c["id"] for c in reply["customer_choices"]} == {first["id"], second["id"]}
        assert "누구" in reply["answer"] and "원" not in reply["answer"]
    chosen = client.post("/assistant/ask", json={"question":"서다온 보험료", "customer_id":second["id"]}).json()
    assert "19,000원" in chosen["answer"] and [c["id"] for c in chosen["used_customers"]] == [second["id"]]


@pytest.mark.parametrize(("current","goal","expected"), [
    ("2,000만원", "5,000만원", "30,000,000원"), ("1억", "3천만원", "부족액 0원"),
    ("-", "5천만원", "계산할 수 없습니다"), ("0원", "3천만원", "30,000,000원"),
    ("100만원", None, "계산할 수 없습니다"),
])
def test_shortfall_uses_known_won_and_the_named_rider(current, goal, expected):
    from database.assistant_facts import shortfall_answer
    rows = [{"name":"암진단비","current":current,"recommended":goal},
            {"name":"유사암진단비","current":"5만원","recommended":"10만원"}]
    reply = shortfall_answer("암진단비 부족액 얼마야?", "가상", rows)
    assert expected in reply and "유사암" not in reply


def test_explicit_unknown_customer_does_not_reuse_previous_customer(client):
    person = _seed_customer(client, name="한가람")
    _seed_policy(client, person["id"], premium=42000)
    response = client.post("/assistant/ask", json={"question": "문해솔 고객의 월 보험료는?",
        "history":[{"role":"user","content":"한가람 고객의 월 보험료는?"}]}).json()
    assert response["no_data"] and not response["used_customers"] and "42,000" not in response["answer"]


def test_consultation_answers_each_requested_scope(client):
    person = _seed_customer(client, name="한가람")
    _seed_policy(client, person["id"], product_name="푸른건강", premium=45000, status="ACTIVE")
    _seed_policy(client, person["id"], product_name="노을건강", premium=145000, status="ACTIVE")
    rows = [{"name": "일반암 진단비", "current": "1,500만원", "recommended": "4,000만원"},
            {"name": "유사암 진단비", "current": "0원", "recommended": "500만원"}]
    client.post(f"/customers/{person['id']}/consultations", json={
        "title": "보장분석", "coverage_json": json.dumps(rows, ensure_ascii=False)}).raise_for_status()

    def ask(question):
        result = client.post("/assistant/ask", json={"customer_id": person["id"], "question": question})
        result.raise_for_status()
        return result.json()["answer"]

    reversed_order = ask("일반암 진단비 부족액과 유지 중인 계약 건수를 알려줘.")
    assert "2건" in reversed_order and "부족액 25,000,000원" in reversed_order
    multiple = ask("유지 중인 계약 건수와 월 보험료, 일반암과 유사암의 가입금액을 함께 보여줘.")
    assert all(s in multiple for s in ("2건", "190,000원", "가입금액 15,000,000원", "가입금액 0원"))
    paid = ask("한 달에 보험료 얼마 내고, 일반암은 얼마나 보장돼?")
    assert all(s in paid for s in ("월납 환산", "190,000원", "실제 출금액은 납입 내역", "가입금액 15,000,000원"))
    scoped = ask("푸른건강의 월 보험료와 고객 전체의 일반암 진단비 부족액을 같이 알려줘.")
    assert "45,000원" in scoped and "25,000,000원" in scoped and "190,000원" not in scoped
    restricted = ask("푸른건강의 월 보험료와 이 상품의 일반암 부족액을 알려줘.")
    assert "45,000원" in restricted and "계산할 수 없습니다" in restricted and "25,000,000원" not in restricted
