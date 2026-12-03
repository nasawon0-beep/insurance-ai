export type BusinessSyncStatus = {
  sync_paused: boolean;
  reset_request_id: string | null;
  business_counts: { customers: number; policies: number; consultations: number };
  last_sync_restart_safety_copy: string | null;
};

export function parseBusinessSyncStatus(value: unknown): BusinessSyncStatus {
  const item = value as BusinessSyncStatus | null;
  if (!item || typeof item.sync_paused !== "boolean" || !item.business_counts
      || [item.business_counts.customers, item.business_counts.policies, item.business_counts.consultations]
        .some(count => !Number.isSafeInteger(count) || count < 0)
      || (item.sync_paused && !/^[0-9a-f]{32}$/.test(item.reset_request_id ?? ""))) {
    throw new Error("PC 자료의 동기화 상태를 확인하지 못했습니다. 상태를 다시 확인해 주세요.");
  }
  return item;
}

type RestartDependencies = {
  stop: () => Promise<{ running: boolean }>;
  fetcher: (path: string, init?: RequestInit) => Promise<Response>;
};

export async function restartCurrentPcSync(
  { stop, fetcher }: RestartDependencies,
  request: { confirmation: string; requestId: string; resetId: string },
) {
  if (request.confirmation !== "다시 연결" || !/^[0-9a-f]{32}$/.test(request.requestId)
      || !/^[0-9a-f]{32}$/.test(request.resetId)) {
    throw new Error("다시 연결 확인 입력과 현재 PC 상태를 확인해 주세요.");
  }
  const stopped = await stop();
  if (stopped.running !== false) throw new Error("휴대폰 연결을 안전하게 중지하지 못했습니다. 자료와 연결 정보는 변경하지 않았습니다.");
  const response = await fetcher("/business/reset/restart-sync", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ confirmation: request.confirmation, confirmed: true,
      request_id: request.requestId, expected_reset_id: request.resetId }),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "다시 연결을 준비하지 못했습니다. 현재 자료는 유지됩니다.");
  if (result.request_id !== request.requestId || result.reset_request_id !== request.resetId
      || result.sync_paused !== false || result.requires_new_pairing !== true
      || typeof result.safety_copy !== "string" || !result.safety_copy) {
    throw new Error("다시 연결 결과를 확인하지 못했습니다. 같은 요청으로 다시 확인해 주세요.");
  }
  return result;
}
