import { appendFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
import { UID } from './probe.mjs'
import { runRoutes } from './routes.mjs'
import { fetchDynamics, publicImage } from './grpc.mjs'

export function buildSnapshot(result, previous, now = Date.now(), runId = '',uid=UID) {
  const route = result.routes?.find(value => value.name === 'grpc-video-dynamics' && value.passed)
  const fetchedAt = Date.parse(result.checkedAt)
  if (!/^[1-9]\d{0,19}$/.test(uid) || result.uid&&result.uid!==uid || result.runtime !== 'github-actions' || result.cookieUsed !== false || !result.passed || !route || !route.items?.length || route.ownerVerification?.uid !== uid || !Number.isSafeInteger(fetchedAt) || fetchedAt > now + 300000) throw Error('No verified cloud result; previous snapshot retained')
  const avatar = publicImage(route.ownerVerification.avatar) || (previous?.uid === uid && publicImage(previous.avatar))
  const merged = new Map()
  for (const item of [...(previous?.uid === uid ? previous.items || [] : []), ...route.items]) {
    if (item.ownerUid !== uid || !/^BV[0-9A-Za-z]{10}$/.test(item.id) || typeof item.name !== 'string' || !item.name.trim() || !Number.isSafeInteger(item.published) || item.published <= 0 || item.published * 1000 > now + 300000) throw Error('Invalid snapshot item')
    const cover = publicImage(item.cover) || merged.get(item.id)?.cover
    merged.set(item.id, { ...(cover ? { cover } : {}), kind: 'video', id: item.id, name: item.name.trim().slice(0, 200), published: item.published, ownerUid: uid, exclusive: item.exclusive === true || /充电专属/.test(item.name) || merged.get(item.id)?.exclusive === true })
  }
  const items = [...merged.values()].sort((a, b) => b.published - a.published || a.id.localeCompare(b.id)).slice(0, 60)
  return { schemaVersion: 1, uid, ...(avatar ? { avatar } : {}), authorName:route.ownerVerification.name||previous?.authorName||'', source: 'github-actions-grpc', authMode: 'anonymous', fetchedAt, verificationRun: /^\d+$/.test(runId) ? `https://github.com/FenLynn/push/actions/runs/${runId}` : '', items }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  let updated = false
  try {
    const uid=process.env.COLLECT_UID||UID
    if(!/^[1-9]\d{0,19}$/.test(uid))throw Error('Invalid collection UID')
    const file = `data/${uid}.json`, previous = existsSync(file) ? JSON.parse(readFileSync(file, 'utf8')) : null
    const result = await runRoutes(fetch, fetchDynamics, 'grpc',undefined,uid)
    console.log('PROBE_RESULT=' + JSON.stringify(result))
    const snapshot = buildSnapshot(result, previous, Date.now(), process.env.GITHUB_RUN_ID || '',uid)
    mkdirSync('data', { recursive: true })
    writeFileSync(file, JSON.stringify(snapshot, null, 2) + '\n')
    updated = true
    console.log(JSON.stringify({ updated, count: snapshot.items.length, latest: snapshot.items[0], cookieUsed: false }))
  } catch (error) {
    console.log('::warning::Anonymous collection did not produce a verified snapshot; previous data retained.')
    console.log(JSON.stringify({ updated: false, error: error.message, cookieUsed: false }))
  }
  if (process.env.GITHUB_OUTPUT) appendFileSync(process.env.GITHUB_OUTPUT, `updated=${updated}\n`)
  if (process.env.GITHUB_STEP_SUMMARY) appendFileSync(process.env.GITHUB_STEP_SUMMARY, `## Public upload snapshot\n\n${updated ? 'Verified snapshot ready for publication.' : 'No verified update; previous snapshot retained.'}\n\nNo Cookie. Bounded recovery only for successful empty gRPC responses.\n`)
}
