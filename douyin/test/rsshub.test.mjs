import test from 'node:test'
import assert from 'node:assert/strict'
import {inspectFeed} from '../scripts/probe-rsshub.mjs'
import {DEFAULT_UID,profileUrl} from '../scripts/probe.mjs'
test('anonymous RSS diagnostics reject HTML, foreign owners and empty feeds; deduplicated IDs are not promoted to verified snapshots',()=>{
 for(const raw of ['<html>403</html>','<rss><channel><link>https://evil.example</link></channel></rss>',`<rss><channel><link>${profileUrl(DEFAULT_UID)}</link></channel></rss>`])assert.throws(()=>inspectFeed(raw))
 const raw=`<rss><channel><link>${profileUrl(DEFAULT_UID)}</link><item><link>https://www.douyin.com/video/7715103110565334313</link></item><item><link>https://www.douyin.com/video/7715103110565334313</link></item></channel></rss>`,d=inspectFeed(raw)
 assert.equal(d.count,1);assert.equal(d.independentVideoOwnershipVerified,false);assert.equal(d.latestCompletenessVerified,false)
})
