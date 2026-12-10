import {collectSelect} from './select-public.mjs'
const ownerId='104255897823',result={runtime:process.env.GITHUB_ACTIONS==='true'?'github-actions':'local',route:'official-select-SSR',ownerId,passed:false,accountCookieUsed:false,kvWritten:false,notifications:false}
try{
 const data=await collectSelect(ownerId),recent=data.items.filter(v=>v.published*1000>=Date.now()-7*86400000)
 result.passed=result.runtime==='github-actions'&&recent.length>0
 Object.assign(result,{author:data.author,count:data.items.length,recentCount:recent.length,newestPublished:data.items[0]?.published,independentVideoOwnershipVerified:true,latestCompletenessVerified:false,items:data.items.slice(0,3)})
}catch(error){result.error=String(error.message).replace(/https?:\/\/\S+/g,'[URL]').slice(0,180)}
console.log('DOUYIN_SELECT_RESULT='+JSON.stringify(result))
