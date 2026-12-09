import {readFileSync,appendFileSync} from 'node:fs'
import {pathToFileURL} from 'node:url'
import {execFileSync} from 'node:child_process'
export function collectionUids(registry,requested=''){
  if(registry?.schemaVersion!==1||!Array.isArray(registry.uids)||registry.uids.length>50||registry.uids.some(uid=>typeof uid!=='string'||!/^[1-9]\d{0,19}$/.test(uid)))throw Error('Invalid subscription registry')
  const uids=requested?requested.split(',').map(uid=>uid.trim()):registry.uids
  if(uids.length>50||uids.some(uid=>!/^[1-9]\d{0,19}$/.test(uid)))throw Error('Invalid requested owners')
  return [...new Set(uids)]
}
export function addedUids(current,previous){
  const old=new Set(collectionUids(previous));return collectionUids(current).filter(uid=>!old.has(uid))
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
  const registry=JSON.parse(readFileSync('subscriptions.json','utf8'))
  let uids=collectionUids(registry,process.env.REQUESTED_UIDS||'')
  if(process.env.GITHUB_EVENT_NAME==='push'){
    const before=JSON.parse(readFileSync(process.env.GITHUB_EVENT_PATH,'utf8')).before
    if(!/^[a-f0-9]{40}$/.test(before))throw Error('Invalid previous revision')
    let previous={schemaVersion:1,uids:[]}
    try{previous=JSON.parse(execFileSync('git',['show',before+':bilibili/subscriptions.json'],{encoding:'utf8',stdio:['ignore','pipe','ignore']}))}catch{}
    uids=addedUids(registry,previous)
  }
  if(process.env.GITHUB_OUTPUT)appendFileSync(process.env.GITHUB_OUTPUT,'uids='+JSON.stringify(uids)+'\n')
  console.log(JSON.stringify({owners:uids.length,cookieUsed:false}))
}
