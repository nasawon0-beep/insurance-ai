// Shared by the Edge function and executable Node tests. Never logs PG responses.
export const PRICE = 5990;
const enc = new TextEncoder();
export const b64 = bytes => btoa(String.fromCharCode(...new Uint8Array(bytes)));
const un64 = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
export async function seal(value, key, context) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const k = await crypto.subtle.importKey('raw', un64(key), 'AES-GCM', false, ['encrypt']);
  const cipher = await crypto.subtle.encrypt({name:'AES-GCM',iv,additionalData:enc.encode(context)},k,enc.encode(value));
  return 'v1.'+b64(iv)+'.'+b64(cipher);
}
export async function unseal(value, key, context) {
  const [v,iv,cipher] = value.split('.');
  if(v!=='v1')throw Error('unknown_cipher_version');
  const k = await crypto.subtle.importKey('raw', un64(key), 'AES-GCM', false, ['decrypt']);
  return new TextDecoder().decode(await crypto.subtle.decrypt({name:'AES-GCM',iv:un64(iv),additionalData:enc.encode(context)},k,un64(cipher)));
}
export async function digest(value) {return [...new Uint8Array(await crypto.subtle.digest('SHA-256',enc.encode(value)))].map(n=>n.toString(16).padStart(2,'0')).join('');}
export class ProviderError extends Error {
  constructor(code,status=0){super('provider_request_failed');this.code=code;this.status=status;}
}
export function provider(secret, mode, fetcher=fetch) {
  if(!['test','live'].includes(mode)||!secret?.startsWith(mode+'_sk_'))throw Error('provider_mode_mismatch');
  return async(path,method='GET',body,idem)=>{
    if(!path.startsWith('/v1/'))throw Error('invalid_provider_path');
    let response;
    try { response = await fetcher('https://api.tosspayments.com'+path,{
      method,headers:{Authorization:'Basic '+btoa(secret+':'),'Content-Type':'application/json',...(idem?{'Idempotency-Key':idem}:{})},
      body:body===undefined?undefined:JSON.stringify(body),signal:AbortSignal.timeout(65000)
    }); }catch{throw new ProviderError('NETWORK_UNKNOWN');}
    const text=await response.text();let data;try{data=text?JSON.parse(text):{};}catch{throw new ProviderError('INVALID_RESPONSE',response.status);}
    if(!response.ok)throw new ProviderError(/^[A-Z0-9_]{1,80}$/.test(data.code)?data.code:'PROVIDER_ERROR',response.status);
    return data;
  };
}
export function verifiedPayment(p,{order,mid,mode}) {
  if(!p||p.orderId!==order||p.mId!==mid||p.type!=='BILLING'||p.currency!=='KRW'||p.totalAmount!==PRICE
    ||!['DONE','CANCELED','PARTIAL_CANCELED'].includes(p.status)||typeof p.paymentKey!=='string'||!p.paymentKey.length||p.paymentKey.length>200||!p.card
    ||!Number.isInteger(p.balanceAmount)||p.balanceAmount<0||p.balanceAmount>PRICE||!Number.isFinite(Date.parse(p.approvedAt))
    ||p.isPartialCancelable===undefined|| (p.status==='DONE'&&p.balanceAmount!==PRICE))throw new ProviderError('PAYMENT_MISMATCH');
  // The credential is the environment boundary. Never infer mode from key formats.
  if(!['test','live'].includes(mode))throw new ProviderError('MODE_MISMATCH');
  return p;
}
const definiteDeclines=new Set(['REJECT_CARD_COMPANY','INVALID_REJECT_CARD','EXCEED_MAX_AMOUNT','INVALID_CARD_EXPIRATION','INVALID_CARD_NUMBER','INVALID_CARD_LOST_OR_STOLEN','NOT_SUPPORTED_INSTALLMENT_PLAN','INVALID_CARD_INSTALLMENT_PLAN','INVALID_BILL_KEY_REQUEST','NOT_FOUND_BILLING_KEY']);
export function engine({db,pg,key,mid,mode}) {
  const context = c => 'moadoom:'+c.mode+':'+c.id;
  async function run(jid) {
    const claim=await db.rpc('moadoom_pay_claim',{jid});if(!claim)return {pending:true};
    const {job:j,contract:c,email}=claim;
    if(c.mode!==mode)throw Error('mode_mismatch');
    const ctx=context(c),order='moadoom_'+j.id;
    try {
      if(j.kind==='issue'){
        const authKey=await unseal(j.secret_cipher,key,ctx+':auth');
        const p=await pg('/v1/billing/authorizations/issue','POST',{authKey,customerKey:c.customer_key},j.id);
        if(p.customerKey!==c.customer_key||p.mId!==mid||typeof p.billingKey!=='string'||!p.billingKey.length||p.billingKey.length>200)throw new ProviderError('BILLING_MISMATCH');
        const next=await db.rpc('moadoom_pay_issued',{jid,billing:await seal(p.billingKey,key,ctx+':billing')});
        return {next,pending:!!next};
      }
      if(j.kind==='charge'){
        let p;
        // Always look up the fixed order before (re)sending, including the first try.
        try{p=await pg('/v1/payments/orders/'+encodeURIComponent(order));}
        catch(e){if(e.code!=='NOT_FOUND_PAYMENT'&&e.code!=='NOT_FOUND_PAYMENT_SESSION')throw e;}
        if(!p){
          const billing=await unseal(c.billing_cipher,key,ctx+':billing');
          p=await pg('/v1/billing/'+encodeURIComponent(billing),'POST',{customerKey:c.customer_key,amount:PRICE,orderId:order,orderName:'모아둠 월 구독',taxFreeAmount:0,...(email?{customerEmail:email}:{})},j.id);
        }
        verifiedPayment(p,{order,mid,mode});
        if(p.status!=='DONE')throw new ProviderError('PAYMENT_ALREADY_CANCELED');
        const receipt=typeof p.receipt?.url==='string'&&/^https:\/\/(dashboard|pay)\.tosspayments\.com\//.test(p.receipt.url)?p.receipt.url:null;
        await db.rpc('moadoom_pay_paid',{jid,paid:p.approvedAt,payment:await seal(p.paymentKey,key,ctx+':payment'),receipt});
        return {paid:true};
      }
      if(j.kind==='refund'){
        const ledger=await db.ledger(j.payload.payment_id);
        const paymentKey=await unseal(ledger.payment_cipher,key,ctx+':payment');
        let p=verifiedPayment(await pg('/v1/payments/'+encodeURIComponent(paymentKey)),{order:ledger.order_id,mid,mode});
        const target=j.payload.prior_refunded+j.payload.amount;
        if(PRICE-p.balanceAmount===j.payload.prior_refunded){
          p=verifiedPayment(await pg('/v1/payments/'+encodeURIComponent(paymentKey)+'/cancel','POST',{
            cancelReason:mode==='test'?'모아둠 구독 연동 검수 취소':'회원 환불 요청 검토 완료',cancelAmount:j.payload.amount,taxFreeAmount:0
          },j.id),{order:ledger.order_id,mid,mode});
        }
        if(PRICE-p.balanceAmount!==target||!['CANCELED','PARTIAL_CANCELED'].includes(p.status))throw new ProviderError('REFUND_MISMATCH');
        await db.rpc('moadoom_pay_refunded',{jid,total_refunded:target});return {refunded:true};
      }
      if(j.kind==='revoke'){
        if(c.billing_cipher){
          try{await pg('/v1/billing/'+encodeURIComponent(await unseal(c.billing_cipher,key,ctx+':billing')),'DELETE');}
          catch(e){if(!['NOT_FOUND_BILLING_KEY','NOT_FOUND_BILL_KEY','INVALID_BILLING_KEY'].includes(e.code))throw e;}
        }
        await db.rpc('moadoom_pay_revoked',{jid});return {revoked:true};
      }
      if(j.kind==='reconcile'){
        const p=await db.ledger(j.payload.payment_id);
        const paymentKey=await unseal(p.payment_cipher,key,ctx+':payment');
        const verified=verifiedPayment(await pg('/v1/payments/'+encodeURIComponent(paymentKey)),{order:p.order_id,mid,mode});
        await db.rpc('moadoom_pay_reconciled',{jid,total_refunded:PRICE-verified.balanceAmount});
        return {reconciled:true};
      }
      throw Error('unknown_job');
    }catch(e){
      const code=e instanceof ProviderError?e.code:'PROCESSING_UNKNOWN';
      await db.rpc('moadoom_pay_retry',{jid,definite:j.kind==='charge'&&definiteDeclines.has(code),code});
      return {pending:true,code};
    }
  }
  return {run,context};
}

export function createHandler({env,fetcher=fetch}) {
  const origin='https://nasawon0-beep.github.io';
  return async req=>{
    const cors={'Access-Control-Allow-Origin':origin,'Vary':'Origin','Access-Control-Allow-Headers':'authorization,apikey,content-type','Access-Control-Allow-Methods':'POST,OPTIONS','Cache-Control':'no-store','Content-Type':'application/json'};
    const reply=(status,v)=>new Response(JSON.stringify(v),{status,headers:cors});
    if(req.headers.get('origin')&&req.headers.get('origin')!==origin)return reply(403,{error:'origin_denied'});
    if(req.method==='OPTIONS')return new Response(null,{status:204,headers:cors});
    if(req.method!=='POST')return reply(405,{error:'method_not_allowed'});
    try{
      const url=env('SUPABASE_URL'),service=env('SUPABASE_SERVICE_ROLE_KEY'),mode=env('MOADOOM_PAY_MODE')||'test';
      if(!/^https:\/\/[a-z0-9]+\.supabase\.co$/.test(url)||!service||!['test','live'].includes(mode))return reply(503,{error:'not_configured'});
      if(mode==='live'&&env('MOADOOM_PAY_LIVE_APPROVED')!=='true')return reply(503,{error:'card_review_pending'});
      let raw='';const reader=req.body?.getReader();if(!reader)return reply(400,{error:'body_required'});
      while(true){const {done,value}=await reader.read();if(done)break;if(raw.length+value.length>8192){await reader.cancel();return reply(413,{error:'too_large'});}raw+=new TextDecoder().decode(value);}
      let body;try{body=JSON.parse(raw);}catch{return reply(400,{error:'invalid_json'});}
      if(body.action!=='tick'&&body.expectedMode!==mode)return reply(409,{error:'mode_mismatch'});
      const headers={apikey:service,Authorization:'Bearer '+service,'Content-Type':'application/json'};
      const query=async(path,data)=>{
        const r=await fetcher(url+'/rest/v1/'+path,{method:data===undefined?'GET':'POST',headers,body:data===undefined?undefined:JSON.stringify(data)});
        const text=await r.text();const value=text?JSON.parse(text):null;if(!r.ok)throw Error('database_request_failed');return value;
      };
      const db={rpc:(name,data)=>query('rpc/'+name,data),ledger:async(id)=>(await query('moadoom_pay_ledger?id=eq.'+encodeURIComponent(id)+'&select=*'))[0]};
      const runner=engine({db,pg:provider(env('MOADOOM_TOSS_SECRET'),mode,fetcher),key:env('MOADOOM_PAY_ENCRYPTION_KEY'),mid:env('MOADOOM_TOSS_MID'),mode});
      const token=req.headers.get('authorization')?.replace(/^Bearer /,'')||'';
      if(body.action==='tick'){
        const worker=env('MOADOOM_PAY_WORKER_TOKEN');
        if(!worker||token.length!==worker.length||await digest(token)!==await digest(worker))return reply(401,{error:'worker_required'});
        const ids=await db.rpc('moadoom_pay_schedule',{m:mode});
        const results=await Promise.all(ids.slice(0,2).map(id=>runner.run(id)));
        await db.rpc('moadoom_pay_cleanup',{});
        await db.rpc('moadoom_pay_heartbeat',{m:mode,processed:results.length,pending:results.some(r=>r.pending)});
        return reply(200,{processed:results.length,pending:results.some(r=>r.pending)});
      }
      if(!token||token.length>16000)return reply(401,{error:'login_required'});
      const ur=await fetcher(url+'/auth/v1/user',{headers:{apikey:env('SUPABASE_ANON_KEY')||service,Authorization:'Bearer '+token}});
      if(!ur.ok)return reply(401,{error:'login_required'});
      const user=await ur.json();if(!user.id||!user.email_confirmed_at)return reply(403,{error:'confirmed_email_required'});
      const uid=user.id;
      if(mode==='test'&&!(await query('moadoom_pay_testers?user_id=eq.'+encodeURIComponent(uid)+'&select=user_id')).length)return reply(403,{error:'test_account_required'});
      if(body.action==='begin'){
        if(body.consentVersion!=='2026-12-01-monthly-5990-v1')return reply(400,{error:'consent_required'});
        return reply(200,await db.rpc('moadoom_pay_begin',{uid,m:mode}));
      }
      if(body.action==='confirm'){
        if(!/^[0-9a-f-]{36}$/.test(body.state||'')||typeof body.authKey!=='string'||body.authKey.length>1000||body.authKey.length<10||typeof body.customerKey!=='string')return reply(400,{error:'invalid_callback'});
        const contracts=await query('moadoom_pay_contracts?user_id=eq.'+encodeURIComponent(uid)+'&mode=eq.'+mode+'&checkout_id=eq.'+body.state+'&select=*');
        const c=contracts[0];if(!c||c.customer_key!==body.customerKey)return reply(403,{error:'invalid_checkout'});
        const jid=await db.rpc('moadoom_pay_auth',{uid,m:mode,checkout:body.state,customer:body.customerKey,cipher:await seal(body.authKey,env('MOADOOM_PAY_ENCRYPTION_KEY'),runner.context(c)+':auth'),auth_hash:await digest(body.authKey)});
        const result=await runner.run(jid);if(result.next)await runner.run(result.next);
      }else if(body.action==='cancel'){
        const result=await db.rpc('moadoom_pay_cancel',{uid,m:mode});
        return reply(200,{...await db.rpc('moadoom_pay_status',{uid,m:mode}),inflight:result.inflight});
      }else if(body.action==='refund'){
        if(!/^[0-9a-f-]{36}$/.test(body.paymentId||'')||!Number.isInteger(body.amount))return reply(400,{error:'invalid_refund'});
        const jid=await db.rpc('moadoom_pay_refund',{uid,m:mode,pid:body.paymentId,amount:body.amount,request_id:body.requestId||null});
        const refundResult=await runner.run(jid);
        return reply(200,{...await db.rpc('moadoom_pay_status',{uid,m:mode}),refundResult});
      }else if(body.action!=='status')return reply(400,{error:'invalid_action'});
      return reply(200,await db.rpc('moadoom_pay_status',{uid,m:mode}));
    }catch{return reply(503,{error:'result_pending_check_status'});}
  };
}
