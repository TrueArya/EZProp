import w from './worker.mjs';
import assert from 'node:assert/strict';
const reader='a'.repeat(64),writer='b'.repeat(64),owner='c'.repeat(64);
const memory=()=>new Map();
function bucket(){
 const m=memory();
 return {get:async k=>m.get(k)??null,head:async k=>m.get(k)??null,
         put:async(k,v,opt)=>opt?.onlyIf&&m.has(k)?null:(m.set(k,{body:v,size:typeof v==='string'?v.length:v.byteLength,customMetadata:opt?.customMetadata}),{}),
         list:async({prefix=''}={})=>({objects:[...m.keys()].filter(k=>k.startsWith(prefix)).map(key=>({key}))})};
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

const day=Math.floor(Date.now()/86400000);
const learner=JSON.stringify({version:2,rows:[['YouTube Shorts','b'.repeat(32),day-3,day,25,3]],signals:[['YouTube Shorts','b'.repeat(32),'c'.repeat(32),7,3]]});
const malformed=learner.replace('"'+'c'.repeat(32)+'"','"named creator"');
const combined=JSON.stringify({v:3,n:120,rows:[['early_speech',42,60,19,60,5]]});
assert.equal((await run(reader,'GET','/v1/approved/learning')).status,200);
assert.equal((await run(writer,'GET','/v1/approved/learning')).status,403);
assert.equal((await run(reader,'POST','/v1/learning/contributions',learner)).status,403);
assert.equal((await run(writer,'POST','/v1/learning/contributions',malformed)).status,400);
const ownName='ezprop-contribution-'+'b'.repeat(32)+'.json';
const sent=await w.fetch(new Request('https://test.invalid/v1/learning/contributions',{method:'POST',headers:{Authorization:'Bearer '+writer,'Content-Type':'application/json','X-EZProp-Bundle':ownName},body:learner}),env);
assert.equal(sent.status,204);
assert.equal((await run(writer,'GET','/v1/curator/inbox/'+ownName)).status,403);
assert.equal(await (await run(owner,'GET','/v1/curator/inbox/'+ownName)).text(),learner);
assert.equal((await run(writer,'PUT','/v1/curator/learning',combined)).status,403);
assert.equal((await run(owner,'PUT','/v1/curator/learning',combined)).status,204);
assert.equal(await (await run(reader,'GET','/v1/approved/learning')).text(),combined);
assert.equal(await (await run(reader,'GET','/v1/approved')).text(),'{"v":2,"n":120}');
assert.equal((await run(owner,'PUT','/v1/curator/approved',approved)).status,409);
assert.equal((await run(owner,'PUT','/v1/curator/learning','{"v":3,"n":10,"rows":[]}')).status,409);
for(const obj of [
  {v:3,n:120,rows:[['early_speech',42,60,19,60,2]]},
  {v:3,n:100,rows:[['early_speech',42,60,19,60,5]]},
  {v:3,n:120,rows:[['early_speech',42,60,19,60,5]],creator:'not allowed'},
  {v:3,n:120,rows:[['early_speech',42,60,19,60,5],['early_speech',42,60,19,60,5]]},
]) assert.equal((await run(owner,'PUT','/v1/curator/learning',JSON.stringify(obj))).status,400);
assert.equal((await run(owner,'PUT','/v1/curator/learning',' '.repeat(2305))).status,400);
console.log('18 combined-metadata checks passed');

const rKey='7'.repeat(64), rOther='8'.repeat(64);
const rName='ezprop-contribution-'+'9'.repeat(32)+'.json';
const r=(method,path,token=null,data=undefined,role=null,name=rName)=>w.fetch(new Request('https://test.invalid'+path,{method,headers:{
  'X-EZProp-Bundle':name,...(token?{'X-EZProp-Receipt':token}:{}),...(role?{Authorization:'Bearer '+role}:{}),
  'Content-Type':'application/json'},body:data}),env);
const upload='/v1/learning/contributions',result='/v1/contribution-results',decision='/v1/curator/contribution-result';
assert.equal((await r('POST',upload,rKey,learner,writer)).status,204);
assert.equal((await r('GET',result,rOther)).status,404);
assert.equal((await r('GET',result,null,undefined,writer)).status,404);
assert.equal((await r('GET',result,rKey,undefined,null,'ezprop-contribution-'+'6'.repeat(32)+'.json')).status,404);
const pending=await (await r('GET',result,rKey)).json();
assert.equal(pending.status,'pending');
assert.deepEqual(pending.platforms,[['YouTube Shorts',1]]);
assert.deepEqual(pending.traits[0],[1,1]);
assert.ok(!JSON.stringify(pending).includes(rKey));
const verdict=JSON.stringify({status:'approved',accepted:1,added:1});
assert.equal((await r('PUT',decision,rKey,verdict,writer)).status,403);
assert.equal((await r('PUT',decision,null,verdict,owner)).status,204);
assert.equal((await r('PUT',decision,null,verdict,owner)).status,204);
assert.equal((await r('PUT',decision,null,JSON.stringify({status:'approved',accepted:9,added:1}),owner)).status,400);
const returned=await (await r('GET',result,rKey)).json();
assert.deepEqual([returned.status,returned.accepted,returned.added],['approved',1,1]);
const names=await (await run(owner,'GET','/v1/curator/inbox')).json();
assert.ok(names.includes(rName) && names.every(n=>!n.startsWith('receipts/')));
assert.equal(await (await run(reader,'GET','/v1/approved/learning')).text(),combined);
console.log('15 private-receipt checks passed');
