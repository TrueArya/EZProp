import w from './worker.mjs';
import assert from 'node:assert/strict';
const reader='a'.repeat(64),writer='b'.repeat(64),owner='c'.repeat(64);
const memory=()=>new Map();
function bucket(){
 const m=memory(); return {get:async k=>m.has(k)?{body:m.get(k),size:typeof m.get(k)==='string'?m.get(k).length:m.get(k).byteLength}:null,put:async(k,v,opt)=>opt&&m.has(k)?null:(m.set(k,v),{}),list:async()=>({objects:[...m.keys()].map(key=>({key}))})};
}
const env={READER_KEY:reader,CONTRIBUTOR_KEY:writer,CURATOR_KEY:owner,APPROVED:bucket(),INBOX:bucket()};
const name='ezprop-contribution-'+'a'.repeat(32)+'.json';
const body=JSON.stringify({version:1,rows:[['YouTube Shorts','a'.repeat(32),1,1,15,null]]});
const approved='{"v":2,"n":1}';
const run=(key,method,path,b)=>w.fetch(new Request('https://test.invalid'+path,{method,headers:{Authorization:'Bearer '+key,'Content-Type':'application/json','X-EZProp-Bundle':name,...(b?{'Content-Length':String(b.length)}:{})},body:b}),env);
for(const [k,m,p,b,s] of [
 ['', 'GET', '/v1/approved', undefined,403],
 [reader,'GET','/v1/approved',undefined,404],
 [reader,'POST','/v1/contributions',body,403],
 [writer,'GET','/v1/curator/inbox',undefined,403],
 [writer,'GET','/v1/curator/inbox/'+name,undefined,403],
 [writer,'POST','/v1/contributions',JSON.stringify({version:1,rows:[],personal:'blocked'}),400],
 [writer,'POST','/v1/contributions',body,204],
 [writer,'POST','/v1/contributions',body,409],
 [reader,'GET','/v1/approved',undefined,404],
 [owner,'GET','/v1/curator/inbox',undefined,200],
 [owner,'GET','/v1/curator/inbox/'+name,undefined,200],
 [reader,'PUT','/v1/curator/approved',body,403],
 [owner,'PUT','/v1/curator/approved',body,400],
 [owner,'PUT','/v1/curator/approved','{"v":2,"n":1,"person":1}',400],
 [owner,'PUT','/v1/curator/approved',approved,204],
 [reader,'GET','/v1/approved',undefined,200],
 [writer,'GET','/v1/approved',undefined,403]
]) assert.equal((await run(k,m,p,b)).status,s,[m,p,s]);
assert.equal(await (await run(reader,'GET','/v1/approved')).text(),approved);
console.log('17 route checks and approved payload verification passed');
