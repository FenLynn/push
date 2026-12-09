import assert from 'node:assert/strict'
import test from 'node:test'
import { buildSnapshot } from '../scripts/collect.mjs'
import { UID } from '../scripts/probe.mjs'

const now = 1796786400000, item = { id: 'BV1sskWzaEet', name: 'Public upload', published: 1796359764, ownerUid: UID }
const result = { runtime: 'github-actions', checkedAt: new Date(now).toISOString(), cookieUsed: false, passed: true, routes: [{ name: 'grpc-video-dynamics', passed: true, ownerVerification: { uid: UID }, items: [item] }] }
test('snapshot merges verified history, deduplicates IDs and uses real publication order', () => {
  const previous = { uid: UID, items: [{ ...item, name: 'Old title' }, { ...item, id: 'BV1RTn96fEBy', published: 1793002032 }] }
  const snapshot = buildSnapshot(result, previous, now, '48219168823')
  assert.equal(snapshot.items.length, 2)
  assert.equal(snapshot.items[0].name, item.name)
  assert.equal(snapshot.fetchedAt, now)
  assert.match(snapshot.verificationRun, /48219168823$/)
})
test('failed, empty, local, future and foreign-owner results cannot replace a good snapshot', () => {
  for (const change of [{ passed: false }, { runtime: 'local' }, { checkedAt: new Date(now + 600000).toISOString() }, { routes: [] }, { routes: [{ ...result.routes[0], items: [{ ...item, ownerUid: '123' }] }] }]) assert.throws(() => buildSnapshot({ ...result, ...change }, null, now))
})
test('collection metadata cannot erase a known exclusive label',()=>{
  const previous={uid:UID,items:[{...item,exclusive:true}]}
  assert.equal(buildSnapshot(result,previous,now).items[0].exclusive,true)
  const titled={...result,routes:[{...result.routes[0],items:[{...item,name:'【直播回放】充电专属直播'}]}]}
  assert.equal(buildSnapshot(titled,null,now).items[0].exclusive,true)
})
