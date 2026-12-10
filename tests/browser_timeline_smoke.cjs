
const assert=require('node:assert/strict'),fs=require('node:fs'),os=require('node:os'),path=require('node:path'),http=require('node:http');
const {spawn}=require('node:child_process');
// Run from the EZProp root with Node 24+ and an installed Chrome.
const root=process.cwd();
const timeline=fs.readFileSync(path.join(root,'assets','creator_timeline','index.html'));
const media=fs.readFileSync(path.join(root,'assets','studio','media.js'));
const sample=fs.readFileSync(path.join(root,'assets','sample.mp4'));
const fixture={scenes:[{id:'a',title:'Opening',start:0,end:3,visual:'Card',transition:'Cut',voice:true,cues:[[0,2,'Opening words']]},{id:'b',title:'Ending',start:3,end:6,visual:'Card',transition:'Cut',voice:false,cues:[]}],
 selected:'a',duration:6,story_duration:6,credits:[],music:[],captions:true,exact:true,can_split:true,playhead:0,snap:true,preview:false,imports:[{track:'voice',label:'Imported voice',offset:1,start:1,end:2}]};
const page='<style>body{margin:0} iframe{display:block;border:0;width:1100px;height:270px}</style><script>window.events=[];window.addEventListener("message",e=>{if(e.origin!==location.origin||e.source!==document.querySelector("iframe").contentWindow)return;events.push(e.data);if(e.data.type==="streamlit:componentReady")render(false);});function render(preview){document.querySelector("iframe").contentWindow.postMessage({type:"streamlit:render",args:{...'+JSON.stringify(fixture)+',preview}},location.origin)}</script><div class="st-key-create-timeline-host"><iframe title="creator_timeline" src="/timeline"></iframe></div><div class="st-key-create-video-preview ez-player"><button class="ez-player-toggle" data-name="test"></button><button class="ez-player-mute"></button><video id="preview" preload="auto" src="/video" width="320" muted></video><input class="ez-range" type="range" max="1000"><span class="ez-player-time"></span></div><script src="/media.js"></script>';
const files={'/':[page,'text/html'],'/timeline':[timeline,'text/html'],'/media.js':[media,'text/javascript'],'/video':[sample,'video/mp4']};
const server=http.createServer((req,res)=>{const f=files[req.url];if(!f){res.writeHead(404).end();return;}const bytes=Buffer.from(f[0]);
 if(req.url==='/video'&&req.headers.range){const [,a,b]=/^bytes=(\d+)-(\d*)$/.exec(req.headers.range)||[];const begin=+a||0,end=b?Math.min(+b,bytes.length-1):bytes.length-1;
 res.writeHead(206,{'Content-Type':f[1],'Accept-Ranges':'bytes','Content-Range':'bytes '+begin+'-'+end+'/'+bytes.length,'Content-Length':end-begin+1});res.end(bytes.subarray(begin,end+1));return;}
 res.writeHead(200,{'Content-Type':f[1],'Content-Length':bytes.length,'Accept-Ranges':'bytes'});res.end(bytes);});
const wait=ms=>new Promise(r=>setTimeout(r,ms));
async function until(fn,label){for(let i=0;i<100;i++){const r=await fn();if(r)return r;await wait(100);}throw Error('Timeout: '+label);}
const profile=fs.mkdtempSync(path.join(os.tmpdir(),'ezprop-timeline-')); let browser,ws;
(async()=>{
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const address='http://127.0.0.1:'+server.address().port;
 const chrome=process.env.EZPROP_TEST_BROWSER || path.join(process.env.ProgramFiles,'Google','Chrome','Application','chrome.exe');
 browser=spawn(chrome,['--headless=new','--no-first-run','--disable-background-networking','--disable-sync','--remote-debugging-address=127.0.0.1','--remote-debugging-port=0','--user-data-dir='+profile,'--window-size=1300,850',address],{windowsHide:true,stdio:'ignore'});
 const port=await until(()=>{try{return fs.readFileSync(path.join(profile,'DevToolsActivePort'),'utf8').split(/\r?\n/)[0]}catch{return false}},'fresh browser');
 const list=await (await fetch('http://127.0.0.1:'+port+'/json/list')).json();
 ws=new WebSocket(list.find(x=>x.type==='page').webSocketDebuggerUrl);
 await new Promise((r,j)=>{ws.addEventListener('open',r,{once:true});ws.addEventListener('error',j,{once:true});});
 let id=0;const pending=new Map();
 ws.addEventListener('message',e=>{const m=JSON.parse(e.data),p=pending.get(m.id);if(p){pending.delete(m.id);m.error?p[1](m.error):p[0](m.result);}});
 ws.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.method==='Runtime.exceptionThrown')console.error(m.params.exceptionDetails.exception?.description);});
 const call=(method,params={})=>new Promise((r,j)=>{pending.set(++id,[r,j]);ws.send(JSON.stringify({id,method,params}));});
 const x=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description??r.exceptionDetails.text);return r.result.value;};
 await call('Runtime.enable');
 const d='document.querySelector("iframe").contentDocument';
 const last=type=>x('events.filter(e=>e.value?.type==='+JSON.stringify(type)+').at(-1)?.value');
 const act=type=>until(()=>last(type),type);
 const pos=(selector,f=.5)=>x('(()=>{const r='+d+'.querySelector('+JSON.stringify(selector)+').getBoundingClientRect();return {x:r.left+r.width*'+f+',y:r.top+r.height/2}})()');
 async function mouse(type,p,buttons=0){await call('Input.dispatchMouseEvent',{type,...p,button:buttons||type!=='mouseMoved'?'left':'none',buttons,clickCount:type==='mouseMoved'?0:1});}
 async function click(selector,f){const p=await pos(selector,f);await mouse('mousePressed',p,1);await mouse('mouseReleased',p);}
 async function drag(selector,target){const p=await pos(selector);await mouse('mouseMoved',p);await mouse('mousePressed',p,1);await mouse('mouseMoved',target,1);await mouse('mouseReleased',target);}
 await until(()=>x(d+'?.querySelectorAll(".shot").length===2'),'component ready');
 await click('#next-scene');assert.equal((await act('seek')).seconds,3);
 await click('.ruler',.495);assert.equal((await until(async()=>{const v=await last('seek');return v?.seconds===3&&await x('events.filter(e=>e.value?.type==="seek").length')===2&&v},'ruler snap')).seconds,3);
 await click('.ruler',.25);await click('#split');assert.ok(Math.abs((await act('split')).seconds-1.5)<.02);
 await click('#zoomin');assert.equal(await x(d+'.querySelector("#zoom-level").textContent'),'2x');await click('#fit');
 await drag('.shot[data-scene=a]',await pos('.shot[data-scene=b]',.85));assert.deepEqual((await act('order')).order,['b','a']);
 await wait(350);

 const r=await pos('.ruler',.52), i=await pos('.imported');
 await mouse('mouseMoved',i);await mouse('mousePressed',i,1);await wait(80);
 const mid={x:(r.x+i.x)/2,y:i.y};await mouse('mouseMoved',mid,1);await wait(80);
 await mouse('mouseMoved',{x:r.x,y:i.y},1);await mouse('mouseReleased',{x:r.x,y:i.y});

 const moved=await act('move-track');assert.equal(moved.track,'voice');assert.ok(moved.seconds>2&&moved.seconds<4);
 assert.equal(await x(d+'.querySelectorAll(".voice, .captions").length'),2);
 await until(()=>x('document.querySelector("#preview").readyState>=2'),'preview ready before seek');
 await x('render(true)');await wait(300);await click('#next-scene');
 assert.equal(await until(()=>x('events.findLast(e=>e.type==="ezprop:creator-seek")?.seconds'),'preview seek message'),3);
 await until(()=>x('document.querySelector("#preview").readyState>=2'),'real preview media loaded');

 await until(()=>x('Math.abs(document.querySelector("#preview").currentTime-3)<.15'),'timeline actually seeks the video');
 await x('document.querySelector("#preview").play().then(()=>true)');
 await until(()=>x('document.querySelector("#preview").currentTime>3.1'),'real playback advanced');
 await x('document.querySelector("#preview").pause();true');
 console.log('PASS in headless Chrome: snapping, scene navigation, split dispatch, zoom, actual pointer scene reorder, imported voice drag, generated lanes, preview bridge event, and real media playback.');
})().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>{ws?.close();browser?.kill();server.close();setTimeout(()=>{try{const target=fs.realpathSync(profile), base=fs.realpathSync(os.tmpdir()); if(path.dirname(target)===base&&path.basename(target).startsWith('ezprop-timeline-'))fs.rmSync(target,{recursive:true,force:true})}catch{}},700);});
