import {test} from 'node:test';
import assert from 'node:assert/strict';
import {seal,unseal,b64,provider,ProviderError,engine,verifiedPayment,createHandler} from '../functions/moadoom-billing/core.mjs';
const key=b64(crypto.getRandomValues(new Uint8Array(32)));
test('authenticated encryption binds mode, account and purpose and rejects tampering',async()=>{
 const a=await seal('billing-secret',key,'test:user:billing');const b=await seal('billing-secret',key,'test:user:billing');
 assert.notEqual(a,b);assert.equal(await unseal(a,key,'test:user:billing'),'billing-secret');
 await assert.rejects(unseal(a,key,'live:user:billing'));await assert.rejects(unseal(a,key,'test:other:billing'));
 await assert.rejects(unseal(a.slice(0,-4)+'AAAA',key,'test:user:billing'));
});
const pay={orderId:'moadoom_job',mId:'bill_gnasa3vnd',type:'BILLING',currency:'KRW',totalAmount:5990,balanceAmount:5990,status:'DONE',paymentKey:'opaque',card:{},approvedAt:'2026-12-01T10:00:00+09:00',isPartialCancelable:true};
const expect={order:'moadoom_job',mid:pay.mId,mode:'test'};
test('provider payment must match amount merchant order and complete status',()=>{
 assert.equal(verifiedPayment(pay,expect),pay);
 for(const patch of [{totalAmount:1},{mId:'other'},{orderId:'other'},{status:'IN_PROGRESS'},{currency:'USD'},{balanceAmount:0},{card:null},{paymentKey:''}])assert.throws(()=>verifiedPayment({...pay,...patch},expect));
});
test('test deployment rejects live credential and HTTP uncertainty remains uncertainty',async()=>{
 assert.throws(()=>provider('live_sk_secret','test'));
 const pg=provider('test_sk_secret','test',async()=>{throw Error('network');});
 await assert.rejects(pg('/v1/payments/orders/a'),e=>e.code==='NETWORK_UNKNOWN');
});
test('provider sends server price fixed order and idempotency header with 65sec signal',async()=>{
 let request;
 const pg=provider('test_sk_secret','test',async(u,o)=>{request={u,...o};return new Response(JSON.stringify(pay));});
 await pg('/v1/billing/key','POST',{amount:5990},'job');
 assert.equal(request.headers['Idempotency-Key'],'job');assert.equal(request.headers.Authorization,'Basic '+btoa('test_sk_secret:'));
 assert.equal(JSON.parse(request.body).amount,5990);assert.ok(request.signal);
});
test('lost charge response reconciles existing order without a second POST',async()=>{
 const calls=[], writes=[];
 const db={rpc:async(n,a)=>{writes.push([n,a]);return n==='moadoom_pay_claim'?{job:{id:'job',kind:'charge'},contract:{id:'c',mode:'test'}}:null;}};
 const e=engine({db,pg:async(...args)=>{calls.push(args);return pay;},key,mid:pay.mId,mode:'test'});
 assert.deepEqual(await e.run('job'),{paid:true});assert.equal(calls.length,1);assert.equal(calls[0][0],'/v1/payments/orders/moadoom_job');
 assert.ok(writes.find(w=>w[0]==='moadoom_pay_paid'));
});
test('refund response loss uses observed balance and never cancels twice',async()=>{
 const c={id:'c',mode:'test'},calls=[],writes=[];
 const db={ledger:async()=>({payment_cipher:await seal('payment',key,'moadoom:test:c:payment'),order_id:pay.orderId}),rpc:async(n,a)=>{writes.push([n,a]);return n==='moadoom_pay_claim'?{job:{id:'refund',kind:'refund',payload:{payment_id:'p',amount:5990,prior_refunded:0}},contract:c}:null;}};
 const e=engine({db,pg:async(...a)=>{calls.push(a);return {...pay,balanceAmount:0,status:'CANCELED'};},key,mid:pay.mId,mode:'test'});
 assert.deepEqual(await e.run('refund'),{refunded:true});assert.equal(calls.length,1);assert.equal(writes.at(-1)[1].total_refunded,5990);
});
test('unknown failure is persisted for reconciliation and not marked paid',async()=>{
 const writes=[];const db={rpc:async(n,a)=>{writes.push([n,a]);return n==='moadoom_pay_claim'?{job:{id:'job',kind:'charge'},contract:{id:'c',mode:'test'}}:null;}};
 const e=engine({db,pg:async()=>{throw new ProviderError('NETWORK_UNKNOWN');},key,mid:pay.mId,mode:'test'});
 assert.equal((await e.run('job')).pending,true);assert.equal(writes.at(-1)[0],'moadoom_pay_retry');assert.equal(writes.at(-1)[1].definite,false);
});
test('handler rejects untrusted origins and live deployment without launch approval',async()=>{
 const h=createHandler({env:k=>({SUPABASE_URL:'https://example.supabase.co',SUPABASE_SERVICE_ROLE_KEY:'secret',MOADOOM_PAY_MODE:'live'})[k],fetcher:()=>assert.fail('no network expected')});
 assert.equal((await h(new Request('https://localhost',{method:'POST',headers:{origin:'https://evil.test'},body:'{}'}))).status,403);
 assert.equal((await h(new Request('https://localhost',{method:'POST',body:'{}'}))).status,503);
});
test('worker accepts empty successful database responses without retrying committed work',async()=>{
 const h=createHandler({env:k=>({SUPABASE_URL:'https://example.supabase.co',SUPABASE_SERVICE_ROLE_KEY:'service',MOADOOM_PAY_MODE:'test',MOADOOM_TOSS_SECRET:'test_sk_synthetic',MOADOOM_PAY_WORKER_TOKEN:'worker',MOADOOM_PAY_ENCRYPTION_KEY:key,MOADOOM_TOSS_MID:'tbill_test'})[k],fetcher:async url=>{
   if(url.endsWith('/moadoom_pay_schedule'))return new Response('[]');
   if(url.endsWith('/moadoom_pay_cleanup'))return new Response(null,{status:204});
   if(url.endsWith('/moadoom_pay_heartbeat'))return new Response(null,{status:204});
   assert.fail('unexpected network');
 }});
 const r=await h(new Request('https://local',{method:'POST',headers:{authorization:'Bearer worker'},body:JSON.stringify({action:'tick'})}));
 assert.equal(r.status,200);assert.equal((await r.json()).processed,0);
});
