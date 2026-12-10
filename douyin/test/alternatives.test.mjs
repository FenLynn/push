import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {DEFAULT_UID,runProbe} from '../scripts/probe.mjs'
import {publicRoutes,embeddedJson,verifiedPosts,checkRoute} from '../scripts/probe-alternatives.mjs'
const now=Date.now(),post={aweme_id:'7715103110565334313',desc:'公开作品',create_time:Math.floor(now/1000)-60,author:{sec_uid:DEFAULT_UID,nickname:'人民日报'},video:{width:1920,height:1080}}
test('only fixed public destinations and valid author IDs enter the alternatives probe',()=>{
 const routes=publicRoutes();assert.equal(routes.length,6);assert.ok(routes.every(v=>new URL(v.url).protocol==='https:'));assert.throws(()=>publicRoutes('../x'))
 const workflow=readFileSync(new URL('../../.github/workflows/douyin-probe.yml',import.meta.url),'utf8');assert.match(workflow,/alternatives_only/);assert.match(workflow,/xvfb-run/);assert.doesNotMatch(workflow,/schedule:|secrets\.|contents: write|upload-artifact/)
 const headed=readFileSync(new URL('../scripts/probe-headed.mjs',import.meta.url),'utf8');assert.doesNotMatch(headed,/screenshot|recordVideo|addCookies|storageState|proxy:|stealth\(|disable-blink/)
})
test('HTML data is parsed as inert JSON, never as code, and only exact-owner videos qualify',()=>{
 const data={loaderData:{posts:[post,{...post,author:{sec_uid:'other',nickname:'Other'}},{...post,aweme_id:'7715098641689578761',create_time:Math.floor(now/1000)+3600}]}}
 const parsed=embeddedJson('<script>window._ROUTER_DATA = '+JSON.stringify(data)+';</script>');assert.equal(verifiedPosts(parsed,DEFAULT_UID,now).length,1)
 assert.equal(embeddedJson('<script>window._ROUTER_DATA = fetch("https://evil.example");</script>').length,0)
 assert.equal(verifiedPosts(embeddedJson('<script id="RENDER_DATA">'+encodeURIComponent(JSON.stringify(data))+'</script>'),DEFAULT_UID,now).length,1)
 assert.throws(()=>embeddedJson('x'.repeat(2000001)));assert.throws(()=>verifiedPosts([Array(30001).fill(null)]))
})
test('HTML 200, empty JSON, redirects and public feeds never become a false verified subscription',async()=>{
 const route=publicRoutes()[0]
 const fetcher=async(url,options)=>{assert.equal(options.headers.Cookie,undefined);assert.equal(options.headers.Authorization,undefined);assert.equal(options.redirect,'manual');return new Response('<html>Loading</html>')}
 const empty=await checkRoute(route,{fetcher});assert.equal(empty.http,200);assert.equal(empty.count,0);assert.equal(empty.passed,false)
 const payload='<script>window._ROUTER_DATA='+JSON.stringify({aweme_list:[post]})+';</script>'
 const found=await checkRoute(route,{fetcher:async()=>new Response(payload)});assert.equal(found.count,1);assert.equal(found.recentFound,true);assert.equal(found.passed,false,'independent recent-video check still required')
 const redirect=await checkRoute(route,{fetcher:async()=>new Response('',{status:302,headers:{Location:'https://example.com/login'}})});assert.equal(redirect.passed,false);assert.equal(redirect.redirectHost,'example.com')
 const blank=await checkRoute(publicRoutes()[2],{fetcher:async()=>new Response('')});assert.equal(blank.passed,false);assert.match(blank.error,/JSON/)
})
test('unknown browser entry is rejected before any browser launch or network access',async()=>{let launched=false;await assert.rejects(()=>runProbe({entry:'external',launch:()=>{launched=true}}));assert.equal(launched,false)})
