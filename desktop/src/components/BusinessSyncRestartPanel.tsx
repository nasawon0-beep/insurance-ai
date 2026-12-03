import { useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { engineFetch } from "../engine";
import { restartCurrentPcSync, type BusinessSyncStatus } from "./businessSyncRestartPolicy.ts";

type Props = { status: BusinessSyncStatus | null; activeDevices: number };

export default function BusinessSyncRestartPanel({ status, activeDevices }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const pending = useRef(false);
  const requestId = useRef<string | null>(null);
  const resetId = useRef<string | null>(null);
  const [confirmation, setConfirmation] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const open = () => {
    if (!status?.sync_paused || !status.reset_request_id) return;
    resetId.current = status.reset_request_id;
    requestId.current = null;
    setConfirmation(""); setError(null);
    dialog.current?.showModal(); cancel.current?.focus();
  };
  const submit = async () => {
    if (pending.current || confirmation !== "다시 연결" || !resetId.current) return;
    pending.current = true; setBusy(true); setError(null);
    try {
      requestId.current ??= crypto.randomUUID().replace(/-/g, "");
      await restartCurrentPcSync({ stop: () => invoke("mobile_sync_stop"), fetcher: engineFetch },
        { confirmation, requestId: requestId.current, resetId: resetId.current });
      dialog.current?.close(); window.location.reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "다시 연결 결과를 확인하지 못했습니다. 같은 요청으로 다시 확인해 주세요.");
    } finally { pending.current = false; setBusy(false); }
  };

  // Keep the modal mounted if a readiness poll is rejected while the exclusive
  // restart transaction runs. Only its matching response may finish the dialog.
  return <>
    {!status && <p className="mc-attention" role="status">PC 자료의 동기화 상태를 확인 중입니다. 확인이 끝나면 QR 연결을 사용할 수 있습니다.</p>}
    {status && !status.sync_paused && status.last_sync_restart_safety_copy && activeDevices === 0
      && <p role="status">현재 PC 자료로 다시 연결할 준비가 됐습니다. 연결 시작 → 휴대폰에서 ‘새 PC에 연결’ → 이 PC의 새 QR 스캔 순서로 진행하세요.</p>}
    {status?.sync_paused && <section id="business-sync-restart" aria-label="초기화 후 휴대폰 다시 연결">
    <p className="mc-attention" role="status">PC 초기화 후 동기화가 중지되어 있습니다. 연결 방법을 먼저 선택해야 QR 등록과 자료 전송이 가능합니다.</p>
    <p>현재 PC 자료: 고객 {status.business_counts.customers}건 · 계약 {status.business_counts.policies}건 · 상담 {status.business_counts.consultations}건</p>
    <div className="mc-choices">
      <button className="mc-primary" disabled={busy} onClick={open}>현재 자료로 휴대폰 다시 연결</button>
      <a href="#business-reset-recovery">초기화 전 자료로 복원하기</a>
    </div>
    </section>}
    <dialog ref={dialog} className="mc-dialog" aria-labelledby="business-sync-restart-title"
      onCancel={event => { if (pending.current) event.preventDefault(); }}>
      <h3 id="business-sync-restart-title">현재 PC 자료로 다시 연결</h3>
      <p>현재 PC의 고객·계약·상담 자료는 그대로 유지하고 암호화된 안전 백업을 만듭니다. 초기화 전 자료로 돌아가지 않습니다.</p>
      <p>예전 연결과 동기화 이력을 정리하므로 휴대폰을 새 QR로 다시 등록해야 합니다.</p>
      <p className="mc-attention">휴대폰에서 ‘새 PC에 연결’을 선택하면 폰에 남은 이전 PC 자료와 미전송 자료를 정리합니다. 필요한 자료가 있다면 먼저 보관하세요. 이후 현재 PC 자료를 다시 받습니다.</p>
      <label>계속하려면 ‘다시 연결’을 정확히 입력하세요.
        <input aria-label="다시 연결 확인 입력" autoComplete="off" value={confirmation} disabled={busy}
          onChange={event => setConfirmation(event.currentTarget.value)}
          style={{ display: "block", width: "100%", boxSizing: "border-box", font: "inherit", margin: "8px 0" }} />
      </label>
      <div className="mc-choices">
        <button ref={cancel} autoFocus disabled={busy} onClick={() => dialog.current?.close()}>취소</button>
        <button disabled={busy || confirmation !== "다시 연결"} onClick={() => void submit()}>{busy ? "다시 연결 준비 중…" : "현재 자료를 보관하고 새 연결 준비"}</button>
      </div>
      {error && <p role="alert">{error}</p>}
    </dialog>
  </>;
}
