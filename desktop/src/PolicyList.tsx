import { useEffect, useRef, useState } from "react";
import { groupByCategory } from "./coverageCategories";
import { InsuranceAmounts } from "./ReportCoverageTable";
import { normalizeCoverageRows, parseCoverageJson, type CoverageRow } from "./coverageRows";
import { describePolicySaveFailure, hasOlderReportContracts, isAggregateSummaryPolicy } from "./coverageDocument";

export { normalizeCoverageRows } from "./coverageRows";
export type { CoverageRow } from "./coverageRows";

// 보험 문서(가입제안서 1건 / 보장분석 N건)에서 뽑은 계약을 검토·저장하는 공용 UI + 저장 헬퍼.
export type PolicyCoverageDraft = {
  policy_id?: string | null;
  source_document_id?: string | null;
  source_file_name?: string | null;
  source_hash?: string | null;
  source_page?: number | null;
  insurer?: string | null;
  product_name?: string | null;
  rider_no?: string | null;
  coverage_type?: string | null;
  rider_name?: string | null;
  standard_name?: string | null;
  amount?: number | null;
  amount_text?: string | null;
  start_date?: string | null;
  end_date?: string | null;
  confidence?: number | null;
  raw_text?: string | null;
  source_occurrence_key?: string | null;
  source_table?: number | null;
  source_row?: number | null;
  amount_status?: string | null;
  rider_premium?: number | null;
  rider_premium_text?: string | null;
  coverage_period_text?: string | null;
  payment_period_text?: string | null;
  renewal_status?: string | null;
  document_status?: string | null;
};
export type PolicyDraft = Record<string, string | number | boolean | null | PolicyCoverageDraft[] | undefined>;

// 계약자(피보험자)와의 관계 드롭다운. "" = 본인계약(계약자 = 피보험자).
export const POLICYHOLDER_RELS = [
  "",
  "본인",
  "배우자",
  "부",
  "모",
  "자녀",
  "형제자매",
  "사업자",
  "기타",
] as const;

// 보험계약 상태: 저장·전송값은 영어 코드(ACTIVE/LAPSED/EXPIRED/CANCELLED) 그대로, 화면 표시만 한글.
export const STATUS_LABEL: Record<string, string> = {
  ACTIVE: "유지중",
  LAPSED: "실효(납입중단)",
  EXPIRED: "만기종료",
  CANCELLED: "해지",
};

function Field({
  label,
  value,
  width,
  onChange,
}: {
  label: string;
  value: unknown;
  width: number;
  onChange: (v: string | null) => void;
}) {
  return (
    <label style={{ fontSize: 10, color: "#555" }}>
      {label}
      <input
        style={{ display: "block", padding: 3, width, fontSize: 12 }}
        value={(value as string) ?? ""}
        onChange={(e) => onChange(e.target.value || null)}
      />
    </label>
  );
}

export function PolicyList({
  policies,
  checked,
  docType,
  onToggle,
  onEdit,
}: {
  policies: PolicyDraft[];
  checked: boolean[];
  docType?: string;
  onToggle: (i: number, v: boolean) => void;
  onEdit: (i: number, patch: PolicyDraft) => void;
}) {
  const [expandedCoverageIndex, setExpandedCoverageIndex] = useState<number | null>(null);
  const [coverageViewMode, setCoverageViewMode] = useState<"cards" | "modal">("cards");
  const [modalCoverageIndex, setModalCoverageIndex] = useState<number | null>(null);
  const modalRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (modalCoverageIndex == null) return;
    const previous = document.activeElement as HTMLElement | null;
    const dialog = modalRef.current;
    if (!dialog) return;
    const focusable = () => Array.from(dialog.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]'));
    focusable()[0]?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setModalCoverageIndex(null);
      }
      if (event.key === "Tab") {
        const items = focusable();
        const first = items[0];
        const last = items[items.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault(); last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault(); first?.focus();
        }
      }
    };
    dialog.addEventListener("keydown", onKey);
    return () => { dialog.removeEventListener("keydown", onKey); previous?.focus(); };
  }, [modalCoverageIndex]);
  if (!policies.length) return null;
  const label = docType === "보장분석" ? "보유 보험계약" : "보험계약";
  const modalPolicy = modalCoverageIndex == null ? null : policies[modalCoverageIndex];
  const modalCoverages = Array.isArray(modalPolicy?.policy_coverages) ? modalPolicy.policy_coverages : [];
  return (
    <div style={{ margin: "8px 0", padding: "8px 10px", background: "#eef4ff", borderRadius: 6, maxWidth: 640 }}>
      <div style={{ fontSize: 13, fontWeight: 600 }}>
        📋 {label} {policies.length}건 — 체크한 계약을 고객 가입목록에 추가
      </div>
      <div style={{ fontSize: 11, color: "#888", margin: "2px 0 6px" }}>
        보험사나 상품명 중 하나는 있어야 저장됩니다.
      </div>
      <div style={{ display: "flex", gap: 6, alignItems: "center", marginBottom: 8, fontSize: 11, color: "#475569" }}>
        <span>담보 보기 방식</span>
        <button type="button" onClick={() => setCoverageViewMode("cards")} style={{ fontSize: 11, fontWeight: coverageViewMode === "cards" ? 700 : 400 }}>
          카드 그리드
        </button>
        <button type="button" onClick={() => setCoverageViewMode("modal")} style={{ fontSize: 11, fontWeight: coverageViewMode === "modal" ? 700 : 400 }}>
          팝업으로 보기
        </button>
      </div>
      {modalPolicy && modalCoverages.length > 0 && (
        <div
          role="dialog"
          ref={modalRef}
          aria-modal="true"
          aria-label="계약별 담보 목록"
          style={{ position: "fixed", inset: 0, zIndex: 1000, background: "rgba(15,23,42,0.45)", display: "flex", alignItems: "center", justifyContent: "center", padding: 20 }}
          onClick={() => setModalCoverageIndex(null)}
        >
          <div style={{ width: "min(920px, 96vw)", maxHeight: "82vh", overflow: "auto", background: "var(--color-bg-surface)", color: "var(--color-text-primary)", borderRadius: 12, boxShadow: "0 20px 60px rgba(0,0,0,0.25)", padding: 18 }} onClick={(e) => e.stopPropagation()}>
            <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 12, marginBottom: 12 }}>
              <div>
                <div style={{ fontSize: 16, fontWeight: 700 }}>계약별 담보 {modalCoverages.length}건</div>
                <div style={{ fontSize: 12, color: "var(--color-text-secondary)", marginTop: 3 }}>
                  {String(modalPolicy.insurer ?? "-")} · {String(modalPolicy.product_name ?? "-")}
                </div>
              </div>
              <button type="button" onClick={() => setModalCoverageIndex(null)} style={{ fontSize: 12 }}>닫기</button>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 8 }}>
              {modalCoverages.map((coverage, ci) => (
                <div key={`${coverage.rider_name ?? "coverage"}-${ci}`} style={{ border: "1px solid var(--color-border-default)", borderRadius: 8, padding: 10, background: "var(--color-bg-base)" }}>
                  <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 6 }}>{coverage.rider_name || coverage.standard_name || "담보명 미확인"}</div>
                  <div style={{ fontSize: 12, color: "var(--color-text-secondary)" }}>가입금액: {coverage.amount_text || (coverage.amount != null ? coverage.amount.toLocaleString() : "-")}</div>
                  <div style={{ fontSize: 12, color: "var(--color-text-secondary)" }}>기간: {coverage.start_date || "-"} ~ {coverage.end_date || "-"}</div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
      {policies.map((p, i) => (
        <div
          key={i}
          style={{
            display: "flex",
            gap: 6,
            alignItems: "flex-start",
            padding: "5px 0",
            borderTop: i ? "1px solid #dbe4f5" : undefined,
          }}
        >
          <input
            type="checkbox"
            checked={checked[i] ?? true}
            onChange={(e) => onToggle(i, e.target.checked)}
            style={{ marginTop: 4 }}
          />
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", flex: 1, alignItems: "flex-end" }}>
            <Field label="보험사" value={p.insurer} width={100} onChange={(x) => onEdit(i, { insurer: x })} />
            <Field label="상품명" value={p.product_name} width={240} onChange={(x) => onEdit(i, { product_name: x })} />
            <Field label="증권번호" value={p.policy_number} width={120} onChange={(x) => onEdit(i, { policy_number: x })} />
            {p.identity_review_required === true && !p.policy_number && <small>계약 연결 보류 · 증권번호 확인 후 선택</small>}
            <Field label={p.payment_cycle === "MONTHLY" ? "월보험료(원)" : p.payment_cycle === "YEARLY" ? "연보험료(원)" : p.payment_cycle === "SINGLE" ? "일시납 보험료(원)" : "보험료(원)"} value={p.premium_won} width={90} onChange={(x) => onEdit(i, { premium_won: x })} />
            <Field label="보험기간" value={p.insured_period} width={80} onChange={(x) => onEdit(i, { insured_period: x })} />
            <Field label="납입" value={p.payment_period} width={90} onChange={(x) => onEdit(i, { payment_period: x })} />
            <Field
              label="계약자 (피보험자와 다르면)"
              value={p.policyholder_name}
              width={120}
              onChange={(x) => onEdit(i, { policyholder_name: x })}
            />
            <label style={{ fontSize: 10, color: "#555" }}>
              관계
              <select
                style={{ display: "block", padding: 3, fontSize: 12 }}
                value={(p.policyholder_rel as string) ?? ""}
                onChange={(e) => onEdit(i, { policyholder_rel: e.target.value || null })}
              >
                {POLICYHOLDER_RELS.map((r) => (
                  <option key={r} value={r}>
                    {r || "—"}
                  </option>
                ))}
              </select>
            </label>
            <label style={{ fontSize: 10, color: "#555", display: "flex", alignItems: "center", gap: 3, paddingBottom: 4 }}>
              <input
                type="checkbox"
                checked={p.is_own !== false}
                onChange={(e) => onEdit(i, { is_own: e.target.checked })}
              />
              내 계약
            </label>
            {Array.isArray(p.policy_coverages) && p.policy_coverages.length > 0 && (
              <div style={{ flexBasis: "100%", fontSize: 11, color: "#475569", background: "#fff", border: "1px solid #dbe4f5", borderRadius: 4, padding: "6px 8px" }}>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                  <span>
                    담보 원장 {p.policy_coverages.length}건 검출 · 예: {p.policy_coverages.slice(0, 3).map((c) => `${c.rider_name ?? "담보"} ${c.amount_text ?? ""}`).join(" / ")}
                  </span>
                  {coverageViewMode === "modal" ? (
                    <button type="button" onClick={() => setModalCoverageIndex(i)} style={{ fontSize: 11 }}>
                      팝업 열기
                    </button>
                  ) : (
                    <button type="button" onClick={() => setExpandedCoverageIndex(expandedCoverageIndex === i ? null : i)} style={{ fontSize: 11 }}>
                      {expandedCoverageIndex === i ? "담보 접기" : "카드 펼치기"}
                    </button>
                  )}
                </div>
                {coverageViewMode === "cards" && expandedCoverageIndex === i && (
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))", gap: 6, marginTop: 8, maxHeight: 260, overflow: "auto", paddingRight: 2 }}>
                    {p.policy_coverages.map((coverage, ci) => (
                      <div key={`${coverage.rider_name ?? "coverage"}-${ci}`} style={{ border: "1px solid #e2e8f0", borderRadius: 6, padding: 7, background: "#f8fafc" }}>
                        <div style={{ fontWeight: 700, color: "#1e293b", marginBottom: 4 }}>{coverage.rider_name || coverage.standard_name || "담보명 미확인"}</div>
                        <div>가입금액: {coverage.amount_text || (coverage.amount != null ? coverage.amount.toLocaleString() : "-")}</div>
                        <div>기간: {coverage.start_date || "-"} ~ {coverage.end_date || "-"}</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}

const STATUS_STYLE: Record<string, { bg: string; fg: string }> = {
  미가입: { bg: "#eef0f1", fg: "#6b767e" },
  부족: { bg: "#fbe8e6", fg: "#c93327" },
  충분: { bg: "#e7ecfb", fg: "#2352cc" },
};

function parseCoverageAmount(value: string | null): number {
  const amount = Number(String(value ?? "").replace(/[^\d]/g, ""));
  return Number.isFinite(amount) ? amount : 0;
}

function recalculateCoveragePct(row: CoverageRow): CoverageRow {
  const current = parseCoverageAmount(row.current);
  const recommended = parseCoverageAmount(row.recommended);
  const pct = recommended > 0 ? Math.round((current / recommended) * 100) : 0;
  return { ...row, pct };
}

/** 보장분석서의 '보장현황'을 표로. 미가입 → 부족 → 충분 순으로 정렬해서 보여준다. */
export function CoverageTable({ rows }: { rows: CoverageRow[] }) {
  if (!rows.length) return null;
  const order: Record<string, number> = { 미가입: 0, 부족: 1, 충분: 2 };
  const sorted = [...rows].sort(
    (a, b) => (order[a.status] ?? 3) - (order[b.status] ?? 3) || a.pct - b.pct,
  );
  const groups = groupByCategory(sorted);
  const showKB = sorted.some(r => r.report_format === "KB");
  const gap = sorted.filter((r) => r.status !== "충분").length;
  return (
    <div style={{ margin: "8px 0", maxWidth: 640 }}>
      <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 4 }}>
        📊 보장현황 <span style={{ fontWeight: 400, color: "#888" }}>({rows.length}개 항목 · 보완 필요 {gap})</span>
      </div>
      {groups.map((group) => (
        <div key={group.title} style={{ marginTop: 8 }}>
          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 3 }}>
            {group.title} ({group.rows.length}개)
          </div>
          <div style={{ overflowX: "auto" }}>
            <table style={{ borderCollapse: "collapse", fontSize: 12, width: "100%" }}>
          <thead>
            <tr style={{ background: "var(--color-bg-hover)", textAlign: "left" }}>
              <th style={{ padding: "4px 8px" }}>항목</th>
              <th style={{ padding: "4px 8px" }}>상태</th>
              <th style={{ padding: "4px 8px", textAlign: "right" }}>충족률</th>
              <th style={{ padding: "4px 8px", textAlign: "right" }}>현재 보장</th>
              <th style={{ padding: "4px 8px", textAlign: "right" }}>권장</th>
              {showKB && <th style={{ padding: "4px 8px", textAlign: "right" }}>보험사 기준 부족액</th>}
            </tr>
          </thead>
          <tbody>
            {group.rows.map((r, i) => {
              const s = STATUS_STYLE[r.status] ?? { bg: "#eee", fg: "#555" };
              return (
                <tr key={i} style={{ borderTop: "1px solid var(--color-border-default)" }}>
                  <td style={{ padding: "4px 8px" }}>{r.name}</td>
                  <td style={{ padding: "4px 8px" }}>
                    <span style={{ background: s.bg, color: s.fg, borderRadius: 4, padding: "1px 6px", fontWeight: 600 }}>
                      {r.status}
                    </span>
                  </td>
                  <td style={{ padding: "4px 8px", textAlign: "right", color: s.fg }}>{r.pct == null || r.status === "확인필요" ? "—" : r.pct + "%"}</td>
                  <td style={{ padding: "4px 8px", textAlign: "right" }}>{r.current ?? "-"}<InsuranceAmounts amounts={r.kb_breakdown} /></td>
                  <td style={{ padding: "4px 8px", textAlign: "right", color: "var(--color-text-secondary)" }}>{r.recommended ?? "-"}</td>
                  {showKB && <td style={{ padding: "4px 8px", textAlign: "right" }}>
                    {r.shortage_amount == null ? "확인 필요" : r.shortage_amount.toLocaleString("ko-KR") + "원"}
                    {r.recommendation_page && <small> · 진단 {r.recommendation_page}쪽</small>}
                  </td>}
                </tr>
              );
            })}
          </tbody>
            </table>
          </div>
        </div>
      ))}
    </div>
  );
}

export function CoverageTableEditable({
  rows,
  onCommit,
}: {
  rows: CoverageRow[];
  onCommit: (rows: CoverageRow[]) => void | Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<CoverageRow[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  if (!rows.length) return null;

  const startEditing = () => {
    setDraft(rows.map((row) => ({ ...row })));
    setErr(null);
    setEditing(true);
  };
  const update = (index: number, patch: Partial<CoverageRow>) => {
    setDraft((current) => current.map((row, i) => {
      if (i !== index) return row;
      const next = { ...row, ...patch };
      return patch.current !== undefined || patch.recommended !== undefined ? recalculateCoveragePct(next) : next;
    }));
  };
  const save = async () => {
    setErr(null);
    setSaving(true);
    try {
      const normalized = normalizeCoverageRows(draft);
      await onCommit(normalized);
      setEditing(false);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  if (!editing) {
    return (
      <div style={{ margin: "8px 0", maxWidth: 640 }}>
        <div style={{ display: "flex", justifyContent: "flex-end", alignItems: "center" }}>
          <button style={{ fontSize: 12, color: "#2563eb" }} onClick={startEditing}>편집</button>
        </div>
        <CoverageTable rows={rows} />
      </div>
    );
  }

  return (
    <div style={{ margin: "8px 0", maxWidth: 640 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
        <div style={{ fontSize: 13, fontWeight: 600 }}>📊 보장현황</div>
        <div style={{ display: "flex", gap: 4 }}>
          <button style={{ fontSize: 12, color: "#2563eb" }} onClick={save} disabled={saving}>저장</button>
          <button style={{ fontSize: 12 }} onClick={() => { setEditing(false); setErr(null); }}>취소</button>
        </div>
      </div>
      {err && <div style={{ color: "#b00", fontSize: 12, marginBottom: 4 }}>{err}</div>}
      <div style={{ overflowX: "auto" }}>
        <table style={{ borderCollapse: "collapse", fontSize: 12, width: "100%" }}>
          <thead>
            <tr style={{ background: "var(--color-bg-hover)", textAlign: "left" }}>
              <th style={{ padding: "4px 8px" }}>항목</th>
              <th style={{ padding: "4px 8px" }}>상태</th>
              <th style={{ padding: "4px 8px", textAlign: "right" }}>충족률</th>
              <th style={{ padding: "4px 8px", textAlign: "right" }}>현재 보장</th>
              <th style={{ padding: "4px 8px", textAlign: "right" }}>권장</th>
              <th style={{ padding: "4px 8px" }} />
            </tr>
          </thead>
          <tbody>
            {draft.map((row, i) => {
              const statuses = ["미가입", "부족", "충분"];
              if (!statuses.includes(row.status)) statuses.push(row.status);
              const input = { padding: 3, fontSize: 12, width: "100%", boxSizing: "border-box" as const };
              return (
                <tr key={i} style={{ borderTop: "1px solid #e3e8f0" }}>
                  <td style={{ padding: "4px 8px" }}><input type="text" style={input} value={row.name} onChange={(e) => update(i, { name: e.target.value })} /></td>
                  <td style={{ padding: "4px 8px" }}>
                    <select style={{ ...input, width: "auto" }} value={row.status} onChange={(e) => update(i, { status: e.target.value })}>
                      {statuses.map((status) => <option key={status} value={status}>{status}</option>)}
                    </select>
                  </td>
                  <td style={{ padding: "4px 8px", textAlign: "right" }}>{row.pct}%</td>
                  <td style={{ padding: "4px 8px" }}><input type="text" style={input} value={row.current ?? ""} onChange={(e) => update(i, { current: e.target.value })} /></td>
                  <td style={{ padding: "4px 8px" }}><input type="text" style={input} value={row.recommended ?? ""} onChange={(e) => update(i, { recommended: e.target.value })} /></td>
                  <td style={{ padding: "4px 8px" }}><button style={{ fontSize: 12, color: "#b00" }} onClick={() => setDraft((current) => current.filter((_, j) => j !== i))}>삭제</button></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <button
        style={{ marginTop: 6, fontSize: 12, color: "#2563eb" }}
        onClick={() => setDraft((current) => [...current, { name: "", status: "미가입", pct: 0, current: null, recommended: null }])}
      >
        + 담보 행 추가
      </button>
    </div>
  );
}

function CoverageCorruptNotice() {
  return (
    <div style={{ color: "#b00", fontSize: 12, margin: "6px 0" }}>
      저장된 보장분석 데이터를 읽을 수 없습니다 (형식 손상). 분석을 다시 실행하거나 표를 새로 만들어 주세요.
    </div>
  );
}

/** 저장된 consultation.coverage_json(문자열) → 표. 손상 시 그 사실을 표시한다. */
export function CoverageTableSafe({ json }: { json: string | null }) {
  const { rows, corrupt } = parseCoverageJson(json);
  if (corrupt) return <CoverageCorruptNotice />;
  return Array.isArray(rows) && rows.length ? <CoverageTable rows={rows} /> : null;
}

export function CoverageTableEditableSafe({
  json,
  onCommit,
}: {
  json: string | null;
  onCommit: (rows: CoverageRow[]) => void | Promise<void>;
}) {
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { rows, corrupt } = parseCoverageJson(json);

  if (corrupt) return <CoverageCorruptNotice />;
  if (!json) return null;

  if (!rows.length) {
    const create = async () => {
      setErr(null);
      setBusy(true);
      try {
        await onCommit([{ name: "", status: "미가입", pct: 0, current: null, recommended: null }]);
      } catch (e) {
        setErr(e instanceof Error ? e.message : String(e));
      } finally {
        setBusy(false);
      }
    };
    return (
      <div style={{ margin: "6px 0" }}>
        <button style={{ fontSize: 12, color: "#2563eb" }} onClick={create} disabled={busy}>
          + 보장현황 표 만들기
        </button>
        {err && <div style={{ color: "#b00", fontSize: 12, marginTop: 4 }}>{err}</div>}
      </div>
    );
  }
  return <CoverageTableEditable rows={rows} onCommit={onCommit} />;
}

/** 체크된 계약들을 고객 가입목록(POST /customers/{cid}/policies)에 등록. 실패해도 나머지는 진행. */
export async function savePolicies(
  api: (path: string, init: RequestInit) => Promise<unknown>,
  cid: string,
  policies: PolicyDraft[],
  checked: boolean[],
): Promise<{ saved: number; err?: string; failures: Array<{ index: number; label: string; error: string }>; coverageSaved: number; coverageLinkFailed: number }> {
  let saved = 0;
  let coverageSaved = 0;
  let coverageLinkFailed = 0;
  let err: string | undefined;
  const failures: Array<{ index: number; label: string; error: string }> = [];
  let existingPolicies: any[] = [];
  let loadedExistingPolicies = false;
  try {
    const detail = await api(`/customers/${cid}`, {});
    loadedExistingPolicies = Array.isArray((detail as any)?.policies);
    existingPolicies = Array.isArray((detail as any)?.policies) ? (detail as any).policies : [];
  } catch {
    // 계약 목록 선조회 실패는 실제 저장 요청에서 오류를 표면화하도록 계속 진행한다.
  }
  const key = (value: unknown) => String(value ?? "").replace(/\s+/g, "").toLowerCase();
  for (let i = 0; i < policies.length; i++) {
    if (checked[i] === false) continue;
    const p = policies[i];
    if (isAggregateSummaryPolicy(p)) continue;
    const label = (`${p.insurer ?? ""} ${p.product_name ?? ""}`).trim() || `${i + 1}번째 계약`;
    if (!p.insurer && !p.product_name && !p.premium_won) continue;
    const prem = Number(String(p.premium_won ?? p.premium ?? "").replace(/[^\d]/g, ""));
    const memo =
      [
        p.insured_period && `보험기간 ${p.insured_period}`,
        p.payment_period && `납입기간 ${p.payment_period}`,
      ]
        .filter(Boolean)
        .join(" · ") || null;
    let createdPolicy = false;
    let savingCoverages = false;
    try {
      if (p.identity_review_required === true && !key(p.policy_number)) {
        throw new Error("계약/차량 식별을 확인할 수 없어 자동 계약 저장을 보류했습니다. 담보 원문은 별도 검토 대상으로 보존됩니다.");
      }
      if (typeof p.source_row === "number" && p.source_hash && !loadedExistingPolicies) {
        throw new Error("기존 계약 목록을 불러올 수 없어 중복 여부를 확인할 수 없습니다. 계약 등록을 다시 시도하세요.");
      }
      // A source hash identifies a document, not an individual contract.
      // Several products, renewals or numbered contracts may share one PDF.
      const startDate = (p.start_date || p.issued_date) as string | undefined;
      const existing = existingPolicies.find((item) => (
        key(item.insurer) === key(p.insurer) &&
        key(item.product_name) === key(p.product_name) &&
        key(item.start_date) === key(startDate) &&
        key(item.policy_number) === key(p.policy_number) &&
        key(item.payment_period) === key(p.payment_period) &&
        key(item.insured_period) === key(p.insured_period) &&
        key(item.document_status ?? "CONFIRMED") === key(p.document_status ?? "CONFIRMED") &&
        (key(p.insurer) !== "" || key(p.product_name) !== "")
      ));
      if (!existing && typeof p.source_row === "number" && !key(p.policy_number)
        && hasOlderReportContracts(p.source_hash, existingPolicies)) {
        throw new Error("같은 PDF로 등록한 기존 계약에 가입일이 없어 계약 추가를 보류했습니다. 별도 계약이면 증권번호를 입력하세요.");
      }
      const created = existing ?? await api(`/customers/${cid}/policies`, {
        method: "POST",
        body: JSON.stringify({
          insurer: p.insurer || null,
          product_name: p.product_name || null,
          policy_number: p.policy_number || null,
          plan_type: (p.plan_type as string) || null,
          premium: prem > 0 ? prem : null,
          payment_cycle: (p.payment_cycle as string) || null,
          start_date: startDate || null,
          end_date: (p.end_date as string) || null,
          // 보험기간/납입기간은 정식 필드로도 보낸다 → 서버가 만기·납입종료일 자동 산출.
          // memo 크램(위 `memo`)은 하위호환용으로 유지.
          insured_period: (p.insured_period as string) || null,
          payment_period: (p.payment_period as string) || null,
          is_own: p.is_own !== false, // 체크 해제(명시적 false)만 아니면 내 계약
          // 계약자(피보험자와 다를 때). 비어있으면 본인계약.
          policyholder_name: (p.policyholder_name as string) || null,
          policyholder_rel: (p.policyholder_rel as string) || null,
          status: "ACTIVE",
          document_status: (p.document_status as string) || "CONFIRMED",
          source_hash: (p.source_hash as string) || null,
          source_document_type: (p.source_document_type as string) || null,
          memo,
        }),
      });
      if (!existing) {
        createdPolicy = true;
        existingPolicies.push(created);
      }
      const policyId = typeof created === "object" && created && "id" in created ? String((created as { id: string }).id) : null;
      const coverages = Array.isArray(p.policy_coverages) ? p.policy_coverages : [];
      if (policyId && coverages.length > 0) {
        savingCoverages = true;
        const coverageResult = await api(`/customers/${cid}/policy-coverages/bulk`, {
          method: "POST",
          body: JSON.stringify({
            review_confirmed: true,
            items: coverages.map((c) => ({ ...c, policy_id: policyId })),
          }),
        }) as { created?: number; skipped_existing?: number; policy_link_failed?: number };
        coverageSaved += Number(coverageResult.created ?? 0) + Number(coverageResult.skipped_existing ?? 0);
        coverageLinkFailed += Number(coverageResult.policy_link_failed ?? 0);
      }
      if (createdPolicy) saved++;
    } catch (e) {
      err = describePolicySaveFailure(e, createdPolicy, savingCoverages);
      failures.push({ index: i, label, error: err });
    }
  }
  return { saved, err, failures, coverageSaved, coverageLinkFailed };
}
