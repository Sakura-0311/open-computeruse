import { createServer } from 'node:http'
import { randomBytes, randomUUID, timingSafeEqual } from 'node:crypto'
const MAX_WAV = 4*1024*1024
const MAX_BODY = Math.ceil(MAX_WAV/3)*4 + 1024
const MAX_TEXT = 64*1024
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i
const errors = {
  invalid_request:[400,'Invalid request'], unauthorized:[401,'Unauthorized'], unavailable:[503,'Host capability unavailable'],
  busy:[409,'Another request is active'], generation_exhausted:[409,'Host generation exhausted; disable and re-enable DSH Sidekick, then reconnect OCU'], replay:[409,'Request already used'], route_changed:[409,'Host default route changed'],
  cancelled:[409,'Request cancelled'], timeout:[504,'Request timed out'], provider_failed:[502,'Host provider call failed'],
  not_ready:[409,'Local SenseVoice is not ready'], response_invalid:[502,'Host returned an invalid response'],
}
class BridgeError extends Error { constructor(code) { super(code); this.code = code } }
const fail = code => { throw new BridgeError(code) }
function label(s) {
  // Model/provider identities are labels only: refuse URL/userinfo/control
  // sequences or plausible credential-shaped strings, never echo diagnostics.
  return typeof s==='string' && s.length>0 && s.length<=128 &&
    !/[:@?#\s\x00-\x1f\x7f]|(?:^|[\/_-])(?:sk|key|token|secret)[-_][A-Za-z0-9_-]{12,}/i.test(s) ? s : null
}
function selection(ctx) {
  const s = ctx.agentDefaultModel.currentSelection()
  const provider = label(s?.provider), model = label(s?.model)
  if (typeof ctx.llm.prepareCall!=='function'||!provider||!model||(s.reasoningEffort!==undefined&&!label(s.reasoningEffort))||!ctx.llm.listProviders().some(x=>x.id===provider)) return null
  return { provider, model, ...(s.reasoningEffort===undefined?{}:{reasoningEffort:s.reasoningEffort}) }
}
function localSpeech(ctx) {
  const speech = ctx.get('speechToText')
  if(!speech||typeof speech.snapshot!=='function'||typeof speech.resolve!=='function'||typeof speech.transcribe!=='function')return {speech:null,exists:false,ready:false}
  const providers=speech.snapshot()?.providers
  const info=Array.isArray(providers)?providers.find(p=>p?.id==='sensevoice-local'&&p.location==='host-local'):null
  return { speech, exists:!!info, ready:info?.preparation?.phase==='ready' || info?.preparation?.phase==='standby' }
}
function isSame(a,b) { return !!a && !!b && a.provider===b.provider && a.model===b.model && a.reasoningEffort===b.reasoningEffort }
function strictObject(v,keys) { return v!==null && typeof v==='object' && !Array.isArray(v) && Object.keys(v).every(k=>keys.includes(k)) }
function requireId(v) { if(typeof v!=='string'||!UUID.test(v)) fail('invalid_request'); return v }
function safeEqual(a,b) { if(typeof a!=='string')return false;const x=Buffer.from(a),y=Buffer.from(b);return x.length===y.length&&timingSafeEqual(x,y) }
function wave(encoded) {
  if(typeof encoded!=='string'||encoded.length>Math.ceil(MAX_WAV/3)*4||encoded.length%4) fail('invalid_request')
  const b=Buffer.from(encoded,'base64')
  if(b.length<46||b.length>MAX_WAV||b.toString('base64')!==encoded||
      b.toString('ascii',0,4)!=='RIFF'||b.readUInt32LE(4)!==b.length-8||b.toString('ascii',8,12)!=='WAVE') fail('invalid_request')
  // Canonical single fmt/data chunks only, PCM 16k mono 16-bit, no hidden
  // trailing metadata. Accept standard 44-byte PCM header.
  if(b.toString('ascii',12,16)!=='fmt '||b.readUInt32LE(16)!==16||b.readUInt16LE(20)!==1||
      b.readUInt16LE(22)!==1||b.readUInt32LE(24)!==16000||b.readUInt32LE(28)!==32000||
      b.readUInt16LE(32)!==2||b.readUInt16LE(34)!==16||b.toString('ascii',36,40)!=='data'||
      b.readUInt32LE(40)!==b.length-44||(b.length-44)%2||b.length-44>120*32000) fail('invalid_request')
  return b
}
async function plan(ctx,v,signal) {
  if(!strictObject(v,['request_id','prompt','expected_provider','expected_model','expected_reasoning_effort'])||
     typeof v.prompt!=='string'||!v.prompt.trim()||Buffer.byteLength(v.prompt)>MAX_TEXT||
     typeof v.expected_provider!=='string'||typeof v.expected_model!=='string'||typeof v.expected_reasoning_effort!=='string') fail('invalid_request')
  const chosen=selection(ctx)
  if(!chosen) fail('unavailable')
  if(chosen.provider!==v.expected_provider||chosen.model!==v.expected_model||(chosen.reasoningEffort??'')!==v.expected_reasoning_effort) fail('route_changed')
  signal.throwIfAborted()
  // Official one-shot LLM service, deliberately no Agent, Session, files,
  // tool schemas, provider override or API secret. Output is never executed.
  if(typeof ctx.llm.prepareCall!=='function')fail('unavailable')
  const prepared=await ctx.llm.prepareCall({...chosen,maxTokens:4096},signal)
  signal.throwIfAborted()
  if(!isSame(chosen,selection(ctx))||prepared?.config?.provider!==chosen.provider||prepared.config.model!==chosen.model||(chosen.reasoningEffort!==undefined&&prepared.config.reasoningEffort!==chosen.reasoningEffort))fail('route_changed')
  const messages=Object.freeze([Object.freeze({role:'user',content:Object.freeze([Object.freeze({type:'text',text:v.prompt})])})])
  const opts=Object.freeze({...prepared.config,messages,tools:Object.freeze([]),signal})
  let finished=false, output='', bytes=0
  const blocks=new Map()
  for await(const chunk of prepared.stream(opts)) {
    signal.throwIfAborted()
    if(!isSame(chosen,selection(ctx))) fail('route_changed')
    if(finished||!['block-start','block-end','text-delta','reasoning-delta','usage','finish'].includes(chunk.type)) fail('response_invalid')
    if(chunk.type==='tool-call-delta'||(chunk.type==='block-start'&&!['text','reasoning'].includes(chunk.blockType))||
      (chunk.type==='block-end'&&!['text','reasoning'].includes(chunk.block?.type))) fail('response_invalid')
    if(chunk.type==='block-start'){
      if(!Number.isInteger(chunk.index)||chunk.index<0||chunk.index>1024||blocks.has(chunk.index))fail('response_invalid')
      blocks.set(chunk.index,{kind:chunk.blockType,text:'',closed:false})
    }else if(chunk.type==='text-delta'||chunk.type==='reasoning-delta'){
      const block=blocks.get(chunk.index)
      if(!block||block.closed||block.kind!==(chunk.type==='text-delta'?'text':'reasoning')||typeof chunk.text!=='string')fail('response_invalid')
      bytes+=Buffer.byteLength(chunk.text)
      if(bytes>MAX_TEXT*4)fail('response_invalid')
      block.text+=chunk.text
      if(block.kind==='text'){output+=chunk.text;if(Buffer.byteLength(output)>MAX_TEXT)fail('response_invalid')}
    }else if(chunk.type==='block-end'){
      const block=blocks.get(chunk.index)
      if(!block||block.closed||chunk.block.type!==block.kind||chunk.block.text!==block.text)fail('response_invalid')
      block.closed=true
    }else if(chunk.type==='finish'){
      if(chunk.reason?.kind!=='stop')fail('provider_failed')
      if([...blocks.values()].some(block=>!block.closed))fail('response_invalid')
      finished=true
    }
  }
  signal.throwIfAborted()
  if(!isSame(chosen,selection(ctx))) fail('route_changed')
  if(!finished||!output.trim()) fail('response_invalid')
  return {text:output}
}
async function asr(ctx,v,signal) {
  if(!strictObject(v,['request_id','wav_base64','provider_id'])||v.provider_id!=='sensevoice-local') fail('invalid_request')
  const audio=wave(v.wav_base64)
  const {speech,exists,ready}=localSpeech(ctx)
  if(!exists||!ready) fail('not_ready')
  signal.throwIfAborted()
  const spec=speech.resolve({audio,providerId:'sensevoice-local',language:'auto'})
  if(spec?.provider?.info?.id!=='sensevoice-local'||spec.provider.info.location!=='host-local'||spec.audio!==audio||spec.language!=='auto') fail('unavailable')
  const result=await speech.transcribe(spec,signal)
  signal.throwIfAborted()
  if(ctx.get('speechToText')!==speech) fail('unavailable')
  if(typeof result?.text!=='string'||Buffer.byteLength(result.text)>MAX_TEXT) fail('response_invalid')
  return {text:result.text}
}
async function readBody(req,limit) {
  if(!/^application\/json(?:;\s*charset=utf-8)?$/i.test(req.headers['content-type']||'')) fail('invalid_request')
  if(req.headers['content-encoding']&&req.headers['content-encoding']!=='identity') fail('invalid_request')
  const chunks=[]; let size=0
  for await(const c of req) { size+=c.length; if(size>limit) {req.destroy();fail('invalid_request')} chunks.push(c) }
  try { return JSON.parse(Buffer.concat(chunks).toString('utf8')) } catch { fail('invalid_request') }
}
export async function createBridge(ctx,discovery,{timeout=120000,drainTimeout=2000,maxUsed=10000,lifetime}={}) {
  const token=randomBytes(32).toString('hex'), generation=randomUUID()
  const pending=new Map(), used=new Set(), tasks=new Set()
  let stopped=false, ready=false, closed, revoking, retiring=false
  function exhaust(res){
    if(!retiring){
      retiring=true
      ctx.logger?.error("OCU DSH bridge generation exhausted; disable and re-enable Sidekick, then reconnect OCU.")
      // Never evict used IDs under the same token/generation. Finish the
      // error response, then revoke and release the bridge for explicit restart.
      res.once("finish",()=>void close());res.once("close",()=>void close())
    }
    fail("generation_exhausted")
  }
  const server=createServer({requestTimeout:15000,headersTimeout:5000,maxHeaderSize:8192},async(req,res)=>{
    const respond=(status,value)=>{if(!res.destroyed&&!res.writableEnded){res.writeHead(status,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store','Connection':'close','X-Content-Type-Options':'nosniff'});res.end(JSON.stringify(value))}}
    try {
      if(!ready||stopped||req.socket.remoteAddress!=='127.0.0.1'||req.headers.host!==`127.0.0.1:${server.address()?.port}`||
         req.headers.origin!==undefined||req.headers.referer!==undefined||Object.keys(req.headers).some(k=>k.startsWith('sec-fetch-'))||
         req.method!=='POST'||!safeEqual(req.headers.authorization,`Bearer ${token}`)||!safeEqual(req.headers['x-ocu-generation'],generation)) fail('unauthorized')
      const path=req.url
      if(!['/v1/status','/v1/plan','/v1/asr','/v1/cancel'].includes(path)) fail('invalid_request')
      const v=await readBody(req,path==='/v1/asr'?MAX_BODY:path==='/v1/plan'?MAX_TEXT*6+1024:2048)
      if(stopped) fail('unavailable')
      if(path==='/v1/status') {
        if(!strictObject(v,['request_id'])) fail('invalid_request')
        if(v.request_id!==undefined) requireId(v.request_id)
        const s=selection(ctx), speech=localSpeech(ctx)
        return respond(200,{model:s?.model??'',provider:s?.provider??'',reasoning_effort:s?.reasoningEffort??'',capabilities:{plan:!!s,asr:speech.exists,asr_ready:!!speech.ready}})
      }
      const id=requireId(v?.request_id)
      if(path==='/v1/cancel') {
        if(!strictObject(v,['request_id'])) fail('invalid_request')
        if(!used.has(id)){if(retiring||used.size>=maxUsed)exhaust(res);used.add(id)}
        pending.get(id)?.abort(new BridgeError('cancelled'))
        return respond(200,{cancelled:true})
      }
      if(used.has(id)) fail('replay')
      if(retiring||used.size>=maxUsed)exhaust(res)
      if(pending.size>=1) fail('busy')
      const pinned=path==='/v1/plan'?selection(ctx):null
      used.add(id)
      const ctrl=new AbortController()
      pending.set(id,ctrl)
      const timer=setTimeout(()=>ctrl.abort(new BridgeError('timeout')),timeout); timer.unref?.()
      const routeTimer=pinned?setInterval(()=>{try{if(!isSame(pinned,selection(ctx)))ctrl.abort(new BridgeError('route_changed'))}catch{ctrl.abort(new BridgeError('route_changed'))}},250):null
      routeTimer?.unref?.()
      const disconnected=()=>{if(!res.writableEnded)ctrl.abort(new BridgeError('cancelled'))}
      res.once('close',disconnected)
      const task=Promise.resolve().then(()=>{ctrl.signal.throwIfAborted();return (path==='/v1/plan'?plan:asr)(ctx,v,ctrl.signal)})
      // A provider ignoring cancellation cannot send late results or permit
      // concurrent admissions; keep its slot until actual settlement.
      tasks.add(task)
      void task.finally(()=>{tasks.delete(task);clearTimeout(timer);clearInterval(routeTimer);pending.delete(id);res.off('close',disconnected)}).catch(()=>{})
      const aborted=new Promise((_,reject)=>ctrl.signal.addEventListener('abort',()=>reject(ctrl.signal.reason),{once:true}))
      const value=await Promise.race([task,aborted])
      ctrl.signal.throwIfAborted()
      if(stopped) fail('cancelled')
      respond(200,value)
    } catch(e) {
      const code=e instanceof BridgeError&&Object.hasOwn(errors,e.code)?e.code:'provider_failed'
      const [status,message]=errors[code];respond(status,{error:{code,message}})
    }
  })
  server.maxConnections=8
  server.keepAliveTimeout=1000
  server.setTimeout(15000,s=>{ // active provider request may take longer; idle clients are bounded
    if(!pending.size)s.destroy()
  })
  lifetime?.throwIfAborted()
  await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(0,'127.0.0.1',resolve)})
  const record={version:1,port:server.address().port,token,generation,pid:process.pid,started_at:new Date().toISOString()}
  function stop(){if(stopped)return;stopped=true;for(const c of pending.values())c.abort(new BridgeError('cancelled'));server.close();server.closeAllConnections();revoking=Promise.resolve().then(()=>discovery.revoke(generation));void revoking.catch(()=>{})}
  async function close(){
    if(!closed){
      stop()
      // Admission is already revoked. Remove only this generation's discovery
      // promptly; retain the owner lock until any uncooperative provider settles.
      const drain=(async()=>{await revoking;await Promise.allSettled([...tasks]);await discovery.close(generation)})()
      void drain.catch(()=>ctx.logger?.error('OCU DSH bridge teardown incomplete; stop Host and follow stale lock guidance.'))
      closed=(async()=>{let timer;try{const completed=await Promise.race([drain.then(()=>true,()=>false),new Promise(r=>{timer=setTimeout(()=>r(false),drainTimeout)})]);if(!completed)ctx.logger?.error('OCU DSH bridge stopped; provider cleanup pending. Re-enable only after cleanup or restart Host.')}finally{clearTimeout(timer)}})()
    }
    await closed
  }
  const onDispose=()=>stop()
  lifetime?.addEventListener('abort',onDispose,{once:true})
  try { lifetime?.throwIfAborted();await discovery.publish(record);lifetime?.throwIfAborted();ready=true }catch(e){await close();throw e}
  return {stop,close}
}
