import test from 'node:test'
import assert from 'node:assert/strict'
import {collectionUids,addedUids} from '../scripts/subscriptions.mjs'
import {runRoutes} from '../scripts/routes.mjs'
import {buildSnapshot} from '../scripts/collect.mjs'
test('registry and manual inputs accept only bounded unique owner IDs',()=>{
  assert.deepEqual(collectionUids({schemaVersion:1,uids:['450057491','946974','946974']}),['450057491','946974'])
  assert.deepEqual(collectionUids({schemaVersion:1,uids:[]}),[])
  for(const value of ['0','../secrets','1,https://example.com','1,'])assert.throws(()=>collectionUids({schemaVersion:1,uids:[]},value))
  assert.deepEqual(addedUids({schemaVersion:1,uids:['2','3']},{schemaVersion:1,uids:['1','2']}),['3'])
  assert.deepEqual(addedUids({schemaVersion:1,uids:['2']},{schemaVersion:1,uids:['1','2']}),[])
})
test('additional owners use their own verified metadata without Paul-specific date or owner assumptions',async()=>{
  const uid='946974',id='BV1Qh411j7FK',published=1700000000
  const result=await runRoutes(()=>{throw Error('Web APIs must not be used')},async owner=>{assert.equal(owner,uid);return [{id,name:'Public upload',ownerUid:uid}]},'grpc',async()=>({code:0,data:{bvid:id,pubdate:published,title:'Verified title',owner:{mid:uid,name:'影视飓风'}}}),uid)
  assert.equal(result.passed,true);result.runtime='github-actions'
  const snapshot=buildSnapshot(result,null,Date.now(),'123',uid);assert.equal(snapshot.uid,uid);assert.equal(snapshot.items[0].ownerUid,uid);assert.equal(snapshot.authorName,'影视飓风')
  assert.throws(()=>buildSnapshot(result,null,Date.now(),'123','450057491'))
})
