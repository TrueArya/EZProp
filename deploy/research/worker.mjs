const MAX_IN = 4000000, MAX_OUT = 12000000, SNAPSHOT = 'approved.json';
const POST = /^[0-9a-f]{32}$/;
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
async function bundle(req, limit, rowsLimit, allowEmpty) {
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
    if (!v || Object.keys(v).sort().join(',') !== 'rows,version' || v.version !== 1 ||
       !Array.isArray(v.rows) || v.rows.length > rowsLimit || (!allowEmpty && !v.rows.length)) return null;
    if (!v.rows.every(r => Array.isArray(r) && r.length === 6 && PLATFORMS.has(r[0]) &&
        typeof r[1] === 'string' && POST.test(r[1]) &&
        Number.isInteger(r[2]) && Number.isInteger(r[3]) && 0 <= r[2] && r[2] <= r[3] && r[3] <= day &&
        Number.isInteger(r[4]) && r[4]>=10 && r[4]<=180 && r[4]%5===0 &&
        (r[5]===null || Number.isInteger(r[5]) && r[5]>=0 && r[5]<=6))) return null;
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

export default { async fetch(req, env) {
  const path = new URL(req.url).pathname;
  const [reader, writer, owner] = [env.READER_KEY,env.CONTRIBUTOR_KEY,env.CURATOR_KEY];
  if (!reader || !writer || !owner || new Set([reader,writer,owner]).size !== 3) return reply(503);
  if (path==='/v1/approved' && req.method==='GET') {
    if (!(await authorized(req,reader))) return reply(403);
    const item = await env.APPROVED.get(SNAPSHOT);
    if (!item) return reply(404);
    if (item.size > 64) return reply(412);
    const raw = await new Response(item.body).text();
    const count = approvedTotal(raw);
    return count === null ? reply(412) : json(JSON.stringify({v:2,n:count}));
  }
  if (path==='/v1/contributions' && req.method==='POST') {
    if (!(await authorized(req,writer))) return reply(403);
    const name = req.headers.get('X-EZProp-Bundle') || '';
    if (!FILENAME.test(name)) return reply(400);
    const body = await bundle(req,MAX_IN,25000,false);
    if (!body) return reply(400);
    const put = await env.INBOX.put(name,body,{onlyIf:{etagDoesNotMatch:'*'}});
    return reply(put ? 204 : 409);
  }
  if (!path.startsWith('/v1/curator/')) return reply(404);
  if (!(await authorized(req,owner))) return reply(403);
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
    await env.APPROVED.put(SNAPSHOT, JSON.stringify({v:2,n:count}));
    return reply(204);
  }
  if (path==='/v1/curator/inbox' && req.method==='GET') {
    const list = await env.INBOX.list({limit:101});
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
