import assert from 'node:assert/strict'
import test from 'node:test'
import {requestGrpc,fetchDynamics,bytesField,numberField,decodeFields} from '../scripts/grpc.mjs'
import {collectOwnerCandidates,normalizeOwnerArchives,runRoutes} from '../scripts/routes.mjs'
import {buildSnapshot} from '../scripts/collect.mjs'

const uid='565188607',id='BV1LYCqztEoU',published=1796826699
const archive={bvid:id,title:'Public upload',upMid:Number(uid),pubdate:published}
const envelope=()=>bytesField(1,Buffer.concat([numberField(1,2),bytesField(3,bytesField(2,numberField(1,uid))),bytesField(3,bytesField(5,bytesField(2,Buffer.concat([bytesField(1,'Public upload'),bytesField(26,id)]))))]))
test('only successful empty protobuf bodies recover, with bounded waits and identical anonymous metadata',async()=>{
 const waits=[],headers={'x-public':'anonymous'},records=[],step={};let calls=0
 const payload=await requestGrpc('/fixed',Buffer.from('request'),step,headers,{sleep:async ms=>waits.push(ms),transport:async(path,body,record,sent)=>{assert.equal(sent,headers);assert.equal(path,'/fixed');assert.equal(body.toString(),'request');record.http=200;record.grpcStatus='0';records.push(record);return ++calls<3?Buffer.alloc(0):Buffer.from('valid')}})
 assert.equal(payload.toString(),'valid');assert.deepEqual(waits,[2000,6000]);assert.equal(step.attempts.length,3);assert.equal(records[0].emptyResponse,true)
 calls=0;await assert.rejects(requestGrpc('/fixed',Buffer.alloc(0),{},headers,{sleep:async()=>{},transport:async()=>{calls++;throw Error('gRPC HTTP 412, status 7')}}),/412/);assert.equal(calls,1)
 calls=0;await assert.rejects(requestGrpc('/fixed',Buffer.alloc(0),{},headers,{sleep:async()=>{},transport:async()=>{calls++;throw Error('Invalid gRPC envelope')}}));assert.equal(calls,1)
 calls=0;await assert.rejects(requestGrpc('/fixed',Buffer.alloc(0),{},headers,{sleep:async()=>{},transport:async()=>{calls++;return Buffer.alloc(0)}}),/bounded recovery/);assert.equal(calls,3)
})
test('DynSpace and personal-video requests send documented page/time fields without Cookie or access keys',async()=>{
 for(const personal of [false,true]){
  const rows=await fetchDynamics(uid,[],{personal,maxPages:1,requester:async(path,body,step,headers)=>{
   assert.equal(path.endsWith(personal?'DynVideoPersonal':'DynSpace'),true);assert.equal(headers.Cookie,undefined);assert.equal(headers.Authorization,undefined)
   const fields=decodeFields(body);assert.equal(String(fields.get(1)[0]),uid);assert.equal(fields.get(personal?3:5)[0],1n);assert.equal(fields.get(personal?6:4)[0],8n);assert.equal(fields.get(personal?8:6)[0].toString(),'space')
   if(personal)assert.equal(fields.get(4)[0],1n)
   return envelope()
  }})
  assert.equal(rows[0].ownerUid,uid);assert.equal(rows[0].id,id)
 }
})
test('an empty later page preserves verified candidates without starting another catalog',async()=>{
 let calls=0;const diagnostics=[]
 const rows=await fetchDynamics(uid,diagnostics,{maxPages:4,target:30,requester:async()=>{if(++calls===1)return Buffer.concat([envelope(),bytesField(2,'cursor-next'),numberField(3,1)]);throw Error('Empty anonymous gRPC response after bounded recovery')}})
 assert.equal(calls,2);assert.equal(rows[0].id,id);assert.equal(rows.coverage.partial,true);assert.equal(rows.coverage.pages,1);assert.equal(rows.coverage.hasMore,true)
})
test('empty dynamics fall back once to a personal feed, then official archives with the exact requested owner',async()=>{
 let calls=0,web=0
 const rows=await collectOwnerCandidates(uid,[],{grpcFetcher:async(owner,diagnostics,options)=>{assert.equal(owner,uid);assert.equal(options.personal===true,++calls===2);throw Error('Empty anonymous gRPC response after bounded recovery')},fetcher:async(url,options)=>{web++;assert.equal(new URL(url).searchParams.get('mid'),uid);assert.equal(options.headers.Referer,'https://space.bilibili.com/'+uid+'/');assert.equal(options.headers.Cookie,undefined);return Response.json({code:0,data:{archives:[archive],page:{total:1}}})}})
 assert.equal(calls,2);assert.equal(web,1);assert.equal(rows[0].id,id);assert.equal(rows.coverage.fallback,'official-owner-archives')
})
test('normal feeds do not incur fallback requests and denied feeds never invoke alternate routes',async()=>{
 let calls=0;const forbidden=async()=>{throw Error('Unexpected fallback')}
 assert.deepEqual(await collectOwnerCandidates(uid,[],{grpcFetcher:async()=>{calls++;return[{id,ownerUid:uid}]},fetcher:forbidden}),[{id,ownerUid:uid}]);assert.equal(calls,1)
 for(const reason of ['gRPC HTTP 412, status 7','gRPC HTTP 200, status 7','gRPC HTTP 200, status 16','gRPC HTTP 403, status 2','Invalid gRPC envelope','gRPC timeout']){
  calls=0;await assert.rejects(collectOwnerCandidates(uid,[],{grpcFetcher:async()=>{calls++;throw Error(reason)},fetcher:forbidden}));assert.equal(calls,1)
 }
})
test('an unavailable personal-video RPC does not suppress the final public archive lookup',async()=>{
 for(const status of [2,12]){
  let calls=0,web=0;const diagnostics=[]
  const rows=await collectOwnerCandidates(uid,diagnostics,{grpcFetcher:async(owner,steps,options)=>{calls++;assert.equal(owner,uid);if(!options.personal)throw Error('Empty anonymous gRPC response after bounded recovery');throw Error('gRPC HTTP 200, status '+status)},fetcher:async(url,options)=>{web++;assert.equal(new URL(url).hostname,'api.bilibili.com');assert.equal(new URL(url).searchParams.get('mid'),uid);assert.equal(options.headers.Cookie,undefined);return Response.json({code:0,data:{archives:[archive]}})}})
  assert.equal(calls,2);assert.equal(web,1);assert.equal(rows[0].ownerUid,uid);assert.equal(rows.coverage.fallback,'official-owner-archives')
 }
})
test('official archive candidates still require independent matching gRPC owner, BV and exact publication date',async()=>{
 const result=await runRoutes(async()=>Response.json({code:0,data:{archives:[archive]}}),async()=>{throw Error('No target-owned video metadata returned')},'grpc',async()=>({code:0,data:{bvid:id,pubdate:published,title:'Verified title',owner:{mid:uid,name:'Verified owner'}}}),uid)
 assert.equal(result.passed,true);result.runtime='github-actions';const snapshot=buildSnapshot(result,null,Date.now(),'123',uid);assert.equal(snapshot.items[0].published,published);assert.equal(snapshot.items[0].name,'Verified title');assert.equal(snapshot.uid,uid)
 const foreign=await runRoutes(async()=>Response.json({code:0,data:{archives:[archive]}}),async()=>{throw Error('No target-owned video metadata returned')},'grpc',async()=>({code:0,data:{bvid:id,pubdate:published,owner:{mid:'999'}}}),uid)
 assert.equal(foreign.passed,false);assert.throws(()=>buildSnapshot({...foreign,runtime:'github-actions'},snapshot,Date.now(),'123',uid))
 const changedDate=await runRoutes(async()=>Response.json({code:0,data:{archives:[archive]}}),async()=>{throw Error('No target-owned video metadata returned')},'grpc',async()=>({code:0,data:{bvid:id,pubdate:published+1,owner:{mid:uid}}}),uid)
 assert.equal(changedDate.passed,false);assert.match(changedDate.routes[0].skipped[0].error,/publication time mismatch/)
 for(const changed of [{upMid:999},{bvid:'not-a-video'},{pubdate:Math.floor(Date.now()/1000)+3600}])assert.throws(()=>normalizeOwnerArchives({code:0,data:{archives:[{...archive,...changed}]}},uid))
 assert.equal(normalizeOwnerArchives({code:0,data:{archives:[archive,archive]}},uid).length,1)
})
