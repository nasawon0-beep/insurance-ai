import { useState } from "react";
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
};

const key = (name: string) => name.replace(/\s+/g, "");
const catalogue = new Map(COVERAGE_CATALOG.map(item => [key(item.name), item]));
const won = (n: number | null | undefined) => n == null ? "확인 필요" : n.toLocaleString("ko-KR") + "원";
const gap = (goal: number | null | undefined, current: number | null) =>
  goal == null || current == null ? null : Math.max(0, goal - current);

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

export function ReportCoverageTable({ rows }: { rows: ReportRow[] }) {
  const [group, setGroup] = useState("");
  const [search, setSearch] = useState("");
  const groups = Array.from(new Set(rows.map(groupOf)));
  const active = groups.includes(group) ? group : "";
  const visible = rows.filter(r => (!active || groupOf(r) === active) && key(r.source_coverage_name).includes(key(search)));
  if (!rows.length) return null;
  return <section className="report-coverage" aria-label="보험사 원본 분석">
    <h3>{rows[0].report_format || "보험사"} 보장분석 원본</h3>
    <label>분류 <select value={active} onChange={event => setGroup(event.target.value)}>
      <option value="">전체</option>{groups.map(g => <option key={g}>{g}</option>)}</select></label>
    <label>담보명 <input type="search" value={search} onChange={event => setSearch(event.target.value)} /></label>
    <span aria-live="polite">{visible.length} / {rows.length}개</span>
    <div className="report-coverage-scroll"><table><thead><tr>
      <th>원문 담보</th><th>가입금액</th><th>보험사 권장</th><th>보험사 기준 부족액</th>
      <th>원문 판정</th><th>모아둠 기본 권장</th><th>기본 기준 부족액</th><th>PDF 근거</th>
    </tr></thead><tbody>{visible.map((r,i) => {
      const appGoal = catalogue.get(key(r.standard_name))?.recommended;
      return <tr key={r.source_coverage_name + ":" + i}><th scope="row">{r.source_coverage_name}</th>
        <td>{r.amount == null ? (r.amount_text || "공란") + " · 금액 확인 필요" : won(r.amount)}</td>
        <td>{won(r.recommended_amount)}</td><td>{won(gap(r.recommended_amount,r.amount))}</td>
        <td>{r.source_status || "확인 필요"}</td><td>{appGoal == null ? "대응 기준 없음" : won(appGoal)}</td>
        <td>{appGoal == null ? "—" : won(gap(appGoal,r.amount))}</td>
        <td>{r.source_page ? r.source_page+"쪽" : "확인 필요"}{r.recommendation_page && r.recommendation_page !== r.source_page ? " · 진단 "+r.recommendation_page+"쪽" : ""}</td>
      </tr>;
    })}</tbody></table></div>
  </section>;
}
