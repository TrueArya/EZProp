const MAX_IN = 4000000, MAX_OUT = 12000000, SNAPSHOT = 'approved.json';
const POST = /^[0-9a-f]{32}$/;
const RECEIPT = /^[0-9a-f]{64}$/;
const RECEIPT_DAYS = 90, RECEIPT_LIMIT = 1536;
const expired = time => !Number.isSafeInteger(time) || Date.now()-time>RECEIPT_DAYS*86400000;
const receiptPath = name => 'receipts/' + name;
async function receiptHash(secret) {
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(secret))),
                    n=>n.toString(16).padStart(2,'0')).join('');
}
function receiptMatches(a,b) {
  if (!RECEIPT.test(a ?? '') || !RECEIPT.test(b ?? '')) return false;
  let mismatch=0;
  for(let i=0;i<64;i++) mismatch |= a.charCodeAt(i)^b.charCodeAt(i);
  return mismatch === 0;
}
function privateSummary(body) {
  const v=JSON.parse(new TextDecoder().decode(body)), counts={};
  for (const r of v.rows) (counts[r[0]] ??= new Set()).add(r[1]);
  const platforms=Object.entries(counts).map(([p,ids])=>[p,ids.size]);
  const traits=Array.from({length:6},()=>[0,0]);
  for (const signal of v.signals ?? []) {
    for(let i=0;i<6;i++) {
      traits[i][0]+=Number(Boolean(signal[4]&(1<<i)));
      traits[i][1]+=Number(Boolean(signal[3]&(1<<i)));
    }
  }
  return {v:1,received:Date.now(),platforms,traits,status:'pending',accepted:null,added:null};
}
async function receipt(env,name,item) {
  const sealed=await env.INBOX.get(receiptPath(name));
  if (sealed && sealed.size<=RECEIPT_LIMIT) {
    try { return JSON.parse(await new Response(sealed.body).text()); } catch { return null; }
  }
  const head=item ?? await env.INBOX.head(name);
  if (!head || !RECEIPT.test(head.customMetadata?.receiptHash ?? '')) return null;
  try { return {hash:head.customMetadata.receiptHash,report:JSON.parse(head.customMetadata.receiptReport)}; }
  catch { return null; }
}
const FILENAME = /^ezprop-contribution-[0-9a-f]{32}\.json$/;
const PLATFORMS = new Set(['YouTube Shorts','Dailymotion','PeerTube']);
const reply = (status, text = '') => new Response(status === 204 ? null : text, {status,headers:{'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'}});
async function authorized(req, key) {
  if (typeof key !== 'string' || !/^[0-9a-f]{64}$/.test(key)) return false;
  const given = req.headers.get('Authorization') || '';
  if (!/^Bearer [0-9a-f]{64}$/.test(given)) return false;
  const enc = new TextEncoder();
  const a = new Uint8Array(await crypto.subtle.digest('SHA-256',enc.encode(given.slice(7))));
  const b = new Uint8Array(await crypto.subtle.digest('SHA-256',enc.encode(key)));
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i]^b[i];
  return diff === 0;
}
async function bundle(req, limit, rowsLimit, allowEmpty, learning = false) {
  if ((req.headers.get('Content-Type') || '').split(';')[0] !== 'application/json') return null;
  if (!req.body || Number(req.headers.get('Content-Length')) > limit) return null;
  const input = req.body.getReader(), parts = [];
  let size = 0;
  for (;;) {
    const {value,done} = await input.read();
    if (done) break;
    size += value.byteLength;
    if (size > limit) { await input.cancel(); return null; }
    parts.push(value);
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const part of parts) { bytes.set(part,offset); offset += part.length; }
  const day = Math.floor(Date.now()/86400000);
  try {
    const v = JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes));
    if (!v || Object.keys(v).sort().join(',') !== (learning ? 'rows,signals,version' : 'rows,version') ||
       v.version !== (learning ? 2 : 1) ||
       !Array.isArray(v.rows) || v.rows.length > rowsLimit || (!allowEmpty && !v.rows.length)) return null;
    if (!v.rows.every(r => Array.isArray(r) && r.length === 6 && PLATFORMS.has(r[0]) &&
        typeof r[1] === 'string' && POST.test(r[1]) &&
        Number.isInteger(r[2]) && Number.isInteger(r[3]) && 0 <= r[2] && r[2] <= r[3] && r[3] <= day &&
        Number.isInteger(r[4]) && r[4]>=10 && r[4]<=180 && r[4]%5===0 &&
        (r[5]===null || Number.isInteger(r[5]) && r[5]>=0 && r[5]<=6))) return null;
    if (learning) {
      if (!Array.isArray(v.signals) || !v.signals.length || v.signals.length > 3000) return null;
      const key = r => r[0]+':'+r[1], rows = new Map(v.rows.map(r=>[key(r),r])), used = new Set();
      if (rows.size !== v.rows.length) return null;
      for (const s of v.signals) {
        if (!Array.isArray(s) || s.length !== 5 || !PLATFORMS.has(s[0]) || typeof s[1] !== 'string' || !POST.test(s[1]) ||
            typeof s[2] !== 'string' || !POST.test(s[2]) || !Number.isInteger(s[3]) || s[3]<1 || s[3]>63 ||
            !Number.isInteger(s[4]) || s[4]<0 || s[4]>63 || (s[4]&~s[3])) return null;
        const ident=key(s), r=rows.get(ident);
        if (!r || used.has(ident) || r[5] === null || r[3]-r[2]>=14) return null;
        used.add(ident);
      }
    }
    return bytes;
  } catch { return null; }
}
function json(body) {
  return new Response(body,{headers:{'Content-Type':'application/json','Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'}});
}

function approvedTotal(raw) {
  if (raw === '{"version":1,"rows":[]}') return 0;
  // Canonical metadata contains exactly a version and one bounded integer.
  const match = /^\{"v":2,"n":(0|[1-9][0-9]{0,5})\}$/.exec(raw);
  return match && Number(match[1]) <= 100000 ? Number(match[1]) : null;
}


const PATTERN_KEYS = new Set(['short','description','tag','early_speech','early_cut','early_sound']);
function patternReport(raw) {
  try {
    const value = JSON.parse(raw), seen = new Set();
    if (!value || Object.keys(value).sort().join(',') !== 'rows,v' || value.v !== 1 ||
        !Array.isArray(value.rows) || !value.rows.length || value.rows.length > PATTERN_KEYS.size) return null;
    for (const row of value.rows) {
      if (!Array.isArray(row) || row.length !== 6 || !PATTERN_KEYS.has(row[0]) || seen.has(row[0]) ||
          !row.slice(1).every(Number.isInteger)) return null;
      const [key,hi,nh,lo,nl,creators] = row;
      if (!(nh === nl && nh >= 20 && nh <= 100000 && hi >= 0 && hi <= nh &&
            lo >= 0 && lo <= nl && creators >= 3 && creators <= nh)) return null;
      seen.add(key);
    }
    return JSON.stringify({v:1,rows:value.rows.sort((a,b)=>a[0].localeCompare(b[0]))});
  } catch { return null; }
}
async function boundedText(req, cap) {
  if (!req.body || req.headers.get('Content-Type') !== 'application/json' ||
      Number(req.headers.get('Content-Length')) > cap) return null;
  const stream = req.body.getReader(), bytes = new Uint8Array(cap);
  let len = 0;
  for (;;) {
    const part = await stream.read();
    if (part.done) break;
    if (part.value.byteLength > cap-len) { await stream.cancel(); return null; }
    bytes.set(part.value,len);
    len += part.value.byteLength;
  }
  try { return new TextDecoder('utf-8',{fatal:true}).decode(bytes.slice(0,len)); }
  catch { return null; }
}
const LEARNING_LIMIT=2304;
function learningPayload(raw) {
  try {
    const v=JSON.parse(raw);
    if (!v || Object.keys(v).sort().join(',')!=='n,rows,v' || v.v!==3 || !Number.isInteger(v.n) ||
        v.n<0 || v.n>100000 || !Array.isArray(v.rows) || v.rows.some(r=>!Array.isArray(r) || r[2]*2>v.n)) return null;
    const patterns=v.rows.length ? patternReport(JSON.stringify({v:1,rows:v.rows})) : '{"v":1,"rows":[]}';
    return patterns === null ? null : {v:3,n:v.n,rows:JSON.parse(patterns).rows};
  } catch { return null; }
}
async function approvedLearning(env) {
  const item=await env.APPROVED.get(SNAPSHOT);
  if (!item) return {v:3,n:0,rows:[]};
  if (item.size>LEARNING_LIMIT) return null;
  const raw=await new Response(item.body).text();
  const other=approvedTotal(raw);
  if (other!==null) return {v:3,n:other,rows:[]};
  const approved=learningPayload(raw);
  if (approved && item.uploaded instanceof Date && Date.now()-item.uploaded.getTime()>28*86400000) approved.rows=[];
  return approved;
}

const DEVICE_NAMES='device-private/username-registry.json';
const RESEARCH_NAME=/^[a-z0-9][a-z0-9_-]{1,23}$/;
const DEVICE_NAME_LIMIT=1024;
async function nameRegistry(inbox) {
  const item=await inbox.get(DEVICE_NAMES);
  if (!item) return {entries:[],condition:{etagDoesNotMatch:'*'}};
  if (item.size>100000) throw new Error('Invalid research name registry');
  const entries=JSON.parse(await item.text());
  if (!Array.isArray(entries) || entries.length>DEVICE_NAME_LIMIT ||
      entries.some(r=>!Array.isArray(r) || r.length!==2 || !RESEARCH_NAME.test(r[0]) || !RECEIPT.test(r[1])))
    throw new Error('Invalid research name registry');
  return {entries,condition:{etagMatches:item.etag}};
}
async function claimName(inbox,name,digest) {
  for (let attempt=0;attempt<5;attempt++) {
    const {entries,condition}=await nameRegistry(inbox);
    const occupied=entries.find(([label])=>label===name);
    if (occupied) return occupied[1]===digest ? 204 : 409;
    const next=entries.filter(([,id])=>id!==digest);
    if (next.length>=DEVICE_NAME_LIMIT) return 503;
    next.push([name,digest]);
    if (await inbox.put(DEVICE_NAMES,JSON.stringify(next),{onlyIf:condition})) return 204;
  }
  return 503;
}

export default { async fetch(req, env) {
  const path = new URL(req.url).pathname;
  const [reader, writer, owner] = [env.READER_KEY,env.CONTRIBUTOR_KEY,env.CURATOR_KEY];
  if (!reader || !writer || !owner || new Set([reader,writer,owner]).size !== 3) return reply(503);

  if (path==='/v1/device-username' && req.method==='POST') {
    if (env.RESEARCH_DEVICE_HISTORY !== 'enabled') return reply(404);
    if (!(await authorized(req,reader))) return reply(403);
    const secret=req.headers.get('X-EZProp-Device') ?? '';
    if (!RECEIPT.test(secret)) return reply(403);
    let value;
    try { value=JSON.parse(await boundedText(req,128)); } catch { return reply(400); }
    if (!value || Object.keys(value).join(',')!=='username' || typeof value.username!=='string') return reply(400);
    const name=value.username.trim().toLowerCase();
    if (!RESEARCH_NAME.test(name)) return reply(400);
    return reply(await claimName(env.INBOX,name,await receiptHash('ezprop-device-v1:'+secret)));
  }
  if (path==='/v1/device-history' && req.method==='GET') {
    if (env.RESEARCH_DEVICE_HISTORY !== 'enabled') return reply(404);
    if (!(await authorized(req,reader))) return reply(403);
    const secret=req.headers.get('X-EZProp-Device') ?? '';
    if (!RECEIPT.test(secret)) return reply(403);
    const digest=await receiptHash('ezprop-device-v1:'+secret);
    const prefix='device-history/'+digest+'/';
    const page=await env.INBOX.list({prefix,limit:20});
    const items=[];
    for (const entry of page.objects.slice(0,20)) {
      const name=entry.key.slice(prefix.length);
      if (!FILENAME.test(name)) continue;
      const item=await env.INBOX.head(name);
      if (!item || item.customMetadata?.deviceProfile!==digest) continue;
      const result=await receipt(env,name,item);
      if (result && !expired(result.report?.received)) items.push(result.report);
    }
    items.sort((a,b)=>b.received-a.received);
    return json(JSON.stringify({v:1,items,more:Boolean(page.truncated)}));
  }
  if (path==='/v1/contribution-results' && req.method==='GET') {
    const name=req.headers.get('X-EZProp-Bundle') ?? '', key=req.headers.get('X-EZProp-Receipt') ?? '';
    if (!FILENAME.test(name) || !RECEIPT.test(key)) return reply(404);
    const mine=await receipt(env,name);
    if (!mine || expired(mine.report?.received) || !receiptMatches(mine.hash,await receiptHash(key))) return reply(404);
    return json(JSON.stringify(mine.report));
  }
  if (path==='/v1/approved/learning' && req.method==='GET') {
    if (!(await authorized(req,reader))) return reply(403);
    const report=await approvedLearning(env);
    return report ? json(JSON.stringify(report)) : reply(412);
  }
  if (path==='/v1/approved' && req.method==='GET') {
    if (!(await authorized(req,reader))) return reply(403);
    const item = await env.APPROVED.get(SNAPSHOT);
    if (!item) return reply(404);
    if (item.size > LEARNING_LIMIT) return reply(412);
    const raw = await new Response(item.body).text();
    const count = approvedTotal(raw) ?? learningPayload(raw)?.n ?? null;
    return count === null ? reply(412) : json(JSON.stringify({v:2,n:count}));
  }
  if ((path==='/v1/contributions' || path==='/v1/learning/contributions') && req.method==='POST') {
    if (!(await authorized(req,writer))) return reply(403);
    const name = req.headers.get('X-EZProp-Bundle') || '';
    if (!FILENAME.test(name)) return reply(400);
    const body = await bundle(req,MAX_IN,25000,false,path==='/v1/learning/contributions');
    if (!body) return reply(400);
    const key = req.headers.get('X-EZProp-Receipt');
    if (key !== null && !RECEIPT.test(key)) return reply(400);
    const options={onlyIf:{etagDoesNotMatch:'*'}};
    if (key !== null) options.customMetadata={receiptHash:await receiptHash(key),
                                              receiptReport:JSON.stringify(privateSummary(body))};
    const device=req.headers.get('X-EZProp-Device');
    if (device!==null) {
      if (env.RESEARCH_DEVICE_HISTORY !== 'enabled') return reply(412);
      if (!RECEIPT.test(device) || key===null) return reply(400);
      if (await env.INBOX.head(name)) return reply(409);
      const digest=await receiptHash('ezprop-device-v1:'+device);
      if (!(await nameRegistry(env.INBOX)).entries.some(([,id])=>id===digest)) return reply(412);
      options.customMetadata.deviceProfile=digest;
      // The marker alone proves nothing. Reads also verify the inbox object's
      // bound digest. If the main write fails, no orphan marker is exposed.
      await env.INBOX.put('device-history/'+digest+'/'+name,'');
    }
    const put = await env.INBOX.put(name,body,options);
    return reply(put ? 204 : 409);
  }
  if (!path.startsWith('/v1/curator/')) return reply(404);
  if (!(await authorized(req,owner))) return reply(403);

  if (path==='/v1/curator/contribution-result' && req.method==='PUT') {
    const name=req.headers.get('X-EZProp-Bundle') ?? '';
    if (!FILENAME.test(name)) return reply(400);
    const raw=await boundedText(req,256);
    let decision;
    try { decision=JSON.parse(raw); } catch { return reply(400); }
    if (!decision || Object.keys(decision).sort().join(',')!=='accepted,added,status' ||
        !['approved','rejected'].includes(decision.status) || !Number.isInteger(decision.accepted) ||
        !Number.isInteger(decision.added) || decision.added<0 || decision.accepted<decision.added ||
        (decision.status==='rejected' && decision.accepted!==0)) return reply(400);
    const mine=await receipt(env,name);
    if (!mine || expired(mine.report?.received)) return reply(404);
    const {report}=mine;
    const count=report.platforms.reduce((n,r)=>n+r[1],0);
    if (decision.accepted>count) return reply(400);
    if (report.status!=='pending') {
      return reply(report.status===decision.status && report.accepted===decision.accepted &&
                   report.added===decision.added ? 204 : 409);
    }
    Object.assign(report,decision);
    const prior=await env.INBOX.put(receiptPath(name),JSON.stringify(mine),{onlyIf:{etagDoesNotMatch:'*'}});
    return reply(prior ? 204 : 409);
  }
  if (path==='/v1/curator/learning' && req.method==='PUT') {
    const raw=await boundedText(req,LEARNING_LIMIT);
    const report=raw===null ? null : learningPayload(raw);
    if (!report) return reply(400);
    const current=await approvedLearning(env);
    if (!current || current.n>report.n) return reply(409);
    await env.APPROVED.put(SNAPSHOT,JSON.stringify(report));
    return reply(204);
  }
  if (path==='/v1/curator/approved' && req.method==='PUT') {
    const length = Number(req.headers.get('Content-Length'));
    if (!Number.isInteger(length) || length < 1 || length > 64 ||
        req.headers.get('Content-Type') !== 'application/json' || !req.body) return reply(400);
    // Content-Length alone does not bound a stream. Read at most the format limit.
    const stream = req.body.getReader();
    const body = new Uint8Array(64); let used = 0;
    for (;;) {
      const part = await stream.read();
      if (part.done) break;
      if (part.value.byteLength > body.length - used) { await stream.cancel(); return reply(400); }
      body.set(part.value, used); used += part.value.byteLength;
    }
    if (used !== length) return reply(400);
    const raw = new TextDecoder().decode(body.slice(0, used));
    const count = approvedTotal(raw);
    if (count === null || raw === '{"version":1,"rows":[]}') return reply(400);
    const previous=await env.APPROVED.get(SNAPSHOT);
    if (previous && (previous.size>LEARNING_LIMIT ||
        learningPayload(await new Response(previous.body).text()))) return reply(409);
    await env.APPROVED.put(SNAPSHOT, JSON.stringify({v:2,n:count}));
    return reply(204);
  }
  if (path==='/v1/curator/inbox' && req.method==='GET') {
    const list = await env.INBOX.list({prefix:'ezprop-contribution-',limit:101});
    if (list.truncated || list.objects.length>100) return reply(409,'Curator inbox limit exceeded');
    return json(JSON.stringify(list.objects.map(o=>o.key).filter(n=>FILENAME.test(n))));
  }
  const name = path.slice('/v1/curator/inbox/'.length);
  if (req.method==='GET' && path.startsWith('/v1/curator/inbox/') && FILENAME.test(name)) {
    const item = await env.INBOX.get(name);
    return item ? json(item.body) : reply(404);
  }
  return reply(404);
}};
