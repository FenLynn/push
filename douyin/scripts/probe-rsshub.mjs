// One public read; no account, API key, cookie jar, retries or persistence.
import {DEFAULT_UID,profileUrl} from './probe.mjs'
export function inspectFeed(raw,uid=DEFAULT_UID){
 const owner=profileUrl(uid)
 if(raw.length>1000000||/<!DOCTYPE/i.test(raw)||!/<rss\b/i.test(raw)||!/<channel\b/i.test(raw))throw Error('Not a bounded RSS feed')
 const channel=raw.split(/<item\b/i)[0],links=[...channel.matchAll(/<link>\s*(?:<!\[CDATA\[)?([^<\]]+)/gi)].map(v=>v[1].trim().replace(/\/$/,''))
 if(!links.includes(owner))throw Error('Feed owner not verified')
 const ids=[...new Set([...raw.matchAll(/https:\/\/www\.douyin\.com\/video\/(\d{10,25})/g)].map(v=>v[1]))]
 if(!ids.length)throw Error('No public video IDs')
 return{ownerUid:uid,count:ids.length,ids:ids.slice(0,30),latestCompletenessVerified:false,independentVideoOwnershipVerified:false}
}
if(process.argv[1]?.endsWith('probe-rsshub.mjs')){
 const result={route:'public-rsshub',accountCookieUsed:false,notifications:false,kvWritten:false,passed:false}
 try{
  const response=await fetch('https://rsshub.app/douyin/user/'+DEFAULT_UID,{headers:{Accept:'application/rss+xml,application/xml','User-Agent':'anonymous-douyin-feasibility/1.0'},redirect:'manual',signal:AbortSignal.timeout(25000)})
  result.http=response.status
  if(!response.ok)throw Error('Public feed unavailable')
  const raw=await response.text();Object.assign(result,inspectFeed(raw));result.feedReadable=true
 }catch(error){result.error=String(error.message).replace(/https?:\/\/\S+/g,'[URL]').slice(0,180)}
 console.log('DOUYIN_PUBLIC_FEED_RESULT='+JSON.stringify(result))
}
