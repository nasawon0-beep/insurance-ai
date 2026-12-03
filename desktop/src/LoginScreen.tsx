import MaintenancePanel from './MaintenancePanel';
import {invoke} from '@tauri-apps/api/core';
import {centralClient} from './centralClient';
import { useCallback, useState } from "react";
import {
  authenticate,
  type AuthProvider,
  requestCentralPasswordReset,
} from "./auth";
import { openUrl } from "@tauri-apps/plugin-opener";
import { CENTRAL_SIGNUP_URL, centralEnabled } from "./centralConfig";
import { loadRememberedEmail, saveRememberedEmail } from "./rememberEmail";

interface LoginScreenProps {
  onLogin: () => void;
}

export default function LoginScreen({ onLogin }: LoginScreenProps) {
  const central = centralEnabled();
  const [provider] = useState<AuthProvider>("central");
  const rememberedEmail = loadRememberedEmail();
  const [email, setEmail] = useState(rememberedEmail);
  const [rememberEmail, setRememberEmail] = useState(rememberedEmail !== "");
  const [pw, setPw] = useState("");
  const [busy, setBusy] = useState(false);
  const [maintenanceOnly,setMaintenanceOnly]=useState(false);
  const [maintenanceReady,setMaintenanceReady]=useState(false);
  const [err, setErr] = useState<string | null>(null);

  const [msg, setMsg] = useState<string | null>(null);

  const openRecovery = useCallback(async () => {
    if (provider === "central") {
      setErr(null);
      setMsg(null);
      if (!email.trim()) {
        setErr("비밀번호를 재설정할 모아둠 계정 이메일을 먼저 입력하세요.");
        return;
      }
      try {
        await requestCentralPasswordReset(email.trim().toLowerCase());
        setMsg("비밀번호 재설정 메일을 보냈습니다. 메일의 링크에서 새 비밀번호를 정한 뒤 로그인하세요.");
      } catch (e) {
        setErr(e instanceof Error ? e.message : String(e));
      }
      return;
    }
  }, [provider, email]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!email.trim() || pw.length < 6) {
      setErr("이메일과 6자 이상 비밀번호를 입력하세요.");
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      const normalizedEmail = email.trim().toLowerCase();
      if(maintenanceOnly){
        const status=await invoke<{available:boolean;message:string}>('maintenance_status');
        if(!status.available)throw new Error(status.message);
        const expectedEpoch=await invoke<number>('account_session_generation');
        const {data,error}=await centralClient().auth.signInWithPassword({email:normalizedEmail,password:pw});
        if(error||!data.session)throw new Error('온라인 모아둠 로그인에 실패했습니다.');
        await invoke('account_session_activate',{accessToken:data.session.access_token,expectedSubject:data.session.user.id,expectedEpoch,maintenanceOnly:true});
        setPw('');setMaintenanceReady(true);return; // Do not start the normal App/business bootstrap.
      }
      await authenticate(normalizedEmail, pw, provider);
      saveRememberedEmail(normalizedEmail, rememberEmail);
      onLogin();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  if(maintenanceReady)return <div className="container" style={{maxWidth:760,padding:32}}>
    <h1>유지보수 전용 로그인</h1><p>업무공간과 업무 엔진을 만들지 않았습니다. 완료 후 앱을 다시 시작하세요. 기존 업무공간의 자동 병합·덮어쓰기는 하지 않습니다.</p>
    <MaintenancePanel/>
    <button onClick={async()=>{try{await invoke('account_session_close');await centralClient().auth.signOut();setMaintenanceReady(false);setMsg('로그아웃했습니다. 업무 시작은 앱을 다시 실행한 뒤 진행하세요.');}catch(e){setErr(String(e));}}}>작업 취소·로그아웃</button>
    {err&&<p role="alert">{err}</p>}
  </div>;
  return (
    <div className="container" style={{ maxWidth: 420, paddingTop: "80px" }}>
      <div className="animate-fade-in" style={{ textAlign: "center", marginBottom: "var(--space-8)" }}>
        <h1 className="text-3xl font-bold" style={{ color: "var(--primary-600)", marginBottom: "var(--space-2)" }}>
          모아둠
        </h1>
        <p className="text-secondary" style={{ fontSize: "var(--text-base)" }}>
          보험 설계사를 위한 AI 고객 관리 시스템
        </p>
      </div>

      <div className="card animate-slide-up">
        <div className="card-body">
          <p>모아둠 계정으로 로그인</p>
          {!central && <p role="alert">중앙 인증 배포 설정을 확인해야 합니다. 기존 자료는 삭제되지 않습니다.</p>}
          <p className="text-secondary">소유권이 확인되지 않은 이전 자료는 자동 연결하지 않습니다.</p>

          <form onSubmit={submit} className="flex flex-col gap-4">
            <div className="input-group">
              <label htmlFor="email" className="input-label">
                이메일
              </label>
              <input
                id="email"
                type="email"
                className="input"
                placeholder="your@email.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                autoComplete="email"
              />
            </div>

            <div className="input-group">
              <label htmlFor="password" className="input-label">
                비밀번호
              </label>
              <input
                id="password"
                type="password"
                className="input"
                placeholder="6자 이상"
                value={pw}
                onChange={(e) => setPw(e.target.value)}
                autoComplete="current-password"
              />
            </div>

            <label className="input-checkbox-label">
              <input
                type="checkbox"
                className="input-checkbox"
                checked={rememberEmail}
                onChange={(e) => setRememberEmail(e.target.checked)}
              />
              이메일 기억하기
            </label>

            <label><input type="checkbox" checked={maintenanceOnly} disabled={busy} onChange={e=>setMaintenanceOnly(e.target.checked)}/>이전 자료 검토 전용 로그인 (업무공간 생성·업무 시작 안 함)</label>
            <button type="submit" className="btn btn-primary btn-lg w-full" disabled={busy || !central}>
              {busy ? "처리 중..." : "로그인"}
            </button>
          </form>

          <button type="button" className="btn btn-ghost w-full mt-4" disabled={busy}
            onClick={async () => {
              setErr(null);
              try {
                await openUrl(CENTRAL_SIGNUP_URL);
                setMsg("가입 후 확인 메일의 링크를 누르고 이 화면에서 로그인하세요.");
              } catch {
                setMsg(null);
                setErr("브라우저에서 다음 주소를 열어 회원가입하세요. " + CENTRAL_SIGNUP_URL);
              }
            }}>
            사이트에서 회원가입
          </button>

          {/* 메시지 */}
          {err && (
            <div className="mt-4 text-sm text-error" role="alert">
              {err}
            </div>
          )}
          {msg && (
            <div className="mt-4 text-sm text-success" role="status">
              {msg}
            </div>
          )}

          {central && (
            <button
              type="button"
              onClick={openRecovery}
              className="btn btn-ghost w-full mt-4"
              style={{ fontSize: "var(--text-sm)" }}
            >
              비밀번호를 잊으셨나요?
            </button>
          )}
        </div>
      </div>

      <MaintenancePanel readOnly/>
      {/* 보안 안내 */}
      <div className="text-center mt-6 text-sm text-secondary">
        <p>🔒 고객 정보는 100% 본인 PC에만 저장됩니다.</p>
        <p>{central ? "서버에는 계정·이용권 정보만 확인합니다 · 고객 자료 전송 없음" : "클라우드 전송 없음 · 완전한 프라이버시"}</p>
      </div>
    </div>
  );
}
