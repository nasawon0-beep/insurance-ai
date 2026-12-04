import { useEffect, useRef, useState } from "react";
import { COVERAGE_CATALOG } from "./coverageCatalog";

export type ReportRow = {
  standard_name: string;
  source_coverage_name: string;
  amount: number | null;
  amount_text: string;
  recommended_amount: number | null;
  source_status: string | null;
  source_page: number | null;
  recommendation_page?: number | null;
  report_format?: string;
  kb_diagnosis?: {page: number; current: number; difference: number};
  kb_breakdown?: Record<string, number>;
};

const key = (name: string) => name.replace(/\s+/g, "");
const catalogue = new Map(COVERAGE_CATALOG.map(item => [key(item.name), item]));
const won = (n: number | null | undefined) => n == null ? "확인 필요" : n.toLocaleString("ko-KR") + "원";
const gap = (goal: number | null | undefined, current: number | null) =>
  goal == null || current == null ? null : Math.max(0, goal - current);

export function InsuranceAmounts({ amounts }: { amounts?: Record<string, number> }) {
  if (!amounts || !Object.keys(amounts).length) return null;
  return <details><summary>보험 구분별 금액</summary>
    {Object.entries(amounts).map(([label, n]) => <div key={label}>{label} {won(n)}</div>)}
  </details>;
}

function groupOf(row: ReportRow) {
  const name = row.source_coverage_name;
  if (/간병|간호/.test(name)) return name.includes("장기요양") ? "치매·장기요양" : "간병·간호 일당";
  if (/장해/.test(name)) return "후유장해";
  if (/치매/.test(name)) return "치매·장기요양";
  if (/치아|보철|보존/.test(name)) return "치아";
  if (/골절|화상/.test(name)) return "골절·화상";
  if (/비급여실손/.test(name)) return "실손의료비";
  if (/가족\/일상\/자녀배상/.test(name)) return "법률 / 배상책임";
  if (name.startsWith("벌금")) return "운전자";
  if (name === "고액암") return "암";
  return catalogue.get(key(row.standard_name))?.category ?? "기타";
}

export function ReportCoverageTable({ rows, sourceHash }: { rows: ReportRow[]; sourceHash?: string | null }) {
  const [group, setGroup] = useState("");
  const [search, setSearch] = useState("");
  const [pdf, setPdf] = useState<File | null>(null);
  const [url, setUrl] = useState("");
  const [page, setPage] = useState<number | null>(null);
  const [pdfMessage, setPdfMessage] = useState("");
  const selection = useRef(0);
  useEffect(() => {
    if (!pdf) { setUrl(""); return; }
    const localUrl = URL.createObjectURL(pdf);
    setUrl(localUrl);
    return () => URL.revokeObjectURL(localUrl);
  }, [pdf]);
  const attach = async (file?: File) => {
    if (!file) return;
    const id = ++selection.current;
    setPdf(null);
    setPage(null);
    setPdfMessage("원본 확인 중…");
    try {
      const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
      if (selection.current !== id) return;
      const hash = Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, "0")).join("");
      if (hash !== sourceHash) { setPdfMessage("분석에 사용한 원본 PDF를 선택해 주세요."); return; }
      setPdf(file);
      setPdfMessage("원본이 일치합니다. 표에서 확인할 쪽을 선택하세요.");
    } catch {
      if (selection.current === id) setPdfMessage("파일을 읽을 수 없습니다. 원본 PDF를 다시 선택해 주세요.");
    }
  };
  const pageLink = (number: number, label: string) => url
    ? <button type="button" onClick={() => setPage(number)}>{label}</button>
    : label;
  const groups = Array.from(new Set(rows.map(groupOf)));
  const active = groups.includes(group) ? group : "";
  const visible = rows.filter(r => (!active || groupOf(r) === active) && key(r.source_coverage_name).includes(key(search)));
  if (!rows.length) return null;
  return <details className="report-coverage">
    <summary>
      <strong>{rows[0].report_format || "보험사"} 보장분석 원본</strong>
      <span className="report-count">담보 {rows.length}개</span>
      <span className="report-toggle"><span className="when-closed">펼쳐보기</span><span className="when-open">접기</span></span>
    </summary>
    <div className="report-body">
    {rows.some(r => r.report_format === "KB" && !r.kb_diagnosis && r.amount == null && r.recommendation_page) &&
      <p>진단표 금액이 저장되지 않은 항목이 있습니다. 자료분석의 ‘보장분석서 PDF’에서 원본을 다시 분석해 주세요.</p>}
    {sourceHash && <div><label>원본 PDF 연결 <input type="file" accept="application/pdf,.pdf" onChange={e => {
      const f = e.currentTarget.files?.[0]; e.currentTarget.value = ""; void attach(f);
    }} /></label><span role="status">{pdfMessage}</span></div>}
    {url && page && <div><button type="button" onClick={() => setPage(null)}>원본 닫기</button>
      <iframe className="report-source-pdf" key={page} title={`원본 PDF ${page}쪽`} src={`${url}#page=${page}`} /></div>}
    <label>분류 <select value={active} onChange={event => setGroup(event.target.value)}>
      <option value="">전체</option>{groups.map(g => <option key={g}>{g}</option>)}</select></label>
    <label>담보명 <input type="search" value={search} onChange={event => setSearch(event.target.value)} /></label>
    <span aria-live="polite">{visible.length} / {rows.length}개</span>
    <div className="report-coverage-scroll"><table><thead><tr>
      <th>원문 담보</th><th>가입금액</th><th>보험사 권장</th><th>보험사 기준 부족액</th>
      <th>원문 판정</th><th>모아둠 기본 권장</th><th>기본 기준 부족액</th><th>PDF 근거</th>
    </tr></thead><tbody>{visible.map((r,i) => {
      const appGoal = catalogue.get(key(r.standard_name))?.recommended;
      const current = r.amount ?? r.kb_diagnosis?.current ?? null;
      return <tr key={r.source_coverage_name + ":" + i}><th scope="row">{r.source_coverage_name}</th>
        <td>{current == null ? (r.amount_text || "공란") + " · 금액 확인 필요" : won(current)}
          {r.amount == null && r.kb_diagnosis && <small> · 진단표 기준 (요약표 {r.amount_text || "공란"})</small>}
          <InsuranceAmounts amounts={r.kb_breakdown} /></td>
        <td>{won(r.recommended_amount)}</td><td>{won(r.kb_diagnosis ? Math.max(0, -r.kb_diagnosis.difference) : gap(r.recommended_amount, current))}</td>
        <td>{r.source_status || "확인 필요"}</td><td>{appGoal == null ? "대응 기준 없음" : won(appGoal)}</td>
        <td>{appGoal == null ? "—" : won(gap(appGoal,current))}</td>
        <td>{r.source_page ? pageLink(r.source_page, r.source_page+"쪽") : "확인 필요"}{r.recommendation_page && r.recommendation_page !== r.source_page ? <> · {pageLink(r.recommendation_page, "진단 "+r.recommendation_page+"쪽")}</> : ""}</td>
      </tr>;
    })}</tbody></table></div>
    {visible.length === 0 && <p role="status">검색 조건에 맞는 담보가 없습니다.</p>}
    </div>
  </details>;
}
