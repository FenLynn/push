// Public Douyin Select SSR: fixed HTTPS host, no Cookie, signed API or browser required.
const agent='Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1'
const idOk=value=>typeof value==='string'&&/^\d{8,25}$/.test(value)
const clean=value=>String(value||'').replace(/[\u0000-\u001f\u007f]/g,' ').trim().slice(0,500)
export function selectJson(raw){
 if(typeof raw!=='string'||raw.length>2000000)throw Error('Invalid public page size')
 const matches=[...raw.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)].map(m=>m[1]).filter(v=>/^\s*window\._SSR_DATA\s*=/.test(v))
 if(matches.length!==1)throw Error('Missing public page data')
 const value=matches[0].replace(/^\s*window\._SSR_DATA\s*=\s*/,'').replace(/;\s*$/,'')
 let data;try{data=JSON.parse(value)}catch{const m=value.match(/^JSON\.parse\(\s*("(?:[^"\\]|\\.)*")\s*\)$/s);if(!m)throw Error('Unsupported inert page JSON');data=JSON.parse(JSON.parse(m[1]))}
 const loaders=data?.data?.loadersData;if(!loaders||typeof loaders!=='object')throw Error('Invalid public loaders')
 return [...Object.values(loaders).flatMap(v=>Array.isArray(v?.data)?v.data.map(part=>part?.value):[]),data.data.storeState?.detail].filter(v=>v!==undefined)
}
export function selectProfile(raw,id){
 if(!idOk(id))throw Error('Invalid author ID')
 const values=selectJson(raw),profile=values.find(v=>v&&!Array.isArray(v)&&String(v.id)===id)
 if(!profile||profile.notFound||!clean(profile.name))throw Error('Author not verified')
 const lists=values.filter(Array.isArray);if(lists.length!==1||!lists[0].length)throw Error('No public author videos')
 return{ownerId:id,author:clean(profile.name),items:lists[0]}
}
export function selectVideo(raw,id){
 if(!idOk(id))throw Error('Invalid video ID')
 const values=selectJson(raw),pending=[...values];let checked=0
 while(pending.length){
  if(++checked>20000)throw Error('Public data traversal limit')
  const v=pending.pop();if(!v||typeof v!=='object')continue
  if(String(v.gid)===id&&v.media_user&&idOk(String(v.media_user.id))){
   const author=clean(v.media_user.screen_name),published=v.publish_time,name=clean(v.title)
   if(!author||!name||!Number.isSafeInteger(published)||published<=0||published*1000>Date.now()+300000)throw Error('Invalid public video fields')
   return{kind:'video',id,name,published,ownerId:String(v.media_user.id),author}
  }
  pending.push(...(Array.isArray(v)?v:Object.values(v)))
 }
 throw Error('Video identity not verified')
}
export async function readSelect(kind,id,{fetcher=fetch,signal}={}){
 if(!['user','video'].includes(kind)||!idOk(id))throw Error('Invalid public target')
 const response=await fetcher('https://jingxuan.douyin.com/m/'+kind+'/'+id,{headers:{Accept:'text/html','User-Agent':agent},redirect:'manual',signal:signal||AbortSignal.timeout(20000)})
 if(!response.ok)throw Error('Public Select page HTTP '+response.status)
 if(Number(response.headers.get('Content-Length')||0)>2000000)throw Error('Public page too large')
 const reader=response.body?.getReader();if(!reader)throw Error('Empty public page')
 const parts=[];let size=0
 try{while(true){const {done,value}=await reader.read();if(done)break;size+=value.byteLength;if(size>2000000)throw Error('Public page too large');parts.push(value)}}finally{await reader.cancel().catch(()=>{})}
 const bytes=new Uint8Array(size);let at=0;for(const p of parts){bytes.set(p,at);at+=p.length}
 return new TextDecoder().decode(bytes)
}
export async function collectSelect(ownerId,{fetcher=fetch,signal,now=Date.now()}={}){
 const options={fetcher,signal},profile=selectProfile(await readSelect('user',ownerId,options),ownerId),seen=new Map()
 for(const value of profile.items){
  const id=String(value?.gid||''),published=value?.publishTime,name=clean(value?.title)
  if(!idOk(id)||!name||!Number.isSafeInteger(published)||published<=0||published*1000>now+300000)throw Error('Invalid author list identity or time')
  if(seen.has(id))continue
  seen.set(id,{kind:'video',id,name,published,ownerId,author:profile.author})
 }
 const items=[...seen.values()].sort((a,b)=>b.published-a.published||a.id.localeCompare(b.id)).slice(0,20)
 if(!items.length)throw Error('Empty public author list')
 // Verify two actual video pages, not merely the label attached to a list.
 for(const item of items.slice(0,2)){
  const video=selectVideo(await readSelect('video',item.id,options),item.id)
  if(video.ownerId!==ownerId||video.author!==profile.author||video.published!==item.published)throw Error('Independent video author/time mismatch')
 }
 return{schemaVersion:1,source:'douyin-select-public',ownerId,author:profile.author,fetchedAt:now,items,latestCompletenessVerified:false,publicWindowOnly:true,accountCookieUsed:false}
}
