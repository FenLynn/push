import assert from 'node:assert/strict'
import test from 'node:test'
import { bytesField, numberField, decodeFields, parseDynamics, aidToBvid, parseVideoDetails } from '../scripts/grpc.mjs'
import { normalizeApp, normalizeWbi, runRoutes, signWbi } from '../scripts/routes.mjs'
import { UID } from '../scripts/probe.mjs'

const video = { bvid: 'BV1sskWzaEet', title: 'Target upload', ctime: 1796359764 }
test('APP normalizer excludes live replays and non-video cards', () => {
  const data = { code: 0, data: { item: [{ ...video, goto: 'av', author: '新雨_Paul' }, { ...video, goto: 'av', is_live_playback: true }, { ...video, goto: 'article' }] } }
  assert.equal(normalizeApp(data).length, 1)
  assert.throws(() => normalizeApp({ code: -400 }))
})
test('WBI normalizer requires the requested owner', () => {
  const item = { ...video, mid: Number(UID), created: video.ctime }
  assert.equal(normalizeWbi({ code: 0, data: { list: { vlist: [item, { ...item, mid: 123 }] } } }).length, 1)
})
test('public WBI signing is deterministic and rejects missing keys', () => {
  const nav = { data: { wbi_img: { img_url: 'https://i0.hdslb.com/' + 'a'.repeat(32) + '.png', sub_url: 'https://i0.hdslb.com/' + 'b'.repeat(32) + '.png' } } }
  assert.match(signWbi({ mid: UID }, nav, 1796359764000), /^mid=450057491&wts=1796359764&w_rid=[a-f0-9]{32}$/)
  assert.throws(() => signWbi({}, {}))
})
test('protobuf decoder rejects truncated input and preserves 64-bit values', () => {
  assert.equal(decodeFields(numberField(1, 9007199254740993n)).get(1)[0], 9007199254740993n)
  assert.throws(() => decodeFields(Buffer.from([10, 8, 1])))
})
test('gRPC extraction excludes forwards and other authors, retaining pinned identity', () => {
  const card = (uid, type = 2, pinned = false) => {
    const author = Buffer.concat([numberField(1, uid), bytesField(2, '12-04'), numberField(13, pinned ? 1 : 0)])
    const archive = Buffer.concat([bytesField(1, video.title), bytesField(26, video.bvid)])
    return bytesField(1, Buffer.concat([numberField(1, type), bytesField(3, bytesField(2, author)), bytesField(3, bytesField(5, bytesField(2, archive)))]))
  }
  const items = parseDynamics(Buffer.concat([card(UID, 1), card(123), card(UID, 2, true), card(UID)]), UID)
  assert.equal(items.length, 1)
  assert.equal(items[0].ownerUid, UID)
  assert.equal(items[0].pinned, true)
})
test('gRPC details preserve verified owner and publication time', () => {
  const owner = Buffer.concat([numberField(1, UID), bytesField(2, '新雨_Paul')])
  const arc = Buffer.concat([numberField(1, 117726194439478n), bytesField(7, video.title), numberField(8, video.ctime), bytesField(22, owner)])
  const parsed = parseVideoDetails(Buffer.concat([bytesField(1, arc), bytesField(14, video.bvid)]))
  const post = Buffer.concat([bytesField(6, 'http://i0.hdslb.com/bfs/archive/v.jpg'),
    bytesField(22, Buffer.concat([owner, bytesField(3, 'http://i1.hdslb.com/bfs/face/u.png')]))])
  const withImages = parseVideoDetails(bytesField(1, post))
  assert.equal(withImages.data.pic, 'https://i0.hdslb.com/bfs/archive/v.jpg')
  assert.equal(withImages.data.owner.face, 'https://i1.hdslb.com/bfs/face/u.png')
  assert.equal(parsed.data.owner.mid, UID)
  assert.equal(parsed.data.pubdate, video.ctime)
  assert.equal(parsed.data.bvid, video.bvid)
})
test('supports AV-only gRPC cards using independently known AV/BV pairs', () => {
  assert.equal(aidToBvid(170001), 'BV17x411w7KC')
  assert.equal(aidToBvid(117726194439478n), 'BV1sskWzaEet')
  assert.equal(aidToBvid(117505959923842n), 'BV1RTn96fEBy')
  const author = bytesField(3, bytesField(2, numberField(1, UID)))
  const archive = Buffer.concat([bytesField(1, video.title), numberField(7, 117726194439478n)])
  const dynamic = bytesField(3, bytesField(5, bytesField(2, archive)))
  const payload = bytesField(1, Buffer.concat([numberField(1, 2), author, dynamic]))
  assert.equal(parseDynamics(payload, UID)[0].id, video.bvid)
})
test('includes publicly visible exclusive-video metadata without treating it as free content', () => {
  const author = bytesField(3, bytesField(2, numberField(1, UID)))
  const archive = Buffer.concat([bytesField(1, video.title), numberField(7, 117726194439478n)])
  const dynamic = bytesField(3, bytesField(5, bytesField(20, bytesField(1, archive))))
  const payload = bytesField(1, Buffer.concat([numberField(1, 2), author, dynamic]))
  const item = parseDynamics(payload, UID)[0]
  assert.equal(item.id, video.bvid)
  assert.equal(item.exclusive, true)
})
test('route comparison attempts each protocol once and never adds credentials', async () => {
  let calls = 0, grpcCalls = 0
  const result = await runRoutes(async (url, options) => {
    calls++; assert.deepEqual(Object.keys(options.headers).sort(), ['Accept', 'Referer'])
    return new Response('blocked', { status: 412 })
  }, async () => { grpcCalls++; throw Error('gRPC blocked') })
  assert.equal(result.passed, false)
  assert.equal(calls, 2)
  assert.equal(grpcCalls, 1)
  assert.equal(result.routes.length, 3)
})
test('gRPC uses real video-detail dates to sort pinned and ordinary uploads', async () => {
  const ordinary = 'BV1upsA6HEwR'
  const result = await runRoutes(async () => { throw Error('Web endpoint must not be called') }, async () => [{id:video.bvid,name:'Pinned',ownerUid:UID,pinned:true},{id:ordinary,name:'New ordinary',ownerUid:UID,pinned:false}], 'grpc', async id => ({code:0,data:{bvid:id,pubdate:video.ctime+(id===ordinary?1000:0),title:id,pic:'https://i0.hdslb.com/bfs/archive/'+id+'.webp',owner:{mid:UID,name:'Verified public name',face:'https://i1.hdslb.com/bfs/face/u.png'}}}))
  assert.equal(result.passed, true)
  assert.equal(result.routes[0].items[0].id, ordinary)
  assert.equal(result.routes[0].ownerVerification.name, 'Verified public name')
  assert.equal(result.routes[0].ownerVerification.avatar, 'https://i1.hdslb.com/bfs/face/u.png')
  assert.equal(result.routes[0].items[0].cover, 'https://i0.hdslb.com/bfs/archive/'+ordinary+'.webp')
})
test('gRPC refuses a foreign detail owner even if the dynamic card matches', async () => {
  const result = await runRoutes(async () => { throw Error('Web endpoint must not be called') }, async () => [{id:video.bvid,name:'Video',ownerUid:UID}], 'grpc', async id => ({code:0,data:{bvid:id,pubdate:video.ctime,owner:{mid:'123'}}}))
  assert.equal(result.passed, false)
  assert.match(result.routes[0].skipped[0].error, /does not confirm/)
})

test('collection backfill reserves room for more than one recent series',async()=>{
  const seeds=[{id:video.bvid,name:'Series A',ownerUid:UID},{id:'BV1upsA6HEwR',name:'Series B',ownerUid:UID}]
  const series=prefix=>Array.from({length:20},(_,i)=>({id:'BV1Qh411'+prefix+String.fromCharCode(65+i)+'a',name:'Related',ownerUid:UID}))
  const first=series('A'),second=series('B')
  const result=await runRoutes(async()=>{throw Error('Web must not be called')},async()=>seeds.map(v=>({...v})),'grpc',async id=>({code:0,data:{bvid:id,title:id,pubdate:video.ctime,owner:{mid:UID,name:'Public author'},collection:id===seeds[0].id?first:id===seeds[1].id?second:[]}}))
  assert.equal(result.passed,true)
  const ids=new Set(result.routes[0].items.map(v=>v.id))
  assert.ok(ids.has(first.at(-1).id));assert.ok(ids.has(second.at(-1).id));assert.ok(ids.size<=30)
})
