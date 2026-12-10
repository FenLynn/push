// Fixed public destinations, one request per route. No account, Cookie, proxy or notification.
import {pathToFileURL} from 'node:url'
import {DEFAULT_UID,profileUrl,normalizePosts} from './probe.mjs'
import {inspectFeed} from './probe-rsshub.mjs'
const phone='Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1'
export function publicRoutes(uid=DEFAULT_UID){
 profileUrl(uid)
 return[
  {name:'mobile-share',url:'https://www.iesdouyin.com/share/user/'+uid,format:'html'},
  {name:'mobile-share-ssr',url:'https://www.iesdouyin.com/share/user/'+uid+'?from_ssr=1',format:'html'},
  {name:'legacy-mobile-posts',url:'https://www.iesdouyin.com/web/api/v2/aweme/post/?'+new URLSearchParams({sec_uid:uid,aid:'1128',count:'12',max_cursor:'0'}),format:'json'},
  ...['rsshub.ktachibana.party','rsshub.moyuin.top','rsshub.screw-hand.com'].map(host=>({name:host,url:'https://'+host+'/douyin/user/'+uid,format:'rss'}))
 ]
}
async function boundedText(response,limit=2000000){
 if(Number(response.headers.get('Content-Length')||0)>limit)throw Error('Response too large')
 if(!response.body)return ''
 const reader=response.body.getReader(),parts=[];let size=0
 try{while(true){const {value,done}=await reader.read();if(done)break;size+=value.byteLength;if(size>limit)throw Error('Response too large');parts.push(value)}}finally{await reader.cancel().catch(()=>{})}
 const bytes=new Uint8Array(size);let at=0;for(const part of parts){bytes.set(part,at);at+=part.length}return new TextDecoder().decode(bytes)
}
export function embeddedJson(raw){
 if(typeof raw!=='string'||raw.length>2000000)throw Error('Invalid page size')
 const result=[]
 for(const m of raw.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)){
  const type=m[1],body=m[2].trim()
  if(/\bid=["'](?:RENDER_DATA|__NEXT_DATA__)["']/i.test(type)){
   try{result.push(JSON.parse(/RENDER_DATA/.test(type)?decodeURIComponent(body):body))}catch{}
  }
  const start=body.match(/^(?:window\.)?_ROUTER_DATA\s*=\s*/)?.[0].length
  if(start){try{result.push(JSON.parse(body.slice(start).replace(/;\s*$/,'')))}catch{}}
 }
 return result
}
export function verifiedPosts(values,uid=DEFAULT_UID,now=Date.now()){
 profileUrl(uid)
 const posts=new Map(),pending=[...values];let nodes=0
 while(pending.length){
  if(++nodes>30000)throw Error('Page data traversal limit')
  const value=pending.pop();if(!value||typeof value!=='object')continue
  if(value.aweme_id&&value.author?.sec_uid===uid){
   try{for(const item of normalizePosts({status_code:0,aweme_list:[value]},uid,now).items)posts.set(item.id,item)}catch{}
  }
  if(Array.isArray(value))pending.push(...value);else pending.push(...Object.values(value))
 }
 return [...posts.values()].sort((a,b)=>b.published-a.published).slice(0,30)
}
export async function checkRoute(route,{uid=DEFAULT_UID,now=Date.now(),fetcher=fetch}={}){
 const result={name:route.name,passed:false,accountCookieUsed:false,kvWritten:false,notifications:false}
 try{
  const response=await fetcher(route.url,{headers:{Accept:route.format==='rss'?'application/rss+xml,application/xml':route.format==='html'?'text/html':'application/json','User-Agent':phone},redirect:'manual',signal:AbortSignal.timeout(20000)})
  result.http=response.status
  if(response.status>=300&&response.status<400){const target=new URL(response.headers.get('Location')||'',route.url);result.redirectHost=target.hostname;result.redirectPath=target.pathname;return result}
  if(!response.ok)throw Error('Public route unavailable')
  const raw=await boundedText(response);result.bytes=new TextEncoder().encode(raw).length
  if(route.format==='rss'){
   const feed=inspectFeed(raw,uid);result.count=feed.count;result.feedOwnerVerified=true;result.independentVideoOwnershipVerified=false
   result.newestPublished=[...raw.matchAll(/<pubDate>([^<]+)<\/pubDate>/gi)].map(m=>Date.parse(m[1])).filter(Number.isFinite).sort((a,b)=>b-a)[0]||null
   result.recentFound=!!result.newestPublished&&result.newestPublished<=now+300000&&result.newestPublished>=now-7*86400000
  }else{
   const values=route.format==='json'?[JSON.parse(raw)]:embeddedJson(raw),items=verifiedPosts(values,uid,now)
   result.embeddedDataCount=values.length;result.count=items.length;result.items=items.slice(0,5);result.newestPublished=items[0]?.published?items[0].published*1000:null
   result.recentFound=!!result.newestPublished&&result.newestPublished>=now-7*86400000
   result.independentVideoOwnershipVerified=false
   result.verificationPage=/<title[^>]*>[^<]*(?:验证|captcha)/i.test(raw)
  }
 }catch(error){result.error=String(error.message).replace(/https?:\/\/\S+/g,'[URL]').slice(0,180)}
 return result
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
 for(const route of publicRoutes())console.log('DOUYIN_ALTERNATIVE_RESULT='+JSON.stringify(await checkRoute(route)))
}
