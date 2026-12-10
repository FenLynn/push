import {appendFileSync} from 'node:fs'
import {pathToFileURL} from 'node:url'
export const DEFAULT_UID='MS4wLjABAAAA8U_l6rBzmy7bcy6xOJel4v0RzoR_wfAubGPeJimN__4'
export function profileUrl(uid){if(!/^MS4w[A-Za-z0-9_-]{20,120}$/.test(uid||''))throw Error('Invalid public author ID');return 'https://www.douyin.com/user/'+uid}
const clean=value=>String(value||'').replace(/[\u0000-\u001f\u007f]/g,' ').trim().slice(0,300)
export function normalizePosts(data,uid,now=Date.now()){
 profileUrl(uid)
 if(data?.status_code!==0||!Array.isArray(data.aweme_list)||!data.aweme_list.length)throw Error('No successful nonempty author list')
 const items=new Map();let authorName=''
 for(const post of data.aweme_list){
  if(post?.author?.sec_uid!==uid)throw Error('Author ID mismatch')
  if(!/^\d{10,25}$/.test(post.aweme_id||'')||!Number.isSafeInteger(post.create_time)||post.create_time<=0||post.create_time*1000>now+300000)throw Error('Invalid video identity or publication time')
  const name=clean(post.desc),owner=clean(post.author.nickname)
  if(!owner||!name)continue
  if(authorName&&owner!==authorName)throw Error('Mixed author identity');authorName=owner
  // Photo posts are not supported by the existing official video player.
  if(!post.video||[2,68,150].includes(post.aweme_type))continue
  items.set(post.aweme_id,{kind:'video',id:post.aweme_id,name,published:post.create_time,ownerUid:uid,author:owner})
 }
 if(!items.size)throw Error('No verified public videos')
 return{authorName,items:[...items.values()].sort((a,b)=>b.published-a.published||a.id.localeCompare(b.id)).slice(0,30)}
}
export function qualifyProbe(result){
 return result?.runtime==='github-actions'&&result.accountCookieImported===false&&result.passed===true&&result.ownerVerification?.uid===result.uid&&Array.isArray(result.items)&&result.items.length>0&&result.items.every(v=>v.ownerUid===result.uid)
}
export async function runProbe({uid=DEFAULT_UID,launch,now=Date.now(),entry='desktop',lightResources=true}={}){
 profileUrl(uid);if(!['desktop','share'].includes(entry))throw Error('Unknown public page')
 const url=entry==='share'?'https://www.iesdouyin.com/share/user/'+uid:profileUrl(uid),result={checkedAt:new Date(now).toISOString(),runtime:process.env.GITHUB_ACTIONS==='true'?'github-actions':'local',uid,entry,accountCookieImported:false,passed:false,latestCompletenessVerified:false,notifications:false,diagnostics:[],items:[]}
 const chromium=launch?null:(await import('playwright')).chromium
 let browser,context
 try{
  browser=await (launch?launch():chromium.launch({headless:true}))
  // New disposable context: no user profile, account Cookie, saved storage or stealth code.
  context=await browser.newContext({viewport:{width:1280,height:900},locale:'zh-CN',timezoneId:'Asia/Shanghai'})
  const page=await context.newPage(),pending=new Set();let source
  await page.route('**/*',route=>(lightResources?['media','image','font']:['media']).includes(route.request().resourceType())?route.abort():route.continue())
  page.on('response',response=>{
   let target;try{target=new URL(response.url())}catch{return}
   if(target.origin!=='https://www.douyin.com'||!target.pathname.includes('/aweme/v1/web/aweme/post/'))return
   const task=(async()=>{
    const diagnostic={stage:'author-posts',http:response.status()};result.diagnostics.push(diagnostic)
    if(!response.ok())return
    const raw=await response.text();if(raw.length>2000000){diagnostic.error='oversized-response';return}
    try{const data=JSON.parse(raw);diagnostic.statusCode=data.status_code;const normalized=normalizePosts(data,uid,now);diagnostic.count=normalized.items.length;source=normalized}catch(error){diagnostic.error=error.message}
   })().catch(()=>{}).finally(()=>pending.delete(task));pending.add(task)
  })
  const document=await page.goto(url,{waitUntil:'domcontentloaded',timeout:30000})
  result.diagnostics.push({stage:'profile',http:document?.status()||0})
  const deadline=Date.now()+35000
  while(Date.now()<deadline&&!source){
   if(await page.getByText(/请完成.*验证|拖动.*滑块|访问过于频繁/).filter({visible:true}).count()){result.diagnostics.push({stage:'page',error:'verification-required'});break}
   await page.waitForTimeout(1000)
  }
  await Promise.allSettled([...pending])
  result.pageTitle=clean(await page.title())
  result.visibleHeading=clean(await page.locator('h1').first().textContent({timeout:2000}).catch(()=>''))
  result.guestLatestLoginGate=await page.getByText(/最新作品|登录后查看更多作品/).count()>0
  result.visibleVideoCount=await page.locator('a[href^="/video/"]').evaluateAll(nodes=>nodes.filter(n=>n.closest('ul')&&!n.closest('footer')).length).catch(()=>0)
  if(source){result.items=source.items;result.ownerVerification={uid,name:source.authorName};result.passed=true;result.guestLimited=true}
  else result.error='Cloud anonymous author collection did not produce a verified list; old data must remain unchanged'
 }catch(error){result.error=String(error.message).replace(/https?:\/\/[^\s"'<>]+/g,'[platform URL]').slice(0,240)}
 finally{await context?.close().catch(()=>{});await browser?.close().catch(()=>{})}
 return result
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
 const result=await runProbe({uid:process.env.PROBE_UID||DEFAULT_UID})
 console.log('DOUYIN_PROBE_RESULT='+JSON.stringify(result))
 if(process.env.GITHUB_STEP_SUMMARY)appendFileSync(process.env.GITHUB_STEP_SUMMARY,`## Douyin anonymous collection\n\n${qualifyProbe(result)?'Verified public guest list. Latest completeness remains unverified.':'NOT VERIFIED. Existing snapshots and collections remain untouched.'}\n\nOne execution; no imported account Cookie, screenshots, media downloads, KV writes or notifications.\n`)
}
