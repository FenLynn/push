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
test('only verified CDN links survive merging; missing images do not erase earlier ones', () => {
  const avatar = 'https://i1.hdslb.com/bfs/face/user.png', cover = 'https://i0.hdslb.com/bfs/archive/vid.jpg'
  const withImages = (face, pic) => ({ ...result, routes: [{ ...result.routes[0],
    ownerVerification: { uid: UID, avatar: face }, items: [{ ...item, cover: pic }] }] })
  const previous = buildSnapshot(withImages(avatar, cover), null, now)
  const retained = buildSnapshot(result, previous, now)
  assert.equal(retained.avatar, avatar)
  assert.equal(retained.items.length, 1)
  assert.equal(retained.items[0].cover, cover)
  assert.equal(buildSnapshot(result, { ...previous, uid: '123' }, now).avatar, undefined)
  for (const bad of [cover + '?token=abc', cover.replace('.com', '.com.example'), 'data:image/jpeg;base64,AAAA', 'https://i1.hdslb.com/bfs/../test.png']) {
    const next = buildSnapshot(withImages(bad, bad), null, now)
    assert.equal(next.avatar, undefined)
    assert.equal(next.items[0].cover, undefined)
  }
  const updated = buildSnapshot(withImages(avatar, cover.replace('vid','new')), retained, now)
  assert.equal(updated.items.length, 1)
  assert.equal(updated.items[0].cover, cover.replace('vid','new'))
})
