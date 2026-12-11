import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'

export const UID = '450057491'
const MIN_KNOWN_PUBDATE = 1796359764
const BV = /^BV[0-9A-Za-z]{10}$/

export function normalizeArchives(data, now = Date.now()) {
  if (data?.code !== 0 || !Array.isArray(data.data?.archives) || !data.data.archives.length) throw Error('No successful nonempty upload list')
  const items = data.data.archives.map(item => {
    if (String(item.upMid) !== UID) throw Error('Upload owner mismatch')
    if (!BV.test(item.bvid) || typeof item.title !== 'string' || !item.title.trim()) throw Error('Invalid upload identity')
    if (!Number.isSafeInteger(item.pubdate) || item.pubdate <= 0 || item.pubdate * 1000 > now + 300000) throw Error('Invalid publication time')
    return { kind: 'video', id: item.bvid, name: item.title.trim(), published: item.pubdate, ownerUid: UID }
  })
  if (new Set(items.map(item => item.id)).size !== items.length) throw Error('Duplicate upload IDs')
  items.sort((a, b) => b.published - a.published || a.id.localeCompare(b.id))
  if (items[0].published < MIN_KNOWN_PUBDATE) throw Error('List is older than the independently observed latest upload')
  return items.slice(0, 12)
}

export function verifyOwner(data, item,uid=UID) {
  if (data?.code !== 0 || String(data.data?.owner?.mid) !== uid || data.data?.bvid !== item.id || data.data?.pubdate !== item.published) throw Error('Video detail does not confirm the owner, ID and publication time')
  return { uid, name: data.data.owner.name, videoId: item.id, published: item.published }
}

export async function readJson(url, stage, diagnostics, fetcher = fetch,uid=UID) {
  const step = { stage, cookieUsed: false }
  diagnostics.push(step)
  const response = await fetcher(url, {
    headers: { Accept: 'application/json', Referer: `https://space.bilibili.com/${uid}/` },
    redirect: 'error',
    signal: AbortSignal.timeout(12000)
  })
  step.http = response.status
  if (!response.ok) throw Error(`${stage}: HTTP ${response.status}`)
  const reader = response.body.getReader(), chunks = []
  let size = 0
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > 512000) throw Error(`${stage}: response too large`)
      chunks.push(value)
    }
  } finally { await reader.cancel().catch(() => {}) }
  let data
  try { data = JSON.parse(Buffer.concat(chunks).toString('utf8')) }
  catch { throw Error(`${stage}: non-JSON response`) }
  if (Number.isInteger(data.code)) step.code = data.code
  return data
}

export async function runProbe(fetcher = fetch) {
  const result = { checkedAt: new Date().toISOString(), runtime: process.env.GITHUB_ACTIONS === 'true' ? 'github-actions' : 'local', uid: UID, cookieUsed: false, passed: false, diagnostics: [] }
  try {
    const url = `https://api.bilibili.com/x/series/recArchivesByKeywords?mid=${UID}&keywords=&pn=1&ps=12`
    const data = await readJson(url, 'archives', result.diagnostics, fetcher)
    const items = normalizeArchives(data)
    result.count = items.length
    result.items = items
    const detail = await readJson(`https://api.bilibili.com/x/web-interface/wbi/view?bvid=${items[0].id}`, 'owner-verification', result.diagnostics, fetcher)
    result.ownerVerification = verifyOwner(detail, items[0])
    result.passed = true
  } catch (error) { result.error = error.message }
  return result
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const result = await runProbe()
  mkdirSync('results', { recursive: true })
  writeFileSync('results/probe.json', JSON.stringify(result, null, 2) + '\n')
  console.log('PROBE_RESULT=' + JSON.stringify(result))
  if (process.env.GITHUB_STEP_SUMMARY) appendFileSync(process.env.GITHUB_STEP_SUMMARY, `## Anonymous upload probe\n\n${result.passed ? 'PASS' : 'NOT VERIFIED'} — no Cookie, no automatic retry.\n\n\`\`\`json\n${JSON.stringify(result, null, 2)}\n\`\`\`\n`)
  if (!result.passed) process.exitCode = 1
}
