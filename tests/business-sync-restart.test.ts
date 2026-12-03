import test from "node:test";
import assert from "node:assert/strict";
import { parseBusinessSyncStatus, restartCurrentPcSync } from "../desktop/src/components/businessSyncRestartPolicy.ts";

const request = { confirmation: "다시 연결", requestId: "a".repeat(32), resetId: "b".repeat(32) };
const result = { request_id: request.requestId, reset_request_id: request.resetId,
  sync_paused: false, requires_new_pairing: true, safety_copy: "synthetic.enc" };

test("unverified or malformed PC status cannot enable pairing", () => {
  for (const value of [null, {}, {sync_paused:false}, {sync_paused:"false"},
    {sync_paused:true,business_counts:{customers:1,policies:0,consultations:0},reset_request_id:null}]) {
    assert.throws(() => parseBusinessSyncStatus(value));
  }
  assert.equal(parseBusinessSyncStatus({sync_paused:true,reset_request_id:request.resetId,
    business_counts:{customers:348,policies:0,consultations:0},last_sync_restart_safety_copy:null}).sync_paused,true);
});

test("stop failure or missing explicit confirmation prevents any repair request", async () => {
  let calls = 0;
  const fetcher = async () => { calls++; return Response.json(result); };
  await assert.rejects(restartCurrentPcSync({stop:async()=>({running:true}),fetcher},request));
  await assert.rejects(restartCurrentPcSync({stop:async()=>{throw new Error("stop failed");},fetcher},request));
  await assert.rejects(restartCurrentPcSync({stop:async()=>({running:false}),fetcher},{...request,confirmation:"연결"}));
  assert.equal(calls,0);
});

test("only verified stop and matching transaction receipt report success", async () => {
  const order:string[]=[];
  const value=await restartCurrentPcSync({stop:async()=>{order.push("stopped");return {running:false};},
    fetcher:async(path,init)=>{order.push("request");assert.equal(path,"/business/reset/restart-sync");
      assert.deepEqual(JSON.parse(String(init?.body)),{confirmation:"다시 연결",confirmed:true,
        request_id:request.requestId,expected_reset_id:request.resetId});return Response.json(result);}},request);
  assert.deepEqual(order,["stopped","request"]);assert.equal(value.safety_copy,"synthetic.enc");
  for(const invalid of [{...result,request_id:"wrong"},{...result,sync_paused:true},
    {...result,requires_new_pairing:false},{...result,safety_copy:null},{...result,reset_request_id:"wrong"}]){
    await assert.rejects(restartCurrentPcSync({stop:async()=>({running:false}),fetcher:async()=>Response.json(invalid)},request));
  }
});

test("retry after a lost reply retains the same idempotency key",async()=>{
  const sent:string[]=[];
  let lost=true;
  const dependencies={stop:async()=>({running:false}),fetcher:async(_path:string,init?:RequestInit)=>{
    sent.push(JSON.parse(String(init?.body)).request_id);
    if(lost){lost=false;throw new Error("reply lost after commit");}
    return Response.json({...result,replayed:true});
  }};
  await assert.rejects(restartCurrentPcSync(dependencies,request));
  assert.equal((await restartCurrentPcSync(dependencies,request)).replayed,true);
  assert.deepEqual(sent,[request.requestId,request.requestId]);
});
