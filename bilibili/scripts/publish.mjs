import { readFileSync } from 'node:fs'

const repo = process.env.GITHUB_REPOSITORY, token = process.env.GITHUB_TOKEN
if (repo !== 'FenLynn/push' || !token) throw Error('Repository-scoped publishing context required')
const uid=process.env.COLLECT_UID||'450057491'
if(!/^[1-9]\d{0,19}$/.test(uid))throw Error('Invalid publication owner')
const path = `bilibili/data/${uid}.json`, content = readFileSync(`data/${uid}.json`)
if (content.length > 90000) throw Error('Snapshot exceeds size limit')
const snapshot = JSON.parse(content.toString('utf8')), now = Date.now()
if (snapshot.schemaVersion !== 1 || snapshot.uid !== uid || snapshot.authMode !== 'anonymous' || snapshot.source !== 'github-actions-grpc' || !Number.isSafeInteger(snapshot.fetchedAt) || snapshot.fetchedAt > now + 300000 || snapshot.fetchedAt < now - 7 * 86400000 || !Array.isArray(snapshot.items) || !snapshot.items.length || snapshot.items.length > 60) throw Error('Verified recent snapshot required')
for (const item of snapshot.items) if (item.ownerUid !== snapshot.uid || !/^BV[0-9A-Za-z]{10}$/.test(item.id) || !Number.isSafeInteger(item.published) || item.published <= 0 || item.published * 1000 > now + 300000) throw Error('Invalid snapshot video')
const url = `https://api.github.com/repos/${repo}/contents/${path}`
const headers = { Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28', 'Content-Type': 'application/json', 'User-Agent': 'public-upload-snapshot' }
for(let attempt=0;attempt<4;attempt++){
  const previous = await fetch(url, { headers, signal: AbortSignal.timeout(15000) })
  if (!previous.ok && previous.status !== 404) throw Error('Cannot read snapshot revision: ' + previous.status)
  const sha = previous.ok ? (await previous.json()).sha : undefined
  const response = await fetch(url, { method: 'PUT', headers, signal: AbortSignal.timeout(15000), body: JSON.stringify({ message: 'Update verified public upload snapshot', branch: 'main', content: content.toString('base64'), ...(sha ? { sha } : {}) }) })
  if(response.ok)break
  if(response.status!==409||attempt===3)throw Error('Snapshot publish failed: ' + response.status)
  await new Promise(resolve=>setTimeout(resolve,500*(attempt+1)))
}
console.log('Published verified public metadata to the Bilibili module.')
