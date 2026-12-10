import test from 'node:test'
import assert from 'node:assert/strict'
import {selectJson,selectProfile,selectVideo,readSelect,collectSelect} from '../scripts/select-public.mjs'
const ownerId='104255897823',other='3134082496601463',id='7717572349830204713',time=Math.floor(Date.now()/1000)-120
const page=values=>'<script>window._SSR_DATA='+JSON.stringify({data:{loadersData:{x:{data:values.map(value=>({value}))}}}})+';</script>'
const row={gid:id,title:'公开近期作品',publishTime:time},profile=page([{id:ownerId,name:'人民日报'},[row,row]])
const video=(owner=ownerId,published=time)=>page([{gid:id,title:row.title,publish_time:published,media_user:{id:owner,screen_name:'人民日报'}}])
test('SSR accepts only inert bounded JSON and exact author/video identities',()=>{
 assert.equal(selectProfile(profile,ownerId).author,'人民日报');assert.equal(selectVideo(video(),id).ownerId,ownerId)
 const stored={data:{loadersData:{x:{loading:false}},storeState:{detail:{video:{gid:id,title:row.title,publish_time:time,media_user:{id:ownerId,screen_name:'人民日报'}}}}}}
 assert.equal(selectVideo('<script>window._SSR_DATA='+JSON.stringify(stored)+';</script>',id).id,id,'real detail data can live in storeState while loaders are empty')
 for(const raw of ['<html>Loading</html>','<script>window._SSR_DATA=fetch("https://evil.example");</script>',profile+profile])assert.throws(()=>selectJson(raw))
 assert.throws(()=>selectProfile(profile,other));assert.throws(()=>selectVideo(video(),'7717568226816757055'));assert.throws(()=>selectJson('x'.repeat(2000001)))
 const data={data:{loadersData:{x:{data:[{value:{id:ownerId,name:'人民日报'}},{value:[row]}]}}}}
 assert.equal(selectProfile('<script>window._SSR_DATA=JSON.parse('+JSON.stringify(JSON.stringify(data))+');</script>',ownerId).ownerId,ownerId)
})
test('fresh public requests use fixed HTTPS host, no Cookie or authorization, no redirects, and bounded bodies',async()=>{
 let calls=0;const fetcher=async(url,options)=>{calls++;assert.equal(new URL(url).origin,'https://jingxuan.douyin.com');assert.equal(options.headers.Cookie,undefined);assert.equal(options.headers.Authorization,undefined);assert.equal(options.redirect,'manual');return new Response(profile)}
 assert.equal(await readSelect('user',ownerId,{fetcher}),profile)
 await assert.rejects(()=>readSelect('user','../../x',{fetcher}));await assert.rejects(()=>readSelect('external',ownerId,{fetcher}));assert.equal(calls,1)
 await assert.rejects(()=>readSelect('user',ownerId,{fetcher:async()=>new Response('',{status:302,headers:{Location:'https://evil.example'}})}))
 await assert.rejects(()=>readSelect('user',ownerId,{fetcher:async()=>new Response('x'.repeat(2000001))}))
})
test('collection deduplicates video IDs, verifies independent detail author and date, and refuses partial corrupt results',async()=>{
 let calls=0;const fetcher=async url=>{calls++;return new Response(url.includes('/user/')?profile:video())}
 const data=await collectSelect(ownerId,{fetcher});assert.equal(calls,2);assert.equal(data.items.length,1);assert.equal(data.items[0].published,time);assert.equal(data.accountCookieUsed,false);assert.equal(data.latestCompletenessVerified,false)
 for(const detail of [video(other),video(ownerId,time-10),'<html>403</html>'])await assert.rejects(()=>collectSelect(ownerId,{fetcher:async url=>new Response(url.includes('/user/')?profile:detail)}))
 await assert.rejects(()=>collectSelect(ownerId,{fetcher:async()=>new Response(page([{id:ownerId,name:'人民日报'},[{...row,publishTime:time+86400}]]))}))
})
