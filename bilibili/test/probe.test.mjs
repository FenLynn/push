import assert from 'node:assert/strict'
import test from 'node:test'
import { UID, normalizeArchives, runProbe } from '../scripts/probe.mjs'

const newest = { upMid: Number(UID), bvid: 'BV1sskWzaEet', title: 'Public upload', pubdate: 1796359764 }
const older = { ...newest, bvid: 'BV1upsA6HEwR', pubdate: 1794833795 }
const payload = archives => ({ code: 0, data: { archives } })

test('accepts target owner and sorts uploads by publication time', () => {
  assert.deepEqual(normalizeArchives(payload([older, newest])).map(item => item.id), [newest.bvid, older.bvid])
})

test('rejects unrelated authors, duplicate IDs, stale lists and future dates', () => {
  for (const items of [[{ ...newest, upMid: 123 }], [newest, newest], [older], [{ ...newest, pubdate: Math.floor(Date.now() / 1000) + 3600 }]]) assert.throws(() => normalizeArchives(payload(items)))
})

test('verifies latest video details without sending Cookie or Authorization', async () => {
  const calls = []
  const result = await runProbe(async (url, options) => {
    calls.push(url)
    assert.deepEqual(Object.keys(options.headers).sort(), ['Accept', 'Referer'])
    assert.equal(options.redirect, 'error')
    return Response.json(calls.length === 1 ? payload([newest]) : { code: 0, data: { bvid: newest.bvid, pubdate: newest.pubdate, owner: { mid: Number(UID), name: '新雨_Paul' } } })
  })
  assert.equal(result.passed, true)
  assert.equal(calls.length, 2)
})

test('stops on HTTP 412 without parsing challenge pages or retrying', async () => {
  let count = 0
  const result = await runProbe(async () => { count++; return new Response('<html>challenge</html>', { status: 412 }) })
  assert.equal(result.passed, false)
  assert.match(result.error, /HTTP 412/)
  assert.equal(count, 1)
})

test('does not pass when the video detail owner differs', async () => {
  let count = 0
  const result = await runProbe(async () => Response.json(++count === 1 ? payload([newest]) : { code: 0, data: { bvid: newest.bvid, pubdate: newest.pubdate, owner: { mid: 123 } } }))
  assert.equal(result.passed, false)
  assert.match(result.error, /does not confirm/)
})
