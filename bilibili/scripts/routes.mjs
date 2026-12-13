import { createHash } from 'node:crypto'
import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
import { UID, readJson, verifyOwner } from './probe.mjs'
import { fetchDynamics, fetchVideoDetails } from './grpc.mjs'

const mixin = [46,47,18,2,53,8,23,32,15,50,10,31,58,3,45,35,27,43,5,49,33,9,42,19,29,28,14,39,12,38,41,13,37,48,7,16,24,55,40,61,26,17,0,1,60,51,30,4,22,25,54,21,56,59,6,63,57,62,11,36,20,34,44,52]
export function signWbi(values, nav, now = Date.now()) {
  const source = [nav.data?.wbi_img?.img_url, nav.data?.wbi_img?.sub_url].map(url => {
    const name = new URL(url).pathname.split('/').pop().split('.')[0]
    if (!/^[a-f0-9]{32}$/i.test(name)) throw Error('Invalid public WBI key')
    return name
  }).join('')
  const key = mixin.map(i => source[i]).join('').slice(0, 32)
  const params = { ...values, wts: String(Math.floor(now / 1000)) }
  const query = Object.keys(params).sort().map(name => encodeURIComponent(name) + '=' + encodeURIComponent(String(params[name]).replace(/[!'()*]/g, ''))).join('&')
  return query + '&w_rid=' + createHash('md5').update(query + key).digest('hex')
}

export function normalizeApp(data) {
  if (data?.code !== 0 || !Array.isArray(data.data?.item)) throw Error('APP upload list not available')
  const items = data.data.item.filter(item => item.goto === 'av' && !item.is_live_playback).map(item => ({ id: item.bvid, name: item.title, published: item.ctime, authorName: item.author }))
  if (!items.length) throw Error('APP returned no regular uploads')
  return items.sort((a, b) => b.published - a.published).slice(0, 12)
}

export function normalizeWbi(data) {
  if (data?.code !== 0 || !Array.isArray(data.data?.list?.vlist)) throw Error('WBI upload list not available')
  const items = data.data.list.vlist.filter(item => String(item.mid) === UID).map(item => ({ id: item.bvid, name: item.title, published: item.created, ownerUid: UID }))
  if (!items.length) throw Error('WBI returned no target-owned uploads')
  return items.sort((a, b) => b.published - a.published).slice(0, 12)
}

export function normalizeOwnerArchives(data,uid,now=Date.now()){
  if(data?.code!==0||!Array.isArray(data.data?.archives)||!data.data.archives.length)throw Error('Official archives unavailable')
  const seen=new Set(),items=[]
  for(const value of data.data.archives){
    if(String(value.upMid)!==uid||!/^BV[0-9A-Za-z]{10}$/.test(value.bvid)||typeof value.title!=='string'||!value.title.trim()||!Number.isSafeInteger(value.pubdate)||value.pubdate<1||value.pubdate*1000>now+300000)throw Error('Official archive identity invalid')
    if(seen.has(value.bvid))continue;seen.add(value.bvid);items.push({id:value.bvid,name:value.title.trim().slice(0,200),ownerUid:uid,published:value.pubdate,exclusive:/充电专属/.test(value.title)})
  }
  return items.sort((a,b)=>b.published-a.published||a.id.localeCompare(b.id)).slice(0,12)
}

export async function collectOwnerCandidates(uid,diagnostics,{fetcher=fetch,grpcFetcher=fetchDynamics}={}){
  const limits=uid===UID?{}:{maxPages:4,target:12}
  // gRPC UNKNOWN(2) or UNIMPLEMENTED(12) means this RPC is unavailable, not
  // that another documented public catalog is forbidden. PERMISSION_DENIED,
  // UNAUTHENTICATED, HTTP denial and malformed payloads remain final.
  const unavailable=error=>/Empty anonymous gRPC response|No target-owned video metadata/.test(error.message)||/^gRPC HTTP 200, status (2|12)$/.test(error.message)
  try{return await grpcFetcher(uid,diagnostics,limits)}catch(error){
    // Explicit platform denial is final. An empty or unsupported public feed
    // warrants one alternate public feed and one anonymous archive lookup.
    if(!unavailable(error))throw error
  }
  try{const items=await grpcFetcher(uid,diagnostics,{...limits,personal:true});items.coverage={...items.coverage,fallback:'personal-videos'};return items}catch(error){
    if(!unavailable(error))throw error
  }
  const data=await readJson(`https://api.bilibili.com/x/series/recArchivesByKeywords?mid=${uid}&keywords=&pn=1&ps=12`,'official-owner-archives',diagnostics,fetcher,uid)
  const items=normalizeOwnerArchives(data,uid);items.coverage={pages:1,hasMore:!!data.data?.page&&Number(data.data.page.total)>items.length,fallback:'official-owner-archives'};return items
}

export async function runRoutes(fetcher = fetch, grpcFetcher = fetchDynamics, routeName = 'all', detailFetcher = fetchVideoDetails,uid=UID) {
  if(!/^[1-9]\d{0,19}$/.test(uid))throw Error('Invalid owner UID')
  if(uid!==UID&&routeName!=='grpc')throw Error('Additional owners use only the verified anonymous gRPC route')
  const result = { checkedAt: new Date().toISOString(), runtime: process.env.GITHUB_ACTIONS === 'true' ? 'github-actions' : 'local', uid, cookieUsed: false, accessKeyUsed: false, passed: false, routes: [] }
  const details = new Map()
  const routes = [
    ['app-cursor', async diagnostics => normalizeApp(await readJson(`https://app.biliapi.com/x/v2/space/archive/cursor?vmid=${UID}&order=pubdate&ps=12&mobi_app=web&platform=web`, 'app-cursor', diagnostics, fetcher))],
    ['anonymous-wbi', async diagnostics => {
      const nav = await readJson('https://api.bilibili.com/x/web-interface/nav', 'public-signing-key', diagnostics, fetcher)
      const query = signWbi({ mid: UID, pn: '1', ps: '12', order: 'pubdate', platform: 'web' }, nav)
      return normalizeWbi(await readJson('https://api.bilibili.com/x/space/wbi/arc/search?' + query, 'wbi-archives', diagnostics, fetcher))
    }],
    ['grpc-video-dynamics', diagnostics => collectOwnerCandidates(uid,diagnostics,{fetcher,grpcFetcher})]
  ]
  if (!['all', 'grpc'].includes(routeName)) throw Error('Unsupported route selection')
  for (const [name, collect] of routes.filter(([name]) => routeName === 'all' || name === 'grpc-video-dynamics')) {
    const route = { name, passed: false, readSucceeded: false, diagnostics: [] }; result.routes.push(route)
    try {
      const items = await collect(route.diagnostics)
      if (!items.length || items.some(item => !/^BV[0-9A-Za-z]{10}$/.test(item.id))) throw Error('Invalid video IDs')
      if (new Set(items.map(item => item.id)).size !== items.length) throw Error('Duplicate video IDs')
      route.readSucceeded = true; route.count = items.length; route.items = items
      route.coverage = items.coverage
      if (name === 'grpc-video-dynamics') route.semantics = 'Target-owned video dynamics; may include livestream replays'
      if (name === 'grpc-video-dynamics') {
        // A pinned video can be older than an ordinary card: use verified dates,
        // and never fabricate publication dates from relative display labels.
        const verified = [], started = Date.now()
        const queued = new Set(items.map(item=>item.id))
        route.skipped = []
        for (const item of items) {
          if (Date.now() - started > 120000) { route.partial = true; break }
          try {
          const detail = await detailFetcher(item.id, route.diagnostics)
          verifyOwner(detail, { id: item.id, published: detail.data?.pubdate },uid)
          if(item.published!==undefined&&item.published!==detail.data.pubdate)throw Error('Archive and detail publication time mismatch')
          if (!Number.isSafeInteger(detail.data.pubdate) || detail.data.pubdate <= 0 || detail.data.pubdate * 1000 > Date.now() + 300000) throw Error('Invalid gRPC video publication time')
          item.published = detail.data.pubdate
          item.name = detail.data.title || item.name
          if (detail.data.pic) item.cover = detail.data.pic
          details.set(item.id, Promise.resolve(detail))
          verified.push(item)
          for(const related of (detail.data.collection||[]).slice(-10).reverse()){
            if(items.length>=30)break
            if(related.ownerUid===uid&&!queued.has(related.id)){queued.add(related.id);items.push(related)}
          }
          } catch (error) { route.skipped.push({ id: item.id, error: error.message }); route.partial = true }
        }
        if (!verified.length) throw Error('No video metadata could be independently verified')
        items.splice(0, items.length, ...verified)
        route.count = items.length
        items.sort((a, b) => b.published - a.published)
      }
      const latest = items[0]
      if (!details.has(latest.id)) details.set(latest.id, readJson(`https://api.bilibili.com/x/web-interface/wbi/view?bvid=${latest.id}`, 'latest-owner-and-date', route.diagnostics, fetcher))
      const detail = await details.get(latest.id)
      const published = latest.published ?? detail.data?.pubdate
      if (!Number.isSafeInteger(published) || published<=0 || uid===UID&&published < 1796359764 || published * 1000 > Date.now() + 300000) throw Error('Latest date could not be confirmed')
      route.ownerVerification = verifyOwner(detail, { id: latest.id, published },uid)
      if (detail.data.owner.face) route.ownerVerification.avatar = detail.data.owner.face
      route.passed = true
    } catch (error) { route.error = error.message }
  }
    result.passed = result.routes.some(route => route.passed)
  return result
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const result = await runRoutes(fetch, fetchDynamics, process.env.PROBE_ROUTE || 'all')
  mkdirSync('results', { recursive: true })
  writeFileSync('results/routes.json', JSON.stringify(result, null, 2) + '\n')
  console.log('PROBE_RESULT=' + JSON.stringify(result))
  if (process.env.GITHUB_STEP_SUMMARY) appendFileSync(process.env.GITHUB_STEP_SUMMARY, `## Anonymous route comparison\n\nNo Cookie or access key. Bounded empty-response recovery; TLS verification enabled.\n\n\`\`\`json\n${JSON.stringify(result, null, 2)}\n\`\`\`\n`)
  if (!result.passed) process.exitCode = 1
}
