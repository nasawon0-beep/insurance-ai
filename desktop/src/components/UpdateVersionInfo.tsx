import { useState } from "react";
import { openUrl } from "@tauri-apps/plugin-opener";
import { APP_VERSION } from "../config";
import type { UpdateCheck } from "../updater";

type AvailableUpdate = Extract<UpdateCheck, { kind: "available" }>;

export default function UpdateVersionInfo({ available, latest = false }: {
  available?: AvailableUpdate;
  latest?: boolean;
}) {
  const current = (available?.update.currentVersion || APP_VERSION).replace(/^v/i, "");
  const next = available?.version.replace(/^v/i, "");
  const notes = available?.notes?.trim();
  const releaseUrl = `https://github.com/nasawon0-beep/insurance-ai/releases/tag/v${encodeURIComponent(next || current)}-windows`;
  const [failedUrl, setFailedUrl] = useState("");

  return (
    <div className="update-version-info">
      <p>현재 설치 버전 <strong>{current}</strong>{latest && " · 최신 버전"}</p>
      {available && <p>새 버전 <strong>{next}</strong></p>}
      {notes ? <div className="update-notes"><strong>변경 내용</strong><p>{notes}</p></div> : (
        <a href={releaseUrl} target="_blank" rel="noreferrer" onClick={event => {
          if (!("__TAURI_INTERNALS__" in window)) return;
          event.preventDefault();
          setFailedUrl("");
          void openUrl(releaseUrl).catch(() => setFailedUrl(releaseUrl));
        }}>{available ? "새 버전 변경 내용 보기" : "설치된 버전 변경 내용 보기"}</a>
      )}
      {failedUrl === releaseUrl && <p role="alert">브라우저를 열지 못했습니다. 링크 주소를 복사해 열어 주세요.</p>}
    </div>
  );
}
