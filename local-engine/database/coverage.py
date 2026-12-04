"""
CRM 보장분석.

13개 대분류 / 46개 세부 담보 단위로 권장금액, 가입금액, 부족금액,
우선순위와 RAG 근거를 계산하고 coverage_* 테이블에 저장한다.
기존 analyze(conn, customer_id, model=None) 호출은 유지하고 keyword-only 인자를 추가했다.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import re
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from rag import search as rag_search
from runtime_paths import coverage_log_dir

from . import repo
from .coverage_catalog import COVERAGE_CATALOG as EMBEDDED_COVERAGE_CATALOG

CATALOG_VERSION = "2026-09-25"
ANALYZER_VERSION = "2026-09-25"
MIN_SCORE_KEEP = 0.15
TOP_K_PER_SUBCOVERAGE = 3
_EXCLUDED_MVP_SUBCOVERAGES: set[str] = set()
logger = logging.getLogger(__name__)
ProgressCallback = Callable[[dict[str, Any]], None]


def _analysis_log_path(customer_id: str) -> Path:
    safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", str(customer_id or "unknown"))
    path = coverage_log_dir() / f"coverage_analysis_{safe_id}.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


_LOG_FIELD_ALLOWLIST = {
    "status",
    "current",
    "total",
    "elapsed_ms",
    "policy_count",
    "policy_coverage_count",
    "observed_summary_count",
    "doc_count",
    "item_count",
}


def _append_analysis_log(customer_id: str, event: str, **fields: Any) -> None:
    # Dedicated progress logs keep operational counters only. Customer/document/run
    # identifiers and free-form text stay out of both this file and the sidecar log.
    safe_fields = {key: value for key, value in fields.items() if key in _LOG_FIELD_ALLOWLIST}
    payload = {"ts": datetime.now().isoformat(timespec="milliseconds"), "event": event, **safe_fields}
    line = json.dumps(payload, ensure_ascii=False, default=str)
    try:
        with _analysis_log_path(customer_id).open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as exc:
        logger.warning(
            "coverage analysis log write failed: event=%s error=%s",
            event,
            type(exc).__name__,
        )
    logger.info("coverage_analysis event=%s", event)


def _emit_progress(
    customer_id: str,
    callback: ProgressCallback | None,
    step: str,
    message: str,
    *,
    status: str = "running",
    current: int | None = None,
    total: int | None = None,
    elapsed_ms: int | None = None,
    **fields: Any,
) -> None:
    payload: dict[str, Any] = {
        "customer_id": customer_id,
        "step": step,
        "message": message,
        "status": status,
        "current": current,
        "total": total,
        "elapsed_ms": elapsed_ms,
        **fields,
    }
    log_fields = {k: v for k, v in payload.items() if v is not None and k != "customer_id"}
    _append_analysis_log(customer_id, step, **log_fields)
    if callback:
        try:
            callback({k: v for k, v in payload.items() if v is not None})
        except Exception:
            logger.exception("coverage progress callback failed: customer_id=%s step=%s", customer_id, step)

_SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS coverage_catalog (
    id TEXT PRIMARY KEY,
    category_id TEXT NOT NULL,
    category_group TEXT NOT NULL,
    coverage_name TEXT NOT NULL,
    display_order INTEGER NOT NULL,
    recommended_amount INTEGER NOT NULL CHECK (recommended_amount >= 0),
    base_weight INTEGER NOT NULL CHECK (base_weight IN (40, 70, 100)),
    primary_query TEXT NOT NULL,
    keywords_json TEXT NOT NULL DEFAULT '[]',
    exclude_keywords_json TEXT NOT NULL DEFAULT '[]',
    distinction_rule TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (category_group, coverage_name)
);
CREATE TABLE IF NOT EXISTS coverage_analysis_runs (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'completed' CHECK (status IN ('queued','running','completed','failed')),
    mode TEXT NOT NULL DEFAULT 'full' CHECK (mode IN ('full','incremental','manual')),
    analyzer_version TEXT NOT NULL DEFAULT '2026-09-25',
    catalog_version TEXT NOT NULL DEFAULT '2026-09-25',
    rag_strategy_json TEXT NOT NULL DEFAULT '{}',
    profile_json TEXT NOT NULL DEFAULT '{}',
    summary_customer TEXT,
    summary_internal TEXT,
    error_message TEXT,
    started_at TEXT NOT NULL DEFAULT (datetime('now')),
    completed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS coverage_analysis (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES coverage_analysis_runs(id) ON DELETE CASCADE,
    customer_id TEXT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    catalog_id TEXT REFERENCES coverage_catalog(id) ON DELETE SET NULL,
    category_id TEXT NOT NULL,
    category_group TEXT NOT NULL,
    coverage_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('충분','부족','미가입','확인필요')),
    recommended_amount INTEGER NOT NULL CHECK (recommended_amount >= 0),
    current_amount INTEGER NOT NULL DEFAULT 0 CHECK (current_amount >= 0),
    amount_status TEXT NOT NULL DEFAULT 'known',
    source_kind TEXT NOT NULL DEFAULT 'calculated',
    observed_coverage_name TEXT,
    observed_current_amount INTEGER,
    observed_amount_text TEXT,
    observed_amount_status TEXT,
    observed_status TEXT,
    observed_source_page INTEGER,
    calculated_current_amount INTEGER NOT NULL DEFAULT 0,
    calculated_amount_status TEXT NOT NULL DEFAULT 'no_evidence',
    source_difference TEXT,
    gap_amount INTEGER NOT NULL DEFAULT 0 CHECK (gap_amount >= 0),
    coverage_ratio REAL NOT NULL DEFAULT 0 CHECK (coverage_ratio >= 0),
    gap_ratio REAL NOT NULL DEFAULT 0 CHECK (gap_ratio >= 0),
    priority_score INTEGER NOT NULL DEFAULT 0,
    priority TEXT NOT NULL CHECK (priority IN ('최우선','중요','선택','표시제외')),
    customer_display INTEGER NOT NULL DEFAULT 1 CHECK (customer_display IN (0, 1)),
    customer_summary TEXT,
    internal_memo TEXT,
    evidence_confidence TEXT NOT NULL DEFAULT 'none' CHECK (evidence_confidence IN ('high','medium','low','none','needs_review')),
    evidence_pages_json TEXT NOT NULL DEFAULT '[]',
    evidence_json TEXT NOT NULL DEFAULT '[]',
    matched_policy_ids_json TEXT NOT NULL DEFAULT '[]',
    matched_policy_coverage_ids_json TEXT NOT NULL DEFAULT '[]',
    manual_override INTEGER NOT NULL DEFAULT 0 CHECK (manual_override IN (0, 1)),
    override_reason TEXT,
    reviewed_by TEXT,
    reviewed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (run_id, category_group, coverage_name)
);
CREATE TABLE IF NOT EXISTS coverage_adjustment_factors (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES coverage_analysis_runs(id) ON DELETE CASCADE,
    coverage_id TEXT REFERENCES coverage_analysis(id) ON DELETE CASCADE,
    factor_type TEXT NOT NULL CHECK (factor_type IN ('age','sex','family','occupation','scope','manual')),
    factor_key TEXT NOT NULL,
    factor_value REAL NOT NULL,
    amount_delta INTEGER NOT NULL DEFAULT 0,
    score_delta INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_coverage_catalog_category ON coverage_catalog(category_id, display_order);
CREATE INDEX IF NOT EXISTS idx_coverage_catalog_name ON coverage_catalog(category_group, coverage_name);
CREATE INDEX IF NOT EXISTS idx_coverage_runs_customer_time ON coverage_analysis_runs(customer_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_coverage_customer_run ON coverage_analysis(customer_id, run_id);
CREATE INDEX IF NOT EXISTS idx_coverage_customer_priority ON coverage_analysis(customer_id, customer_display, priority_score DESC);
CREATE INDEX IF NOT EXISTS idx_coverage_status ON coverage_analysis(status, priority);
CREATE INDEX IF NOT EXISTS idx_coverage_category ON coverage_analysis(category_group, coverage_name);
CREATE INDEX IF NOT EXISTS idx_coverage_factors_run ON coverage_adjustment_factors(run_id);
CREATE INDEX IF NOT EXISTS idx_coverage_factors_coverage ON coverage_adjustment_factors(coverage_id);
"""


def _load_json(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _catalog_row(raw: dict[str, Any], order: int | None = None) -> dict[str, Any]:
    """프론트/내장 카탈로그를 coverage_catalog 테이블 스키마로 정규화한다."""
    cid = raw["id"]
    group = str(raw.get("category_group") or raw.get("group") or raw.get("category") or "")
    name = str(raw.get("coverage_name") or raw.get("name") or "")
    aliases = list(raw.get("aliases") or [])
    keywords = list(raw.get("keywords") or [])
    for token in [name, name.replace(" ", ""), *aliases]:
        if token and token not in keywords:
            keywords.append(token)
    return {
        "id": cid,
        "category_id": raw.get("category_id") or cid.split(":", 1)[0],
        "category_group": group,
        "coverage_name": name,
        "display_order": int(raw.get("display_order") or order or 0),
        "recommended_amount": int(raw.get("recommended_amount") or raw.get("recommended") or 0),
        "base_weight": int(raw.get("base_weight") or _base_weight(group, name)),
        "primary_query": raw.get("primary_query") or name,
        "keywords": keywords,
        "exclude_keywords": list(raw.get("exclude_keywords") or []),
        "distinction_rule": raw.get("distinction_rule"),
    }


def _embedded_catalog() -> list[dict[str, Any]]:
    return [_catalog_row(row, order) for order, row in enumerate(EMBEDDED_COVERAGE_CATALOG, start=1)]


def _load_catalog_from_desktop_ts() -> list[dict[str, Any]]:
    """개발/테스트 환경에서 JSON 카탈로그가 비어 있으면 프론트 카탈로그를 단일 소스로 사용한다."""
    ts_path = Path(__file__).resolve().parents[2] / "desktop" / "src" / "coverageCatalog.ts"
    if not ts_path.exists():
        return []
    text = ts_path.read_text(encoding="utf-8")
    rows: list[dict[str, Any]] = []
    for order, m in enumerate(re.finditer(
        r'\{ id: "([^"]+)", name: "([^"]+)", category: "([^"]+)", recommended: (\d+)',
        text,
    ), start=1):
        cid, name, group, recommended = m.groups()
        rows.append(_catalog_row({"id": cid, "name": name, "group": group, "recommended": recommended}, order))
    return rows


def _base_weight(group: str, name: str) -> int:
    core = {
        "일반암 진단비", "뇌혈관 진단비", "허혈성심장질환 진단비",
        "질병입원", "질병통원", "상해입원", "상해통원", "질병 3%이상 후유장해",
    }
    important_groups = {"수술비", "입원비 / 일당", "치료비"}
    important_names = {
        "유사암 진단비", "통합암 진단비", "특정암 진단비", "뇌졸중 진단비", "뇌출혈 진단비",
        "뇌산정특례대상 진단비", "급성심근경색증 진단비", "심장산정특례대상 진단비",
        "중증치매진단", "경증치매진단",
    }
    if name in core:
        return 100
    if group in important_groups or name in important_names:
        return 70
    return 40


def load_coverage_catalog(path: str | None = None) -> list[dict[str, Any]]:
    # 패키징 환경은 desktop/src 및 JSON 리소스가 없거나 비어 있을 수 있으므로
    # 백엔드 내장 카탈로그를 기본 소스로 사용한다.
    if path is None and not os.environ.get("COVERAGE_RAG_QUERIES_PATH") and not os.environ.get("COVERAGE_RECOMMENDED_AMOUNTS_PATH"):
        return _embedded_catalog()

    # PyInstaller 번들 경로 지원
    if getattr(sys, 'frozen', False):
        # PyInstaller로 패키징된 경우
        base_path = sys._MEIPASS
        default_rag = os.path.join(base_path, "database", "coverage-rag-queries.json")
        default_amounts = os.path.join(base_path, "database", "coverage-recommended-amounts.json")
    else:
        # 개발 환경
        base_path = os.path.dirname(os.path.dirname(__file__))
        default_rag = os.path.join(base_path, "database", "coverage-rag-queries.json")
        default_amounts = os.path.join(base_path, "database", "coverage-recommended-amounts.json")
    
    rag_path = path or os.environ.get("COVERAGE_RAG_QUERIES_PATH", default_rag)
    amounts_path = os.environ.get("COVERAGE_RECOMMENDED_AMOUNTS_PATH", default_amounts)
    try:
        rag = _load_json(rag_path)
        amounts = _load_json(amounts_path)["recommended_amounts"]
    except Exception:
        return _embedded_catalog()
    if not rag.get("categories"):
        return _load_catalog_from_desktop_ts() or _embedded_catalog()
    out: list[dict[str, Any]] = []
    order = 0
    for cat in rag["categories"]:
        group = cat["category_name"]
        for sub in cat["subcoverages"]:
            if sub["name"] in _EXCLUDED_MVP_SUBCOVERAGES:
                continue
            order += 1
            name = sub["name"]
            out.append({
                "id": f"{cat['category_id']}:{order:02d}",
                "category_id": cat["category_id"],
                "category_group": group,
                "coverage_name": name,
                "display_order": order,
                "recommended_amount": int(amounts[group][name]),
                "base_weight": _base_weight(group, name),
                "primary_query": sub["primary_query"],
                "keywords": list(sub.get("keywords", [])),
                "exclude_keywords": list(sub.get("exclude_keywords", [])),
                "distinction_rule": cat.get("distinction_rule"),
            })
    return out


_COVERAGE_CATALOG = load_coverage_catalog()


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(_SCHEMA_SQL)
    coverage_columns = {row["name"] for row in conn.execute("PRAGMA table_info(coverage_analysis)")}
    if "amount_status" not in coverage_columns:
        conn.execute("ALTER TABLE coverage_analysis ADD COLUMN amount_status TEXT NOT NULL DEFAULT 'known'")
        conn.execute(
            "UPDATE coverage_analysis SET amount_status = CASE WHEN current_amount = 0 AND status = '미가입' THEN 'no_evidence' ELSE 'known' END"
        )
    added_coverage_columns = {
        "source_kind": "TEXT NOT NULL DEFAULT 'calculated'",
        "observed_coverage_name": "TEXT",
        "observed_current_amount": "INTEGER",
        "observed_amount_text": "TEXT",
        "observed_amount_status": "TEXT",
        "observed_status": "TEXT",
        "observed_source_page": "INTEGER",
        "calculated_current_amount": "INTEGER NOT NULL DEFAULT 0",
        "calculated_amount_status": "TEXT NOT NULL DEFAULT 'no_evidence'",
        "source_difference": "TEXT",
        "matched_policy_coverage_ids_json": "TEXT NOT NULL DEFAULT '[]'",
    }
    for column, column_type in added_coverage_columns.items():
        if column not in coverage_columns:
            conn.execute(f"ALTER TABLE coverage_analysis ADD COLUMN {column} {column_type}")
    for item in _COVERAGE_CATALOG:
        conn.execute(
            """
            INSERT INTO coverage_catalog
            (id, category_id, category_group, coverage_name, display_order, recommended_amount,
             base_weight, primary_query, keywords_json, exclude_keywords_json, distinction_rule,
             is_active, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT(id) DO UPDATE SET
              category_id=excluded.category_id,
              category_group=excluded.category_group,
              coverage_name=excluded.coverage_name,
              display_order=excluded.display_order,
              recommended_amount=excluded.recommended_amount,
              base_weight=excluded.base_weight,
              primary_query=excluded.primary_query,
              keywords_json=excluded.keywords_json,
              exclude_keywords_json=excluded.exclude_keywords_json,
              distinction_rule=excluded.distinction_rule,
              is_active=1,
              updated_at=excluded.updated_at
            """,
            (
                item["id"], item["category_id"], item["category_group"], item["coverage_name"],
                item["display_order"], item["recommended_amount"], item["base_weight"], item["primary_query"],
                json.dumps(item["keywords"], ensure_ascii=False),
                json.dumps(item["exclude_keywords"], ensure_ascii=False),
                item.get("distinction_rule"), _now(),
            ),
        )
    conn.commit()


_AMOUNT_RE = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(억|천만|백만|만원|만 원|원)?")


def _parse_amounts(text: str) -> list[int]:
    amounts: list[int] = []
    for raw, unit in _AMOUNT_RE.findall(text or ""):
        value = float(raw.replace(",", ""))
        if unit == "억":
            amount = int(value * 100_000_000)
        elif unit == "천만":
            amount = int(value * 10_000_000)
        elif unit == "백만":
            amount = int(value * 1_000_000)
        elif unit in {"만원", "만 원"}:
            amount = int(value * 10_000)
        elif unit == "원":
            amount = int(value)
        else:
            continue
        if amount > 0:
            amounts.append(amount)
    return amounts


def _policy_text(policy: dict[str, Any]) -> str:
    parts = [
        policy.get("insurer"), policy.get("product_name"), policy.get("plan_type"),
        policy.get("policy_number"), policy.get("memo"), policy.get("insured_period"),
    ]
    return " ".join(str(p) for p in parts if p)


def _compact(text: Any) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _coverage_text(row: dict[str, Any]) -> str:
    return " ".join(str(row.get(k) or "") for k in ("standard_name", "rider_name", "amount_text", "raw_text"))


def _coverage_amount(row: dict[str, Any]) -> int:
    try:
        amount = int(row.get("amount") or 0)
    except (TypeError, ValueError):
        amount = 0
    if amount > 0:
        return amount
    from .report_money import parse_amount
    return parse_amount(row.get("amount_text")) or 0


def _matches_policy_coverage(item: dict[str, Any], row: dict[str, Any]) -> bool:
    name = item["coverage_name"]
    hay = _compact(_coverage_text(row))
    if not hay:
        return False

    # 문서의 표준담보 열이 있으면 회사 담보명의 광범위 키워드보다 우선한다.
    # `기타`는 "비슷한 이름에 강제 연결하지 말라"는 명시적 분류다.
    try:
        source_standards = json.loads(row.get("source_standard_names_json") or "[]")
    except (TypeError, json.JSONDecodeError):
        source_standards = []
    source_standards = [str(value).strip() for value in source_standards if str(value).strip()]
    if source_standards:
        from .policy_coverages import normalize_standard_name

        normalized_sources = [normalize_standard_name(None, value) for value in source_standards]
        return any(_compact(value) == _compact(name) for value in normalized_sources)
    explicit_standard = str(row.get("source_standard_name") or row.get("standard_name") or "").strip()
    if explicit_standard:
        from .policy_coverages import normalize_standard_name

        normalized_standard = normalize_standard_name(None, explicit_standard)
        if _compact(normalized_standard) == "기타":
            return False
        if _compact(normalized_standard) == _compact(name):
            return True
        # 하나의 실손 원장이 PDF에서 질병/상해 양쪽에 명시되는 경우만 예외로 둔다.
        combined_hay = _compact((row.get("rider_name_raw") or row.get("rider_name") or "") + " " + explicit_standard)
        if name in {"질병입원", "상해입원"} and "상해+질병" in combined_hay and "입원의료비" in combined_hay:
            return True
        return False

    def has(*tokens: str) -> bool:
        return all(_compact(t) in hay for t in tokens if t)

    excludes = [_compact(ex) for ex in item.get("exclude_keywords", [])]
    if any(ex and ex in hay for ex in excludes):
        return False

    # 뇌혈관/뇌졸중/뇌출혈은 서로 다른 표준 항목이다. 상위·하위라는 이유로
    # 다른 진단비를 합산하지 않고 PDF 원장에 적힌 진단명만 해당 항목에 연결한다.
    brain_tokens = {
        "뇌혈관 진단비": "뇌혈관",
        "뇌졸중 진단비": "뇌졸중",
        "뇌출혈 진단비": "뇌출혈",
    }
    if name in brain_tokens:
        own = brain_tokens[name]
        others = {token for item_name, token in brain_tokens.items() if item_name != name}
        return (
            own in hay
            and not any(token in hay for token in others)
            and "진단" in hay
            and "수술" not in hay
            and "외상성" not in hay
        )

    # 입원비/일당은 실손 입원과 일당/간병인 일당을 분리해서 판정한다.
    if name == "질병입원":
        return (
            (has("질병", "입원") or ("입원의료비" in hay and "상해" not in hay))
            and not any(t in hay for t in ("일당", "간병인", "1인실", "상급병실"))
        )
    if name == "상해입원":
        return (
            (has("상해", "입원") or ("입원의료비" in hay and "질병" not in hay))
            and not any(t in hay for t in ("일당", "간병인", "1인실", "상급병실"))
        )
    if name == "질병통원":
        return (
            (has("질병") and any(token in hay for token in ("통원", "외래의료비", "통원의료비")))
            or ("외래의료비" in hay and "상해" not in hay)
        )
    if name == "상해통원":
        return (
            (has("상해") and any(token in hay for token in ("통원", "외래의료비", "통원의료비")))
            or ("외래의료비" in hay and "질병" not in hay)
        )
    if name == "질병일당":
        return has("질병") and ("일당" in hay or "입원일당" in hay) and not any(t in hay for t in ("상해", "간병인", "1인실", "상급병실"))
    if name == "상해일당":
        return has("상해") and ("일당" in hay or "입원일당" in hay) and not any(t in hay for t in ("질병", "간병인", "1인실", "상급병실"))
    if name == "질병 간병인지원 입원일당":
        return has("질병", "간병인", "지원") and "일당" in hay
    if name == "상해 간병인지원 입원일당":
        return has("상해", "간병인", "지원") and "일당" in hay
    if name == "질병 간병인사용 입원일당":
        return has("질병", "간병인", "사용") and "일당" in hay
    if name == "상해 간병인사용 입원일당":
        return has("상해", "간병인", "사용") and "일당" in hay
    if name == "1인실 입원일당":
        return ("1인실" in hay or "상급병실" in hay) and "일당" in hay

    names = [name, name.replace(" ", ""), *item.get("keywords", [])]
    return any(_compact(candidate) and _compact(candidate) in hay for candidate in names)


def _extract_current_amount_from_coverages(
    item: dict[str, Any], coverages: list[dict[str, Any]]
) -> tuple[int, list[str], str, list[str]]:
    total = 0
    matched: list[str] = []
    matched_coverage_ids: list[str] = []
    seen_rows: set[str] = set()
    matched_rows = 0
    has_unknown = False
    has_explicit_zero = False
    for row in coverages:
        if not _matches_policy_coverage(item, row):
            continue
        matched_rows += 1
        amount_status = str(row.get("amount_status") or "")
        if amount_status in {"unknown_dash", "unknown_blank", "parse_failed"}:
            has_unknown = True
        elif amount_status == "explicit_zero":
            has_explicit_zero = True
        amount = _coverage_amount(row)
        row_id = str(row.get("id") or id(row))
        if amount > 0 and row_id not in seen_rows:
            total += amount
            seen_rows.add(row_id)
        if row.get("policy_id"):
            matched.append(str(row["policy_id"]))
        if row.get("id"):
            matched_coverage_ids.append(str(row["id"]))
    status = "partial_unknown" if has_unknown and total > 0 else "unknown" if has_unknown else "known" if total > 0 else "explicit_zero" if has_explicit_zero else "no_evidence" if not matched_rows else "known"
    return total, sorted(set(matched)), status, sorted(set(matched_coverage_ids))


def _extract_current_amount(item: dict[str, Any], policies: list[dict[str, Any]], coverages: list[dict[str, Any]] | None = None) -> tuple[int, list[str], str]:
    if coverages:
        current, matched_policy_ids, amount_status, _matched_coverage_ids = _extract_current_amount_from_coverages(item, coverages)
        if amount_status != "no_evidence":
            return current, matched_policy_ids, amount_status

    best = 0
    matched: list[str] = []
    names = [item["coverage_name"], item["coverage_name"].replace(" ", "")]
    keywords = [kw for kw in item.get("keywords", []) if len(str(kw)) >= 2]
    excludes = item.get("exclude_keywords", [])
    for policy in policies:
        text = _policy_text(policy)
        compact = text.replace(" ", "")
        if any(ex and ex in text for ex in excludes):
            continue
        hit = any(name and name in text for name in names) or any(name and name in compact for name in names)
        if not hit:
            hit = any(str(kw) in text for kw in keywords[:4])
        if not hit:
            continue
        amounts = _parse_amounts(text)
        if amounts:
            best = max(best, max(amounts))
            matched.append(policy["id"])
        elif item["coverage_name"] in text:
            matched.append(policy["id"])
    return best, sorted(set(matched)), "known" if best > 0 else "unknown" if matched else "no_evidence"


_UNKNOWN_AMOUNT = {"unknown", "partial_unknown", "unknown_dash", "unknown_blank", "parse_failed"}


def _unconfirmed_amount(amount_status, status):
    return amount_status in _UNKNOWN_AMOUNT or (amount_status == "no_evidence" and status == "확인필요")


def _compute_status(recommended: int, current: int, has_evidence: bool, amount_failed: bool = False):
    if amount_failed and has_evidence:
        return "확인필요", 0, 0, 0
    if current <= 0:
        status = "미가입"
    elif current < recommended:
        status = "부족"
    else:
        status = "충분"
    gap = max(recommended - current, 0)
    return status, gap, current / recommended if recommended else 0, gap / recommended if recommended else 0


def _core_diagnosis_has_gap(items: list[dict[str, Any]]) -> bool:
    core = {"일반암 진단비", "뇌혈관 진단비", "허혈성심장질환 진단비"}
    return any(i["coverage_name"] in core and i["status"] != "충분" for i in items)


def _calculate_priority(
    item: dict[str, Any], status: str, gap_ratio: float, profile: dict[str, Any], context: dict[str, Any]
) -> tuple[int, str]:
    if status == "충분":
        return max(int(item["base_weight"]) - 100, 0), "표시제외"
    score = int(item["base_weight"])
    score += {"미가입": 30, "부족": 20, "확인필요": 10}.get(status, 0)
    score += 20 if gap_ratio >= 0.8 else 15 if gap_ratio >= 0.5 else 8 if gap_ratio >= 0.2 else 3
    group, name = item["category_group"], item["coverage_name"]
    if name in {"일반암 진단비", "뇌혈관 진단비", "허혈성심장질환 진단비", "질병 3%이상 후유장해"}:
        score += 10
    if group in {"수술비", "입원비 / 일당", "치료비"} and context.get("core_diagnosis_has_gap"):
        score -= 15
    age = profile.get("age")
    try:
        age = int(age) if age is not None else None
    except (TypeError, ValueError):
        age = None
    if age is not None and age <= 29 and group in {"사망", "치매"}:
        score -= 20
    if age is not None and 50 <= age <= 59 and group in {"암", "뇌혈관질환", "심장질환", "치매", "입원비 / 일당", "치료비"}:
        score += 10
    if age is not None and 60 <= age <= 69 and group in {"뇌혈관질환", "심장질환", "치매", "입원비 / 일당"}:
        score += 15
    if profile.get("sex") in {"female", "F", "여", "여성"} and name in {"유사암 진단비", "특정암 진단비"}:
        score += 5
    if profile.get("sex") in {"male", "M", "남", "남성"} and name in {"허혈성심장질환 진단비", "급성심근경색증 진단비"}:
        score += 5
    if profile.get("has_dependents") and group == "사망":
        score += 25
    elif group == "사망":
        score -= 30
    if profile.get("has_young_children") and name in {"질병 3%이상 후유장해", "일반암 진단비", "뇌혈관 진단비", "허혈성심장질환 진단비"}:
        score += 10
    if profile.get("frequent_driving") and group == "운전자":
        score += 20
    elif group in {"운전자", "법률 / 배상책임", "치아 / 화상 / 골절"}:
        score -= 30
    priority = "최우선" if score >= 100 else "중요" if score >= 70 else "선택" if score >= 30 else "표시제외"
    return score, priority


def _gather_evidence_v2(
    doc_ids: list[str],
    catalog: list[dict[str, Any]] | None = None,
    *,
    customer_id: str = "unknown",
    progress_callback: ProgressCallback | None = None,
) -> dict[str, list[dict[str, Any]]]:
    if not doc_ids:
        _emit_progress(customer_id, progress_callback, "rag_search_skipped", "RAG 검색 생략: 연결된 문서가 없습니다.", status="completed")
        return {}
    by_key: dict[str, list[dict[str, Any]]] = {}
    rows = catalog or _COVERAGE_CATALOG
    started = time.perf_counter()
    _emit_progress(
        customer_id,
        progress_callback,
        "rag_search_start",
        f"RAG 근거 검색 시작 (0/{len(rows)})",
        current=0,
        total=len(rows),
        doc_ids=doc_ids,
    )
    for idx, item in enumerate(rows, start=1):
        item_started = time.perf_counter()
        try:
            hits = rag_search(item["primary_query"], top_k=TOP_K_PER_SUBCOVERAGE, doc_ids=doc_ids).get("hits", [])
            rag_error = None
        except Exception as exc:
            hits = []
            rag_error = str(exc)
        filtered: list[dict[str, Any]] = []
        for h in hits:
            text = h.get("text") or ""
            score = float(h.get("score") or 0)
            if score < MIN_SCORE_KEEP:
                continue
            matched = [kw for kw in item.get("keywords", []) if kw in text]
            excluded = [kw for kw in item.get("exclude_keywords", []) if kw in text]
            adjusted = score + min(len(matched), 3) * 0.05 - len(excluded) * 0.20
            if adjusted < MIN_SCORE_KEEP:
                continue
            row = dict(h)
            row.update({
                "category_id": item["category_id"],
                "category_group": item["category_group"],
                "coverage_name": item["coverage_name"],
                "matched_keywords": matched,
                "excluded_keywords": excluded,
                "adjusted_score": round(adjusted, 4),
            })
            filtered.append(row)
        filtered.sort(key=lambda r: r.get("adjusted_score", 0), reverse=True)
        by_key[f"{item['category_group']}::{item['coverage_name']}"] = filtered[:TOP_K_PER_SUBCOVERAGE]
        elapsed_ms = int((time.perf_counter() - item_started) * 1000)
        _emit_progress(
            customer_id,
            progress_callback,
            "rag_search_item",
            f"RAG 검색 중 ({idx}/{len(rows)}) {item['coverage_name']}",
            current=idx,
            total=len(rows),
            elapsed_ms=elapsed_ms,
            coverage_name=item["coverage_name"],
            hit_count=len(hits),
            kept_count=len(filtered[:TOP_K_PER_SUBCOVERAGE]),
            error=rag_error,
        )
    _emit_progress(
        customer_id,
        progress_callback,
        "rag_search_complete",
        f"RAG 근거 검색 완료 ({len(rows)}개)",
        status="completed",
        current=len(rows),
        total=len(rows),
        elapsed_ms=int((time.perf_counter() - started) * 1000),
    )
    return by_key


def _confidence(evidence: list[dict[str, Any]]) -> str:
    if not evidence:
        return "none"
    top = max(float(e.get("adjusted_score") or e.get("score") or 0) for e in evidence)
    if any(e.get("excluded_keywords") for e in evidence):
        return "needs_review"
    return "high" if top >= 0.75 else "medium" if top >= 0.4 else "low"


def _pages(evidence: list[dict[str, Any]]) -> list[int]:
    out: list[int] = []
    for e in evidence:
        try:
            page = int(e.get("page"))
        except (TypeError, ValueError):
            continue
        if page not in out:
            out.append(page)
    return out


def _customer_summary(name: str, status: str, recommended: int, current: int, gap: int) -> str:
    if status == "충분":
        return f"{name}는 권장금액 기준으로 충분히 준비되어 있습니다."
    if status == "부족":
        return f"{name}가 권장금액보다 {gap // 10000:,}만원 부족합니다."
    if status == "확인필요":
        return f"{name}는 보장 여부가 보이지만 가입금액 확인이 필요합니다."
    return f"{name}가 확인되지 않아 권장금액 {recommended // 10000:,}만원 보완을 검토해 보세요."


def _internal_memo(item: dict[str, Any], status: str, evidence_confidence: str) -> str:
    memo = item.get("distinction_rule") or f"{item['coverage_name']} 기준으로 독립 판정."
    if evidence_confidence == "none":
        memo += " 약관 RAG 근거가 없어 계약명/메모의 가입금액만 반영했습니다."
    return memo


def _list_customer_policy_coverages(conn: sqlite3.Connection, customer_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, customer_id, policy_id, source_hash, source_file_name, source_occurrence_key,
               standard_name, standard_name_raw, standard_name_extracted_raw, standard_name_verification,
               source_standard_name, source_standard_names_json,
               rider_name, rider_name_raw, amount, amount_text, amount_status, raw_text,
               source_page, source_type, source_link_status, review_status, insurer, product_name, start_date, end_date
        FROM policy_coverages
        WHERE customer_id = ?
          AND document_status = 'CONFIRMED'
          AND (policy_id IS NULL OR policy_id IN (
                SELECT id FROM policies WHERE customer_id = ? AND document_status = 'CONFIRMED'
          ))
        """,
        (customer_id, customer_id),
    ).fetchall()
    return [dict(r) for r in rows]


def _list_source_occurrences(conn: sqlite3.Connection, customer_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM coverage_source_occurrences WHERE customer_id=? ORDER BY source_hash,source_page,source_table,source_row,id",
        (customer_id,),
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        for source, target in [
            ("candidate_source_keys_json", "candidate_source_keys"),
            ("candidate_policy_coverage_ids_json", "candidate_policy_coverage_ids"),
        ]:
            try:
                value = json.loads(item.get(source) or "[]")
            except (TypeError, json.JSONDecodeError):
                value = []
            item[target] = value if isinstance(value, list) else []
        result.append(item)
    return result


def _observed_summary_for_item(item: dict[str, Any], observed: list[dict[str, Any]]) -> dict[str, Any] | None:
    """원본 요약표는 정확한 표준명으로만 연결하고 키워드 확장은 하지 않는다."""
    from .coverage_mapping import normalize_coverage_name

    target = _compact(item["coverage_name"])
    for row in observed:
        raw_name = str(row.get("standard_name") or row.get("coverage_name") or "").strip()
        if row.get("report_format"):
            if _compact(raw_name) == target:
                return row
            continue
        if raw_name and _compact(normalize_coverage_name(raw_name)) == target:
            return row
    return None


def _build_items(
    policies: list[dict[str, Any]],
    doc_ids: list[str],
    profile: dict[str, Any],
    coverages: list[dict[str, Any]] | None = None,
    observed_coverages: list[dict[str, Any]] | None = None,
    *,
    customer_id: str = "unknown",
    progress_callback: ProgressCallback | None = None,
) -> list[dict[str, Any]]:
    evidence_by_key = _gather_evidence_v2(
        doc_ids,
        _COVERAGE_CATALOG,
        customer_id=customer_id,
        progress_callback=progress_callback,
    )
    items: list[dict[str, Any]] = []
    build_started = time.perf_counter()
    total = len(_COVERAGE_CATALOG)
    for idx, item in enumerate(_COVERAGE_CATALOG, start=1):
        matched_policy_coverage_ids: list[str] = []
        if coverages:
            calculated, matched_policy_ids, calculated_amount_status, matched_policy_coverage_ids = _extract_current_amount_from_coverages(item, coverages)
            if calculated_amount_status == "no_evidence":
                calculated, matched_policy_ids, calculated_amount_status = _extract_current_amount(item, policies, None)
        else:
            calculated, matched_policy_ids, calculated_amount_status = _extract_current_amount(item, policies, None)
        observed = _observed_summary_for_item(item, observed_coverages or [])
        if observed is not None:
            observed_amount = observed.get("amount")
            current = int(observed_amount or 0)
            amount_status = str(observed.get("amount_status") or "no_evidence")
            if observed_amount is None and observed.get("kb_diagnosis"):
                current = observed["kb_diagnosis"]["current"]
                amount_status = "known" if current else "explicit_zero"
            source_kind = "observed_summary"
            observed_status = str(observed.get("source_status") or observed.get("status") or "").strip() or None
            source_difference = None if current == calculated and amount_status == calculated_amount_status else f"원본 {current}원 / 자체계산 {calculated}원"
        else:
            current = calculated
            amount_status = calculated_amount_status
            source_kind = "calculated"
            observed_status = None
            source_difference = None
        key = f"{item['category_group']}::{item['coverage_name']}"
        evidence = evidence_by_key.get(key, [])
        amount_failed = amount_status in _UNKNOWN_AMOUNT
        source_goal = observed.get("recommended_amount") if observed else None
        recommended = source_goal if type(source_goal) is int and source_goal >= 0 else item["recommended_amount"]
        calculated_status, gap, coverage_ratio, gap_ratio = _compute_status(
            recommended, current, amount_status != "no_evidence" or bool(evidence or matched_policy_ids), amount_failed
        )
        status = observed_status if observed_status in {"충분", "부족", "미가입", "확인필요"} else calculated_status
        if amount_failed or (profile.get("source") in {"capture_pdf", "customer_link_refresh", "source_occurrence_review"} and amount_status == "no_evidence"):
            status = "확인필요"
        if _unconfirmed_amount(amount_status, status):
            gap, coverage_ratio, gap_ratio = 0, 0, 0
        items.append({
            **item,
            "recommended_amount": recommended,
            "status": status,
            "current_amount": current,
            "amount_status": amount_status,
            "source_kind": source_kind,
            "observed_coverage_name": observed.get("source_coverage_name") if observed else None,
            "observed_current_amount": observed.get("amount") if observed else None,
            "observed_amount_text": observed.get("amount_text") if observed else None,
            "observed_amount_status": observed.get("amount_status") if observed else None,
            "observed_status": observed_status,
            "observed_source_page": observed.get("source_page") if observed else None,
            "calculated_current_amount": calculated,
            "calculated_amount_status": calculated_amount_status,
            "source_difference": source_difference,
            "gap_amount": gap,
            "coverage_ratio": round(coverage_ratio, 4),
            "gap_ratio": round(gap_ratio, 4),
            "evidence_confidence": _confidence(evidence),
            "evidence_pages": _pages(evidence),
            "evidence": evidence,
            "matched_policy_ids": matched_policy_ids,
            "matched_policy_coverage_ids": matched_policy_coverage_ids,
        })
        if idx == 1 or idx == total or idx % 10 == 0:
            _emit_progress(
                customer_id,
                progress_callback,
                "coverage_item",
                f"보장분석 중 ({idx}/{total}) {item['coverage_name']}",
                current=idx,
                total=total,
            )
    context = {"core_diagnosis_has_gap": _core_diagnosis_has_gap(items)}
    for row in items:
        score, priority = _calculate_priority(row, row["status"], row["gap_ratio"], profile, context)
        row["priority_score"] = score
        row["priority"] = priority
        row["customer_display"] = 0 if priority == "표시제외" else 1
        row["customer_summary"] = _customer_summary(row["coverage_name"], row["status"], row["recommended_amount"], row["current_amount"], row["gap_amount"])
        row["internal_memo"] = _internal_memo(row, row["status"], row["evidence_confidence"])

    explanation_started = time.perf_counter()
    _emit_progress(
        customer_id,
        progress_callback,
        "llm_explanations_start",
        "고객 설명문 생성 시작",
        current=0,
        total=len(items),
    )
    try:
        from llm.local_llm import generate_coverage_explanations, model_status

        explanations = generate_coverage_explanations(items)
        llm_status = model_status()
        source = "local_llm" if llm_status.get("loaded") else "template"
    except Exception as exc:
        logger.info("coverage explanation template fallback: %s", exc)
        explanations = [
            _customer_summary(row["coverage_name"], row["status"], row["recommended_amount"], row["current_amount"], row["gap_amount"])
            for row in items
        ]
        source = "template"
    for row, explanation in zip(items, explanations):
        row["customer_summary"] = (
            "원문 가입금액이 미기재되어 확인이 필요합니다."
            if _unconfirmed_amount(row.get("amount_status"), row["status"])
            else explanation
        )
    _emit_progress(
        customer_id,
        progress_callback,
        "llm_explanations_complete",
        f"고객 설명문 생성 완료 ({source})",
        status="completed",
        current=len(items),
        total=len(items),
        elapsed_ms=int((time.perf_counter() - explanation_started) * 1000),
        source=source,
    )
    _emit_progress(
        customer_id,
        progress_callback,
        "coverage_items_complete",
        f"보장분석 계산 완료 ({len(items)}개)",
        status="completed",
        current=len(items),
        total=len(items),
        elapsed_ms=int((time.perf_counter() - build_started) * 1000),
    )
    return items


def _summary(items: list[dict[str, Any]], *, audience: str = "internal") -> tuple[str, str]:
    shown = [i for i in items if i.get("customer_display")]
    top = sorted(shown, key=lambda i: i["priority_score"], reverse=True)[:3]
    if top:
        names = ", ".join(i["coverage_name"] for i in top)
        customer = f"우선 확인할 보장은 {names}입니다. 예산에 맞춰 최우선 항목부터 보완을 검토하세요."
    else:
        customer = "주요 보장이 권장 기준에 대체로 부합합니다. 유지와 중복 여부를 점검하세요."
    internal = f"총 {len(items)}개 세부 담보 분석 완료. 고객 표시 {len(shown)}개, 표시제외 {len(items) - len(shown)}개."
    return customer, internal


def _persist_run(
    conn: sqlite3.Connection, customer_id: str, items: list[dict[str, Any]], profile: dict[str, Any], mode: str
) -> str:
    # Reimporting the same source must not silently discard a user's review.
    # Keep newly calculated/source amounts separate; never carry decisions to
    # a different or unidentified document.
    previous = conn.execute(
        "SELECT id, profile_json FROM coverage_analysis_runs WHERE customer_id = ? "
        "AND status = 'completed' ORDER BY completed_at DESC, rowid DESC LIMIT 1",
        (customer_id,),
    ).fetchone()
    if previous and profile.get("source_hash") and json.loads(previous["profile_json"] or "{}").get("source_hash") == profile["source_hash"]:
        decisions = {r["catalog_id"]: dict(r) for r in conn.execute(
            "SELECT * FROM coverage_analysis WHERE customer_id = ? AND run_id = ? AND manual_override = 1",
            (customer_id, previous["id"]),
        ).fetchall()}
        fields = ("current_amount", "amount_status", "recommended_amount", "status", "gap_amount", "coverage_ratio",
                  "gap_ratio", "priority", "priority_score", "customer_display", "customer_summary",
                  "internal_memo", "manual_override", "override_reason", "reviewed_by", "reviewed_at")
        for item in items:
            old = decisions.get(item["id"])
            if old:
                item.update({key: old[key] for key in fields})
    run_id = _new_id("run")
    started = _now()
    summary_customer, summary_internal = _summary(items)
    conn.execute(
        """
        INSERT INTO coverage_analysis_runs
        (id, customer_id, status, mode, analyzer_version, catalog_version, rag_strategy_json,
         profile_json, summary_customer, summary_internal, started_at, completed_at)
        VALUES (?, ?, 'completed', ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id, customer_id, mode, ANALYZER_VERSION, CATALOG_VERSION,
            json.dumps({"top_k_per_subcoverage": TOP_K_PER_SUBCOVERAGE, "min_score_keep": MIN_SCORE_KEEP}, ensure_ascii=False),
            json.dumps(profile, ensure_ascii=False), summary_customer, summary_internal, started, _now(),
        ),
    )
    for row in items:
        coverage_id = _new_id("cov")
        conn.execute(
            """
            INSERT INTO coverage_analysis
            (id, run_id, customer_id, catalog_id, category_id, category_group, coverage_name, status,
             recommended_amount, current_amount, amount_status, source_kind, observed_coverage_name,
             observed_current_amount, observed_amount_text, observed_amount_status, observed_status,
             observed_source_page, calculated_current_amount, calculated_amount_status, source_difference,
             gap_amount, coverage_ratio, gap_ratio, priority_score, priority, customer_display,
             customer_summary, internal_memo, evidence_confidence, evidence_pages_json, evidence_json,
             matched_policy_ids_json, matched_policy_coverage_ids_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                coverage_id, run_id, customer_id, row["id"], row["category_id"], row["category_group"],
                row["coverage_name"], row["status"], row["recommended_amount"], row["current_amount"], row["amount_status"],
                row["source_kind"], row.get("observed_coverage_name"), row.get("observed_current_amount"),
                row.get("observed_amount_text"), row.get("observed_amount_status"), row.get("observed_status"),
                row.get("observed_source_page"), row["calculated_current_amount"], row["calculated_amount_status"],
                row.get("source_difference"), row["gap_amount"], row["coverage_ratio"], row["gap_ratio"], row["priority_score"],
                row["priority"], row["customer_display"], row["customer_summary"], row["internal_memo"],
                row["evidence_confidence"], json.dumps(row["evidence_pages"], ensure_ascii=False),
                json.dumps(row["evidence"], ensure_ascii=False), json.dumps(row["matched_policy_ids"], ensure_ascii=False),
                json.dumps(row["matched_policy_coverage_ids"], ensure_ascii=False),
            ),
        )
        if row.get("manual_override"):
            conn.execute(
                "UPDATE coverage_analysis SET manual_override = 1, override_reason = ?, reviewed_by = ?, reviewed_at = ? WHERE id = ? AND customer_id = ?",
                (row.get("override_reason"), row.get("reviewed_by"), row.get("reviewed_at"), coverage_id, customer_id),
            )
    conn.commit()
    return run_id


def analyze(
    conn: sqlite3.Connection,
    customer_id: str,
    model: Optional[str] = None,
    *,
    audience: str = "internal",
    persist: bool = True,
    force_recalculate: bool = False,
    catalog_path: str | None = None,
    profile: dict[str, Any] | None = None,
    mode: str = "full",
    observed_coverages: list[dict[str, Any]] | None = None,
    progress_callback: ProgressCallback | None = None,
    schema_ready: bool = False,
) -> Optional[dict[str, Any]]:
    total_started = time.perf_counter()
    _emit_progress(customer_id, progress_callback, "analysis_start", "보장분석 시작", source="coverage.analyze")
    if repo.get_customer(conn, customer_id) is None:
        _emit_progress(customer_id, progress_callback, "analysis_failed", "고객을 찾을 수 없습니다.", status="failed")
        return None
    step_started = time.perf_counter()
    # link-refresh의 compare-and-swap 경로는 BEGIN IMMEDIATE 잠금을 잡은 뒤
    # 들어온다. executescript를 다시 실행하면 SQLite가 잠금을 커밋하므로 생략한다.
    if not schema_ready:
        ensure_schema(conn)
    _emit_progress(customer_id, progress_callback, "schema_ready", "보장분석 DB 스키마 확인 완료", status="completed", elapsed_ms=int((time.perf_counter() - step_started) * 1000))
    step_started = time.perf_counter()
    policies = [
        policy for policy in repo.list_policies(conn, customer_id)
        if str(policy.get("document_status") or "CONFIRMED").upper() == "CONFIRMED"
    ]
    # 행 원장이 있는 계약은 선택된 CONFIRMED 행만 근거로 쓴다. 그렇지 않으면
    # 미선택 설명문구가 policy product_name 금액 fallback으로 되살아난다.
    # 행 원장이 전혀 없는 기존 확정계약만 종전 policy-text fallback을 유지한다.
    ledger_policy_ids = {
        str(row["policy_id"])
        for row in conn.execute(
            "SELECT DISTINCT policy_id FROM policy_coverages "
            "WHERE customer_id = ? AND policy_id IS NOT NULL",
            (customer_id,),
        ).fetchall()
    }
    fallback_policies = [
        policy for policy in policies if str(policy.get("id") or "") not in ledger_policy_ids
    ]
    _emit_progress(customer_id, progress_callback, "policies_loaded", f"계약 목록 로드 완료 ({len(policies)}개)", status="completed", elapsed_ms=int((time.perf_counter() - step_started) * 1000), policy_count=len(policies))
    step_started = time.perf_counter()
    coverages = _list_customer_policy_coverages(conn, customer_id)
    # 원본 요약표와 계약 원장은 서로 다른 계층이다. 요약 금액을 원장 목록에
    # 섞어 키워드 합산하지 않고, _build_items에서 원본/자체계산을 별도 보존한다.
    _emit_progress(customer_id, progress_callback, "policy_coverages_loaded", f"담보 원장/원본요약 로드 완료 ({len(coverages)}/{len(observed_coverages or [])}개)", status="completed", elapsed_ms=int((time.perf_counter() - step_started) * 1000), policy_coverage_count=len(coverages), observed_summary_count=len(observed_coverages or []))
    step_started = time.perf_counter()
    doc_ids = repo.customer_document_ids(conn, customer_id)
    _emit_progress(customer_id, progress_callback, "documents_loaded", f"RAG 문서 목록 로드 완료 ({len(doc_ids)}개)", status="completed", elapsed_ms=int((time.perf_counter() - step_started) * 1000), doc_count=len(doc_ids), doc_ids=doc_ids)
    profile = dict(profile or {})
    # Keep even report-only benefits, and keep each import's sources scoped to this run.
    profile.pop("report_rows", None)
    if observed_coverages:
        profile["report_rows"] = observed_coverages
    items = _build_items(
        fallback_policies,
        doc_ids,
        profile,
        coverages,
        observed_coverages,
        customer_id=customer_id,
        progress_callback=progress_callback,
    )
    if persist:
        step_started = time.perf_counter()
        _emit_progress(customer_id, progress_callback, "persist_start", "보장분석 결과 DB 저장 시작")
        run_id = _persist_run(conn, customer_id, items, profile, mode)
        _emit_progress(customer_id, progress_callback, "persist_complete", "보장분석 결과 DB 저장 완료", status="completed", elapsed_ms=int((time.perf_counter() - step_started) * 1000), run_id=run_id)
    else:
        run_id = None
    summary_customer, summary_internal = _summary(items, audience=audience)
    _emit_progress(customer_id, progress_callback, "analysis_complete", "보장분석 완료", status="completed", elapsed_ms=int((time.perf_counter() - total_started) * 1000), run_id=run_id, item_count=len(items))
    return {
        "overall": summary_customer,
        "categories": _legacy_categories(items),
        "coverage_items": items,
        "gaps": [i["customer_summary"] for i in items if i["status"] in {"미가입", "부족", "확인필요"}],
        "overlaps": [],
        "recommendations": [i["customer_summary"] for i in sorted(items, key=lambda x: x["priority_score"], reverse=True)[:5]],
        "analyzed_policies": len(policies),
        "has_documents": bool(doc_ids),
        "sources": [e for i in items for e in i.get("evidence", [])],
        "model": model,
        "run_id": run_id,
        "status": "completed",
        "summary_customer": summary_customer,
        "summary_internal": summary_internal,
    }


def _legacy_categories(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    order = {name: idx for idx, name in enumerate([i["category_group"] for i in _COVERAGE_CATALOG])}
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        grouped.setdefault(item["category_group"], []).append(item)
    out = []
    for group, rows in sorted(grouped.items(), key=lambda kv: order.get(kv[0], 999)):
        worst = sorted(rows, key=lambda r: r["priority_score"], reverse=True)[0]
        out.append({
            "name": group,
            "status": worst["status"],
            "detail": "; ".join(r["customer_summary"] for r in rows[:3]),
            "policies": [],
            "evidence_pages": sorted({p for r in rows for p in r.get("evidence_pages", [])}),
        })
    return out


def _json_list(value: str | None) -> list[Any]:
    try:
        data = json.loads(value or "[]")
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def _row_to_item(row: sqlite3.Row, *, audience: str) -> dict[str, Any]:
    item = dict(row)
    item["amount_source_kind"] = item.pop("source_kind", "calculated")
    item["customer_display"] = bool(item.get("customer_display"))
    item["manual_override"] = bool(item.get("manual_override"))
    item["evidence_pages"] = _json_list(item.pop("evidence_pages_json", "[]"))
    evidence = _json_list(item.pop("evidence_json", "[]"))
    matched_policy_ids = _json_list(item.pop("matched_policy_ids_json", "[]"))
    matched_policy_coverage_ids = _json_list(item.pop("matched_policy_coverage_ids_json", "[]"))
    # 분석 revision에 저장된 연결만 반환한다. GET에서 현재 원장으로 재분류해
    # 과거 revision을 조용히 바꾸지 않는다.
    item["matched_policy_ids"] = matched_policy_ids
    item["matched_policy_coverage_ids"] = matched_policy_coverage_ids
    if _unconfirmed_amount(item["amount_status"], item["status"]):
        item.update(gap_amount=None, coverage_ratio=None, gap_ratio=None)
    if audience == "internal":
        item["evidence"] = evidence
    else:
        item.pop("internal_memo", None)
        item.pop("override_reason", None)
        item.pop("reviewed_by", None)
        item.pop("reviewed_at", None)
    return item


def _sync_run_matched_policy_ids(conn: sqlite3.Connection, customer_id: str, run_id: str) -> None:
    """기존 분석 run의 담보-계약 연결을 현재 policy_coverages 기준으로 보정한다."""
    coverages = _list_customer_policy_coverages(conn, customer_id)
    catalog_by_id = {item["id"]: item for item in _COVERAGE_CATALOG}
    catalog_by_key = {
        (item["category_group"], item["coverage_name"]): item
        for item in _COVERAGE_CATALOG
    }
    rows = conn.execute(
        """
        SELECT id, catalog_id, category_group, coverage_name, matched_policy_ids_json
        FROM coverage_analysis
        WHERE run_id = ? AND customer_id = ?
        """,
        (run_id, customer_id),
    ).fetchall()
    changed = False
    for row in rows:
        item = catalog_by_id.get(row["catalog_id"]) or catalog_by_key.get(
            (row["category_group"], row["coverage_name"])
        )
        if item is None:
            item = {
                "coverage_name": row["coverage_name"],
                "keywords": [row["coverage_name"]],
                "exclude_keywords": [],
            }
        _, matched_policy_ids, _, _matched_coverage_ids = _extract_current_amount_from_coverages(item, coverages)
        serialized = json.dumps(matched_policy_ids, ensure_ascii=False)
        if serialized == (row["matched_policy_ids_json"] or "[]"):
            continue
        conn.execute(
            """
            UPDATE coverage_analysis
            SET matched_policy_ids_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (serialized, _now(), row["id"]),
        )
        changed = True
    if changed:
        conn.commit()


def get_analysis_response(
    conn: sqlite3.Connection,
    customer_id: str,
    *,
    audience: str = "internal",
    include_sufficient: bool = True,
    priority: str | None = None,
    run_id: str | None = None,
) -> Optional[dict[str, Any]]:
    if repo.get_customer(conn, customer_id) is None:
        return None
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'coverage_analysis_runs'"
    ).fetchone() is None:
        return None
    if run_id:
        run = conn.execute(
            "SELECT * FROM coverage_analysis_runs WHERE id = ? AND customer_id = ?", (run_id, customer_id)
        ).fetchone()
    else:
        run = conn.execute(
            """
            SELECT * FROM coverage_analysis_runs
            WHERE customer_id = ? AND status = 'completed'
            ORDER BY completed_at DESC, created_at DESC, rowid DESC LIMIT 1
            """,
            (customer_id,),
        ).fetchone()
    if run is None:
        return None
    rows = conn.execute(
        "SELECT * FROM coverage_analysis WHERE run_id = ? AND customer_id = ? ORDER BY priority_score DESC, category_group, coverage_name",
        (run["id"], customer_id),
    ).fetchall()
    all_rows = [_row_to_item(r, audience="internal") for r in rows]
    items = [_row_to_item(r, audience=audience) for r in rows]
    coverages = _list_customer_policy_coverages(conn, customer_id)
    linked_coverage_ids = {
        str(coverage_id)
        for item in all_rows
        for coverage_id in item.get("matched_policy_coverage_ids", [])
    }
    unlinked_coverages = [row for row in coverages if str(row.get("id")) not in linked_coverage_ids]
    review_required_coverages = [
        row for row in coverages
        if (
            str(row.get("source_link_status") or "") == "needs_review"
            or str(row.get("review_status") or "") == "needs_review"
            or str(row.get("standard_name_verification") or "") == "needs_review"
            or str(row.get("amount_status") or "") in {"unknown_dash", "unknown_blank", "parse_failed", "partial_unknown"}
        )
    ]
    source_occurrences = _list_source_occurrences(conn, customer_id)
    if audience == "customer":
        items = [i for i in items if i["customer_display"]]
    if not include_sufficient:
        items = [i for i in items if i["status"] != "충분" and i["priority"] != "표시제외"]
    if priority:
        items = [i for i in items if i["priority"] == priority]
    run_profile = json.loads(run["profile_json"] or "{}")
    return {
        "customer_id": customer_id,
        "run_id": run["id"],
        "status": run["status"],
        "audience": audience,
        "catalog_version": run["catalog_version"],
        "report_rows": run_profile.get("report_rows", []),
        "report_source_hash": run_profile.get("source_hash"),
        "summary": _response_summary(run, all_rows, items, audience),
        "categories": _group_response_items(items),
        "unclassified_policy_coverages": unlinked_coverages,
        "unlinked_policy_coverages": unlinked_coverages,
        "review_required_policy_coverages": review_required_coverages,
        "source_link_occurrences": source_occurrences,
        "unresolved_source_link_occurrences": [
            row for row in source_occurrences if row.get("resolution_status") == "unresolved"
        ],
        "held_source_link_occurrences": [
            row for row in source_occurrences if row.get("resolution_status") == "held"
        ],
    }


def list_runs(conn: sqlite3.Connection, *, limit: int = 1000, status: str = "completed") -> dict[str, Any]:
    """보장분석 탭 고객 목록용: 저장된 분석 run과 고객 요약을 최신순으로 반환."""
    previous_row_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        ensure_schema(conn)
        rows = conn.execute(
            """
            SELECT r.*,
                   (SELECT COUNT(*) FROM coverage_analysis a WHERE a.run_id = r.id) AS items_count
            FROM coverage_analysis_runs r
            WHERE (? = '' OR r.status = ?)
            ORDER BY r.completed_at DESC, r.created_at DESC
            LIMIT ?
            """,
            (status or "", status or "", limit),
        ).fetchall()

        runs: list[dict[str, Any]] = []
        for row in rows:
            customer = repo.get_customer(conn, row["customer_id"]) or {}
            runs.append({
                "id": row["id"],
                "run_id": row["id"],
                "customer_id": row["customer_id"],
                "customer_name": customer.get("name") or "",
                "customer_phone": customer.get("phone"),
                "customer_birth_date": customer.get("birth_date"),
                "customer": {
                    "id": row["customer_id"],
                    "name": customer.get("name") or "",
                    "phone": customer.get("phone"),
                    "birth_date": customer.get("birth_date"),
                },
                "status": row["status"],
                "mode": row["mode"],
                "items_count": row["items_count"],
                "summary": row["summary_customer"],
                "started_at": row["started_at"],
                "completed_at": row["completed_at"],
                "created_at": row["created_at"],
            })
        return {"runs": runs}
    finally:
        conn.row_factory = previous_row_factory


def _response_summary(run: sqlite3.Row, all_rows: list[dict[str, Any]], items: list[dict[str, Any]], audience: str) -> dict[str, Any]:
    counts = {k: 0 for k in ["충분", "부족", "미가입", "확인필요"]}
    pcounts = {k: 0 for k in ["최우선", "중요", "선택", "표시제외"]}
    for row in all_rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
        pcounts[row["priority"]] = pcounts.get(row["priority"], 0) + 1
    return {
        "overall": run["summary_customer"] if audience == "customer" else (run["summary_internal"] or run["summary_customer"]),
        "total_items": len(all_rows),
        "displayed_items": len(items),
        "counts": counts,
        "priority_counts": pcounts,
    }


def _group_response_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    order = {item["category_group"]: item["display_order"] for item in _COVERAGE_CATALOG}
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        grouped.setdefault(item["category_group"], []).append(item)
    priority_rank = {"최우선": 4, "중요": 3, "선택": 2, "표시제외": 1}
    status_rank = {"미가입": 4, "확인필요": 3, "부족": 2, "충분": 1}
    out = []
    for group, rows in sorted(grouped.items(), key=lambda kv: order.get(kv[0], 999)):
        rows.sort(key=lambda r: r["priority_score"], reverse=True)
        out.append({
            "category_id": rows[0]["category_id"],
            "category_group": group,
            "status_summary": max((r["status"] for r in rows), key=lambda s: status_rank.get(s, 0)),
            "max_priority": max((r["priority"] for r in rows), key=lambda p: priority_rank.get(p, 0)),
            "items": rows,
        })
    return out


def _normalize_observed_summary(value: Any) -> list[dict[str, Any]]:
    """검수된 PDF 표준항목 집계를 일회성 분석 입력으로 정규화한다."""
    if not isinstance(value, list):
        return []
    from .policy_coverages import infer_amount_status, parse_amount
    from .report_money import verified_kb_breakdown, verified_kb_diagnosis

    out: list[dict[str, Any]] = []
    seen: set[tuple[str, int | None, int | None, str]] = set()
    for index, raw in enumerate(value[:500]):
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("standard_name") or raw.get("coverage_name") or raw.get("name") or "").strip()
        source_name = str(raw.get("source_coverage_name") or raw.get("name") or name).strip()
        if not name:
            continue
        amount_raw = raw.get("amount", raw.get("current_amount", raw.get("current")))
        amount_text = str(raw.get("amount_text") if raw.get("amount_text") is not None else amount_raw if amount_raw is not None else "")
        if isinstance(amount_raw, (int, float)) and not isinstance(amount_raw, bool):
            amount = max(0, int(amount_raw))
        else:
            amount = parse_amount(str(amount_raw or ""))
        amount_status = infer_amount_status(amount, amount_text, raw.get("amount_status"))
        if amount_status in {"unknown_dash", "unknown_blank", "parse_failed"}:
            amount = None
        page_raw = raw.get("source_page")
        try:
            page = int(page_raw) if page_raw is not None else None
        except (TypeError, ValueError):
            page = None
        source_goal = raw.get("recommended_amount")
        if type(source_goal) is not int or source_goal < 0:
            source_goal = None
        semantic_key = (_compact(source_name if raw.get("report_format") else name), page, amount, amount_status)
        if semantic_key in seen:
            continue
        seen.add(semantic_key)
        status = str(raw.get("source_status") or raw.get("status") or "").strip() or None
        diagnosis = verified_kb_diagnosis(raw.get("kb_diagnosis"), source_goal, status) if raw.get("report_format") == "KB" else None
        breakdown = verified_kb_breakdown(raw.get("kb_breakdown"), amount) if raw.get("report_format") == "KB" else None
        out.append({
            "id": f"observed-summary:{index}:{page or 0}:{_compact(name)}",
            "policy_id": None,
            "insurer": "통합보장분석",
            "standard_name": name,
            "source_coverage_name": source_name,
            "report_format": raw.get("report_format"),
            "source_table": raw.get("source_table"),
            "source_row": raw.get("source_row"),
            "recommendation_page": raw.get("recommendation_page"),
            "source_status": status,
            **({"kb_diagnosis": diagnosis} if diagnosis and amount in (None, diagnosis["current"]) else {}),
            **({"kb_breakdown": breakdown} if breakdown else {}),
            "recommended_amount": source_goal,
            "recommended_amount_text": raw.get("recommended_amount_text"),
            "rider_name": source_name,
            "amount": amount,
            "amount_text": amount_text,
            "amount_status": amount_status,
            "raw_text": str(raw.get("raw_text") or ""),
            "source_page": page,
        })
    return out


def recalculate(conn: sqlite3.Connection, customer_id: str, body: dict[str, Any] | None = None) -> Optional[dict[str, Any]]:
    body = body or {}
    observed_coverages = _normalize_observed_summary(body.get("observed_summary"))
    profile = dict(body.get("profile") or {})
    if body.get("source"):
        profile["source"] = str(body["source"])
    if body.get("source_hash"):
        profile["source_hash"] = str(body["source_hash"])
    result = analyze(
        conn,
        customer_id,
        audience=body.get("audience") or "internal",
        persist=bool(body.get("persist", True)),
        force_recalculate=bool(body.get("force", True)),
        profile=profile,
        mode=body.get("mode") or "full",
        observed_coverages=observed_coverages,
        schema_ready=bool(body.get("_schema_ready", False)),
    )
    if result is None:
        return None
    return {
        "run_id": result["run_id"],
        "customer_id": customer_id,
        "status": "completed",
        "mode": body.get("mode") or "full",
        "started_at": _now(),
        "completed_at": _now(),
        "items_count": len(result["coverage_items"]),
        "observed_summary_count": len(observed_coverages),
        "links": {"result": f"/customers/{customer_id}/coverage-analysis?run_id={result['run_id']}"},
    }


def patch_item(conn: sqlite3.Connection, customer_id: str, coverage_id: str, patch: dict[str, Any]) -> Optional[dict[str, Any]]:
    ensure_schema(conn)
    row = conn.execute(
        "SELECT * FROM coverage_analysis WHERE id = ? AND customer_id = ?", (coverage_id, customer_id)
    ).fetchone()
    if row is None:
        return None
    allowed = {
        "internal_memo", "recommended_amount", "current_amount", "customer_display",
        "override_reason", "customer_summary", "status", "priority", "reviewed_by",
    }
    changed = {k: v for k, v in (patch or {}).items() if k in allowed}
    if not changed:
        return _row_to_item(row, audience="internal")
    recommended = int(changed.get("recommended_amount", row["recommended_amount"]) or 0)
    current = int(changed.get("current_amount", row["current_amount"]) or 0)
    if "current_amount" in changed:
        changed["amount_status"] = "explicit_zero" if current == 0 else "known"
    if not {"recommended_amount", "current_amount", "status"}.intersection(changed):
        changed["status"] = row["status"]
    if _unconfirmed_amount(changed.get("amount_status", row["amount_status"]), changed.get("status", row["status"])):
        changed.setdefault("status", "확인필요")
        changed.update(gap_amount=0, coverage_ratio=0, gap_ratio=0)
    elif "recommended_amount" in changed or "current_amount" in changed or "status" not in changed:
        status, gap, coverage_ratio, gap_ratio = _compute_status(recommended, current, False)
        changed.setdefault("status", status)
        changed["gap_amount"] = gap
        changed["coverage_ratio"] = round(coverage_ratio, 4)
        changed["gap_ratio"] = round(gap_ratio, 4)
    else:
        gap = max(recommended - current, 0)
        changed["gap_amount"] = gap
        changed["coverage_ratio"] = round(current / recommended, 4) if recommended else 0
        changed["gap_ratio"] = round(gap / recommended, 4) if recommended else 0
    if "priority" not in changed:
        item = {
            "base_weight": _base_weight(row["category_group"], row["coverage_name"]),
            "category_group": row["category_group"],
            "coverage_name": row["coverage_name"],
        }
        score, priority_value = _calculate_priority(item, changed["status"], changed["gap_ratio"], {}, {})
        changed["priority_score"] = score
        changed["priority"] = priority_value
    if "customer_display" in changed:
        changed["customer_display"] = 1 if changed["customer_display"] else 0
    changed["manual_override"] = 1
    changed["reviewed_at"] = _now()
    changed["updated_at"] = _now()
    sets = ", ".join(f"{k} = ?" for k in changed)
    conn.execute(f"UPDATE coverage_analysis SET {sets} WHERE id = ? AND customer_id = ?", [*changed.values(), coverage_id, customer_id])
    conn.commit()
    updated = conn.execute("SELECT * FROM coverage_analysis WHERE id = ?", (coverage_id,)).fetchone()
    return _row_to_item(updated, audience="internal")
