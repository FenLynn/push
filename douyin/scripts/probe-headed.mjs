// A normal, headed Chrome on the standard free Linux runner. No stealth, login or capture.
import {chromium} from 'playwright'
import {runProbe} from './probe.mjs'
for(const entry of ['desktop','share']){
 const result=await runProbe({entry,lightResources:false,launch:()=>chromium.launch({channel:'chrome',headless:false})})
 console.log('DOUYIN_HEADED_RESULT='+JSON.stringify({...result,browserMode:'headed-chrome',recentFound:result.items.some(v=>v.published*1000>=Date.now()-7*86400000)}))
}
