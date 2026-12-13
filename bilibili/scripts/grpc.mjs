import { connect } from 'node:http2'
import { randomBytes } from 'node:crypto'
import { gunzipSync } from 'node:zlib'

// Protocol field definitions: yllhwa/RSSWorker, src/lib/bilibili/gen/bilibili/.
// Use native HTTP/2 with normal certificate validation; no third-party TLS stack.
export function varint(value) {
  let n = BigInt(value); const bytes = []
  if (n < 0n) throw Error('Negative varint')
  do { bytes.push(Number(n & 127n) | (n > 127n ? 128 : 0)); n >>= 7n } while (n)
  return Buffer.from(bytes)
}
export const numberField = (field, value) => Buffer.concat([varint(field * 8), varint(value)])
export const bytesField = (field, value) => { const bytes = Buffer.from(value); return Buffer.concat([varint(field * 8 + 2), varint(bytes.length), bytes]) }

export function decodeFields(bytes) {
  const fields = new Map(); let offset = 0
  const read = () => {
    let result = 0n
    for (let shift = 0n; shift < 70n; shift += 7n) {
      if (offset >= bytes.length) throw Error('Truncated protobuf')
      const byte = bytes[offset++]; result |= BigInt(byte & 127) << shift
      if (!(byte & 128)) return result
    }
    throw Error('Invalid protobuf varint')
  }
  while (offset < bytes.length) {
    const tag = Number(read()), field = Math.floor(tag / 8), wire = tag & 7
    if (field < 1) throw Error('Invalid protobuf field')
    let value
    if (wire === 0) value = read()
    else {
      const size = wire === 2 ? Number(read()) : wire === 1 ? 8 : wire === 5 ? 4 : -1
      if (size < 0 || size > bytes.length - offset) throw Error('Invalid protobuf length')
      value = bytes.subarray(offset, offset + size); offset += size
    }
    if (!fields.has(field)) fields.set(field, [])
    fields.get(field).push(value)
  }
  return fields
}
const first = (fields, n) => fields.get(n)?.[0]
const message = (fields, n) => decodeFields(first(fields, n) || Buffer.alloc(0))
const text = (fields, n) => first(fields, n)?.toString('utf8') || ''

export function aidToBvid(value) {
  // BAC docs/misc/bvid_desc.md: current 51-bit public AV/BV encoding.
  const aid = BigInt(value), limit = 1n << 51n
  if (aid <= 0n || aid >= limit) throw Error('Invalid aid')
  const alphabet = 'FcwAPNKTMug3GV5Lj7EJnHpWsx4tb8haYeviqBz6rkCy12mUSDQX9RdoZf'
  let encoded = (aid | limit) ^ 23442827791579n
  const chars = Array.from('BV1000000000')
  for (let index = 11; index >= 3; index--) { chars[index] = alphabet[Number(encoded % 58n)]; encoded /= 58n }
  ;[chars[3], chars[9]] = [chars[9], chars[3]]
  ;[chars[4], chars[7]] = [chars[7], chars[4]]
  return chars.join('')
}

export function parseDynamics(bytes, uid) {
  const items = [], seen = new Set(), response = decodeFields(bytes)
  for (const raw of response.get(1) || []) {
    const card = decodeFields(raw)
    if (first(card, 1) !== 2n) continue
    const modules = (card.get(3) || []).map(decodeFields)
    const authorModule = modules.find(item => item.has(2))
    const dynamicModule = modules.find(item => item.has(5))
    if (!authorModule || !dynamicModule) continue
    const author = message(authorModule, 2)
    if (String(first(author, 1)) !== uid) continue
    const dynamic = message(dynamicModule, 5), exclusive = dynamic.has(20)
    const wrapper = exclusive ? message(dynamic, 20) : null
    const archive = exclusive ? message(wrapper, 1) : message(dynamic, 2)
    const aid = first(archive, 7), title = text(archive, 1) || (wrapper && text(wrapper, 10)) || (exclusive ? '充电专属视频' : '')
    const id = text(archive, 26) || (aid ? aidToBvid(aid) : '')
    if (!/^BV[0-9A-Za-z]{10}$/.test(id) || !title || seen.has(id)) continue
    seen.add(id)
    items.push({ id, name: title, ownerUid: uid, timeLabel: text(author, 2), aid: String(aid || ''), pinned: first(author, 13) === 1n, exclusive })
  }
  return items.slice(0, 12)
}

export function summarizeDynamics(bytes, uid) {
  const response = decodeFields(bytes), cards = (response.get(1) || []).filter(Buffer.isBuffer).map(decodeFields)
  const types = {}, owners = new Set(), videoCards = []
  for (const card of cards) {
    const type = String(first(card, 1) ?? 'missing'); types[type] = (types[type] || 0) + 1
    for (const raw of card.get(3) || []) {
      const module = decodeFields(raw)
      if (module.has(2)) owners.add(String(first(message(module, 2), 1) ?? 'missing'))
    }
    if (first(card, 1) === 2n) {
      const modules = (card.get(3) || []).map(decodeFields)
      const authorModule = modules.find(item => item.has(2)), dynamicModule = modules.find(item => item.has(5))
      const author = authorModule ? message(authorModule, 2) : new Map()
      const archive = dynamicModule ? message(message(dynamicModule, 5), 2) : new Map()
      videoCards.push({ ownerUid: String(first(author, 1) ?? ''), pinned: String(first(author, 13) ?? ''), moduleFields: modules.map(item => [...item.keys()]), archiveFields: [...archive.keys()], title: text(archive, 1), bvid: text(archive, 26), aid: String(first(archive, 7) ?? '') })
    }
  }
  return { bytes: bytes.length, fields: [...response.keys()], cards: cards.length, types, authorUids: [...owners], requestedOwnerPresent: owners.has(uid), hasMore: first(response, 3) === 1n, videoCards }
}

function anonymousHeaders() {
  const buvid = 'XX' + randomBytes(18).toString('hex').toUpperCase().slice(0, 35)
  const metadata = Buffer.concat([bytesField(2, 'android'), bytesField(3, 'phone'), numberField(4, 8030200), bytesField(5, 'bili'), bytesField(6, buvid), bytesField(7, 'android')])
  const device = Buffer.concat([numberField(2, 8030200), bytesField(3, buvid), bytesField(4, 'android'), bytesField(5, 'android'), bytesField(6, 'phone'), bytesField(7, 'bili')])
  return {
    'content-type': 'application/grpc', te: 'trailers', 'grpc-accept-encoding': 'gzip',
    'x-bili-metadata-bin': metadata.toString('base64'), 'x-bili-device-bin': device.toString('base64'),
    'x-bili-locale-bin': bytesField(4, 'Asia/Shanghai').toString('base64'),
    'x-bili-network-bin': numberField(1, 1).toString('base64'), buvid,
    'user-agent': 'Dalvik/2.1.0 (Linux; U; Android 12; M2007J3SC Build/SKQ1.211006.001) 8.3.0 os/android model/M2007J3SC mobi_app/android build/8030200 channel/master innerVer/8030210 osVer/12 network/2 grpc-java-cronet/1.36.1'
  }
}

async function requestGrpcOnce(path, request, step, requestHeaders) {
  const envelope = Buffer.alloc(5)
  envelope.writeUInt32BE(request.length, 1)
  const payload = await new Promise((resolve, reject) => {
    const session = connect('https://grpc.biliapi.net', { rejectUnauthorized: true })
    let stream, settled = false, headers = {}, trailers = {}, size = 0; const chunks = []
    const finish = (error, value) => {
      if (settled) return
      settled = true; clearTimeout(timer); stream?.destroy(); session.destroy()
      error ? reject(error) : resolve(value)
    }
    const timer = setTimeout(() => finish(Error('gRPC timeout')), 12000)
    session.on('error', error => finish(error))
    session.once('connect', () => {
      stream = session.request({ ...requestHeaders, ':method': 'POST', ':path': path })
      stream.on('response', value => { headers = value; step.http = Number(value[':status']) })
      stream.on('trailers', value => { trailers = value })
      stream.on('error', error => finish(error))
      stream.on('data', data => { size += data.length; if (size > 512000) finish(Error('gRPC response too large')); else chunks.push(data) })
      stream.on('end', () => {
        try {
          step.grpcStatus = String(trailers['grpc-status'] ?? headers['grpc-status'] ?? 'missing')
          if (step.http !== 200 || step.grpcStatus !== '0') throw Error(`gRPC HTTP ${step.http}, status ${step.grpcStatus}`)
          const body = Buffer.concat(chunks)
          if (body.length < 5 || body.length !== body.readUInt32BE(1) + 5) throw Error('Invalid gRPC envelope')
          let bytes = body.subarray(5)
          if (body[0] === 1 && headers['grpc-encoding'] === 'gzip') bytes = gunzipSync(bytes, { maxOutputLength: 512000 })
          else if (body[0] !== 0) throw Error('Unsupported gRPC compression')
          finish(null, bytes)
        } catch (error) { finish(error) }
      })
      stream.end(Buffer.concat([envelope, request]))
    })
  })
  return payload
}

export async function requestGrpc(path,request,step,requestHeaders=anonymousHeaders(),{transport=requestGrpcOnce,sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms))}={}){
  // A zero-byte protobuf with status 0 is not an authoritative empty catalog.
  // Recover this one case with the same anonymous metadata, never on 412,
  // authentication failures, malformed envelopes or other protocol errors.
  const attempts=[];step.attempts=attempts
  for(let attempt=0;attempt<3;attempt++){
    if(attempt)await sleep([2000,6000][attempt-1])
    const record={};attempts.push(record)
    let payload
    try{payload=await transport(path,request,record,requestHeaders)}finally{Object.assign(step,record)}
    record.bytes=payload.length
    if(payload.length)return payload
    record.emptyResponse=true;step.emptyResponse=true
  }
  throw Error('Empty anonymous gRPC response after bounded recovery')
}

export async function fetchDynamics(uid, diagnostics, { onPayload, maxPages = 8, target = 30,requester=requestGrpc,personal=false } = {}) {
  if(!/^[1-9]\d{0,19}$/.test(uid))throw Error('Invalid owner UID')
  let cursor = ''
  let hasMore = false, pages = 0, partial=false
  const headers = anonymousHeaders(), collected = new Map()
  for (let page = 1; page <= Math.min(8, maxPages); page++) {
    const step = { stage: personal?'grpc-personal-videos':'grpc-dynamics', page, cookieUsed: false, accessKeyUsed: false, certificateValidation: true }
    diagnostics.push(step)
    const request = Buffer.concat([numberField(1, uid),...(personal?[numberField(3,page),numberField(4,1),numberField(6,8),bytesField(8,'space')]:[numberField(4,8),numberField(5,page),bytesField(6,'space')]), ...(cursor ? [bytesField(2, cursor)] : [])])
    let payload
    try{payload=await requester('/bilibili.app.dynamic.v2.Dynamic/'+(personal?'DynVideoPersonal':'DynSpace'), request, step, headers)}catch(error){
      if(collected.size&&/Empty anonymous gRPC response/.test(error.message)){partial=true;hasMore=true;step.error='Later page empty; verified candidates retained';break}
      throw error
    }
    pages = page
    step.responseShape = summarizeDynamics(payload, uid)
    onPayload?.(payload)
    const items = parseDynamics(payload, uid)
    for (const item of items) collected.set(item.id, item)
    const response = decodeFields(payload), next = text(response, 2)
    hasMore = first(response, 3) === 1n
    if (collected.size >= target) break
    if (first(response, 3) !== 1n || !next || next === cursor || next.length > 128) break
    cursor = next
  }
  if (!collected.size) throw Error('No target-owned video metadata returned')
  const items = [...collected.values()].slice(0, 30)
  items.coverage = { pages, hasMore,...(partial?{partial:true}:{}) }
  return items
}

// Keep only public, unsigned image paths. Never put binary data or signed links in a snapshot.
export function publicImage(value) {
  if (typeof value !== 'string' || value.length > 240 ||
      !/^https?:\/\/i\d{1,2}\.hdslb\.com\/bfs\/(?:[\w-]+\/)+[\w-]+\.(?:jpe?g|png|webp)$/i.test(value)) return ''
  return value.replace(/^http:/i, 'https:')
}

export function parseVideoDetails(payload) {
  const response = decodeFields(payload), arc = message(response, 1), author = message(arc, 22)
  const aid = first(arc, 1)
  const owner = { mid: String(first(author, 1) || ''), name: text(author, 2), face: publicImage(text(author, 3)) }, collection=[]
  for(const rawSection of message(response,24).get(5)||[]){
    for(const rawEpisode of decodeFields(rawSection).get(4)||[]){
      const episode=decodeFields(rawEpisode),episodeOwner=message(episode,10),episodeAid=first(episode,2)
      if(String(first(episodeOwner,1)||'')!==owner.mid)continue
      const id=text(episode,9)||(episodeAid?aidToBvid(episodeAid):'')
      if(/^BV[0-9A-Za-z]{10}$/.test(id))collection.push({id,name:text(episode,4),ownerUid:owner.mid,exclusive:first(episode,13)===1n||first(episode,14)===1n})
    }
  }
  return { code: 0, data: { bvid: text(response, 14) || (aid ? aidToBvid(aid) : ''), aid: String(aid || ''), pic: publicImage(text(arc, 6)), title: text(arc, 7), pubdate: Number(first(arc, 8) || 0n), owner, collection } }
}

export async function fetchVideoDetails(id, diagnostics) {
  if (!/^BV[0-9A-Za-z]{10}$/.test(id)) throw Error('Invalid video ID')
  const step = { stage: 'grpc-video-details', cookieUsed: false, accessKeyUsed: false, certificateValidation: true }
  diagnostics.push(step)
  const payload = await requestGrpc('/bilibili.app.view.v1.View/View', bytesField(2, id), step)
  return parseVideoDetails(payload)
}
