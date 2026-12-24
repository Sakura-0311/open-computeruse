import test from 'node:test'
import { request } from 'node:http'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { mkdtemp, lstat, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createBridge } from '../bridge.mjs'
import { createDiscovery } from '../discovery.mjs'
import { apply } from '../index.mjs'
const wav=()=>{const b=Buffer.alloc(46);b.write('RIFF');b.writeUInt32LE(38,4);b.write('WAVEfmt ',8);b.writeUInt32LE(16,16);b.writeUInt16LE(1,20);b.writeUInt16LE(1,22);b.writeUInt32LE(16000,24);b.writeUInt32LE(32000,28);b.writeUInt16LE(2,32);b.writeUInt16LE(16,34);b.write('data',36);b.writeUInt32LE(2,40);return b.toString('base64')}
async function fixture(t,opts={}) {
 let record, calls=0, speechCalls=0, ready=true, current={provider:'fake',model:'test'}, stream
 const speech={snapshot:()=>({providers:[{id:'sensevoice-local',location:'host-local',preparation:{phase:ready===true?'ready':ready===false?'unprepared':'standby'}}]}),
 resolve: v=>{assert.equal(v.providerId,'sensevoice-local');assert.equal(v.language,'auto');return {provider:{info:{id:'sensevoice-local',location:'host-local'}},audio:v.audio,language:'auto'}},
 transcribe:async()=>{speechCalls++;return {text:'synthetic'}}}
 const ctx={get:k=>k==='speechToText'?speech:undefined,agentDefaultModel:{currentSelection:()=>({...current})},
 llm:{listProviders:()=>[{id:'fake'}],async prepareCall(config){return {config,stream:this.stream}},stream:async function*(v){calls++;assert.deepEqual(v.tools,[]);assert.equal(v.sessionId,undefined);assert.equal(v.provider,'fake');assert.equal(v.model,'test');if(stream){yield* stream(v);return}yield {type:'block-start',index:0,blockType:'text'};yield {type:'text-delta',index:0,text:'{"action":"none"}'};yield {type:'block-end',index:0,block:{type:'text',text:'{"action":"none"}'}};yield {type:'finish',reason:{kind:'stop'}}}}}
 let revoked=false,released=false
 const bridge=await createBridge(ctx,{publish:async v=>{record=v},revoke:async()=>{revoked=true},close:async()=>{released=true}},opts)
 t.after(()=>bridge.close())
 const call=(path,v={},headers={})=>new Promise((resolve,reject)=>{const r=request({hostname:'127.0.0.1',port:record.port,path:'/v1/'+path,method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer '+record.token,'X-OCU-Generation':record.generation,...headers}},res=>{let text='';res.on('data',c=>text+=c);res.on('end',()=>{try{resolve({status:res.statusCode,...JSON.parse(text)})}catch(e){reject(e)}})});r.on('error',reject);r.end(JSON.stringify(v))})
 const p=(id=randomUUID())=>({request_id:id,prompt:'test fixture',expected_provider:'fake',expected_model:'test',expected_reasoning_effort:''})
 const a=()=>({request_id:randomUUID(),provider_id:'sensevoice-local',wav_base64:wav()})
 return {call,p,a,bridge,counts:()=>[calls,speechCalls],unready:()=>{ready=false},standby:()=>{ready='standby'},change:()=>{current={provider:'fake',model:'changed'}},stream:s=>stream=s,states:()=>[revoked,released],record,ctx,effort:v=>{current.reasoningEffort=v}}
}
test('default off does not open bridge',()=>{assert.throws(()=>apply({},{}),/remains disabled/);apply({},{enabled:false})})
test('auth, generation, browser gate, status/no calls',async t=>{const f=await fixture(t);assert.equal((await f.call('status')).model,'test');assert.deepEqual(f.counts(),[0,0]);for(const h of [{Authorization:'Bearer wrong'},{Authorization:'Bearer '+'é'.repeat(64)},{'X-OCU-Generation':randomUUID()},{Origin:'https://example.test'},{'Sec-Fetch-Site':'same-origin'}])assert.equal((await f.call('status',{},h)).status,401)})
test('single direct plan, replay, expected route change',async t=>{const f=await fixture(t);const p=f.p();assert.equal((await f.call('plan',p)).text,'{"action":"none"}');assert.equal((await f.call('plan',p)).error.code,'replay');f.change();assert.equal((await f.call('plan',f.p())).error.code,'route_changed');assert.deepEqual(f.counts(),[1,0])})
test('tool-call and unknown chunks rejected',async t=>{const f=await fixture(t);f.stream(async function*(){yield{type:'block-start',blockType:'tool-call'}});assert.equal((await f.call('plan',f.p())).error.code,'response_invalid');f.stream(async function*(){yield{type:'unexpected'}});assert.equal((await f.call('plan',f.p())).error.code,'response_invalid')})
test('midstream route drift rejected',async t=>{const f=await fixture(t);f.stream(async function*(){yield{type:'block-start',index:0,blockType:'text'};yield{type:'text-delta',index:0,text:'partial'};f.change();yield{type:'finish',reason:{kind:'stop'}}});assert.equal((await f.call('plan',f.p())).error.code,'route_changed')})
test('ASR exact ready local only, no fallback/download',async t=>{const f=await fixture(t);assert.equal((await f.call('asr',f.a())).text,'synthetic');f.standby();assert.equal((await f.call('asr',f.a())).text,'synthetic');assert.equal((await f.call('asr',{...f.a(),provider_id:'cloud'})).status,400);assert.equal((await f.call('asr',{...f.a(),wav_base64:'YQ=='})).status,400);f.unready();assert.equal((await f.call('asr',f.a())).error.code,'not_ready');assert.deepEqual(f.counts(),[0,2])})
test('cancel before admission tombstones, timeout discards late output',async t=>{const f=await fixture(t,{timeout:30});const p=f.p();await f.call('cancel',{request_id:p.request_id});assert.equal((await f.call('plan',p)).error.code,'replay');f.stream(async function*(){await new Promise(r=>setTimeout(r,80));yield{type:'finish',reason:{kind:'stop'}}});assert.equal((await f.call('plan',f.p())).error.code,'timeout')})
test('cancel active plan and close bridge',async t=>{const f=await fixture(t);let started;const begin=new Promise(r=>started=r);f.stream(async function*(v){started();await new Promise(r=>v.signal.addEventListener('abort',r,{once:true}));yield{type:'finish',reason:{kind:'stop'}}});const p=f.p(),req=f.call('plan',p);await begin;assert.equal((await f.call('cancel',{request_id:p.request_id})).cancelled,true);assert.equal((await req).error.code,'cancelled');await f.bridge.close();await assert.rejects(f.call('status'))})
test('invalid effort, explicit prepared effort mismatch and admission recovery',async t=>{const f=await fixture(t);f.effort('bad:effort');assert.equal((await f.call('status')).capabilities.plan,false);f.effort('high');const p={...f.p(),expected_reasoning_effort:'high'};f.ctx.llm.prepareCall=async config=>({config:{...config,reasoningEffort:'low'},stream:f.ctx.llm.stream});assert.equal((await f.call('plan',p)).error.code,'route_changed');const prev=f.ctx.agentDefaultModel.currentSelection;f.ctx.agentDefaultModel.currentSelection=()=>{throw Error('provider failure')};assert.equal((await f.call('plan',f.p())).error.code,'provider_failed');f.ctx.agentDefaultModel.currentSelection=prev;f.effort(undefined);f.ctx.llm.prepareCall=async config=>({config,stream:f.ctx.llm.stream});assert.equal((await f.call('plan',f.p())).status,200)})
test('bounded unload revokes promptly but retains lock until provider settles',async t=>{const f=await fixture(t,{drainTimeout:30});let started,finish;const begin=new Promise(r=>started=r),end=new Promise(r=>finish=r);f.stream(async function*(){started();await end;yield{type:'finish',reason:{kind:'stop'}}});const req=f.call('plan',f.p()).catch(()=>{});await begin;await f.bridge.close();assert.deepEqual(f.states(),[true,false]);await assert.rejects(f.call('status'));finish();await req;for(let i=0;i<20&&!f.states()[1];i++)await new Promise(r=>setTimeout(r,10));assert.deepEqual(f.states(),[true,true])})
test('real protected Windows ACL fixture, exclusive ownership and cleanup',{skip:process.platform!=='win32'},async t=>{const base=await mkdtemp(join(tmpdir(),'ocu-dsh-qa-'));t.after(()=>rm(base,{recursive:true,force:true}));const d=await createDiscovery({base});t.after(()=>d.close());const record={generation:randomUUID(),token:'synthetic-only'};await d.publish(record);const target=join(base,'OpenComputerUse','dsh-bridge','discovery.json');assert.deepEqual(JSON.parse(await readFile(target,'utf8')),record);await assert.rejects(createDiscovery({base}));await d.revoke(record.generation);await assert.rejects(lstat(target),{code:'ENOENT'});await assert.rejects(createDiscovery({base}));await d.close(record.generation);const next=await createDiscovery({base});await next.close()})

test('publication window cannot admit work before ACL validation returns',async t=>{let record,enter,release;const publishing=new Promise(r=>enter=r),go=new Promise(r=>release=r);let called=0,revoked=false,closed=false;const ctx={agentDefaultModel:{currentSelection:()=>({provider:'fake',model:'test'})},llm:{listProviders:()=>[{id:'fake'}],prepareCall:async()=>{called++;throw Error('must not call')}},get:()=>undefined};const life=new AbortController();const init=createBridge(ctx,{async publish(v){record=v;enter();await go},async revoke(){revoked=true},async close(){closed=true}},{lifetime:life.signal});await publishing;const result=await new Promise((resolve,reject)=>{const r=request({hostname:'127.0.0.1',port:record.port,path:'/v1/plan',method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer '+record.token,'X-OCU-Generation':record.generation}},res=>{res.resume();res.on('end',()=>resolve(res.statusCode))});r.on('error',reject);r.end(JSON.stringify({request_id:randomUUID(),prompt:'test',expected_provider:'fake',expected_model:'test',expected_reasoning_effort:''}))});assert.equal(result,401);assert.equal(called,0);life.abort();release();await assert.rejects(init);assert.equal(revoked,true);assert.equal(closed,true)})

test('generation exhaustion revokes rather than recycling replay IDs',async t=>{
 const f=await fixture(t,{maxUsed:2});const p=f.p()
 assert.equal((await f.call('plan',p)).status,200)
 assert.equal((await f.call('cancel',{request_id:randomUUID()})).status,200)
 assert.equal((await f.call('plan',p)).error.code,'replay')
 assert.equal((await f.call('plan',f.p())).error.code,'generation_exhausted')
 for(let i=0;i<25&&!f.states()[1];i++)await new Promise(r=>setTimeout(r,10))
 assert.deepEqual(f.states(),[true,true]);assert.deepEqual(f.counts(),[1,0])
 await assert.rejects(f.call('status'))
 const next=await fixture(t,{maxUsed:2})
 assert.notEqual(next.record.generation,f.record.generation);assert.notEqual(next.record.token,f.record.token)
 assert.equal((await next.call('plan',p,{'Authorization':'Bearer '+f.record.token,'X-OCU-Generation':f.record.generation})).status,401)
 assert.equal((await next.call('plan',p)).status,200)
})
test('dead exact Windows owner recovered and active owner refused',{skip:process.platform!=='win32'},async t=>{
 const {execFile}=await import('node:child_process');const {promisify}=await import('node:util')
 const base=await mkdtemp(join(tmpdir(),'ocu-dsh-dead-'));t.after(()=>rm(base,{recursive:true,force:true}))
 const code=`import {createDiscovery} from ${JSON.stringify(new URL('../discovery.mjs',import.meta.url).href)};import {randomUUID} from 'node:crypto';const d=await createDiscovery({base:${JSON.stringify(base)}});await d.publish({generation:randomUUID(),pid:process.pid,token:'synthetic-dead'});`
 await promisify(execFile)(process.execPath,['--input-type=module','-e',code])
 const next=await createDiscovery({base});await assert.rejects(createDiscovery({base}));await next.close()
})

test('DSH SenseVoice bridge accepts audio only with automatic language mode',async t=>{
 const f=await fixture(t)
 assert.equal((await f.call('asr',{...f.a(),language:'de'})).status,400)
 assert.deepEqual(f.counts(),[0,0])
 assert.equal((await f.call('asr',f.a())).status,200)
 assert.deepEqual(f.counts(),[0,1])
})


// Synthetic Host doubles reflect the actual installed official alpha.1
// lib/index.js and rc.3 vendor src/index.ts contracts, with strict prepared
// call config and provider-pinned explicit ASR. No vendor account/model loaded.
for(const version of ['0.1.7-alpha.1','0.3.0-rc.3']) test(`official ${version} Host contract: prepared one-shot and local pinned ASR`,async t=>{
 const f=await fixture(t)
 let dispatched=0,preparedCount=0,transcribed=0
 const route=Object.freeze({provider:'fake',model:'test'})
 f.ctx.agentDefaultModel.currentSelection=()=>({...route})
 f.ctx.llm.listProviders=()=>[{id:'fake'}]
 f.ctx.llm.prepareCall=async(config,signal)=>{
  preparedCount++;assert.deepEqual(config,{...route,maxTokens:4096});assert.ok(signal instanceof AbortSignal)
  // rc.3 captures adapter defaults and registration in the prepared call.
  // alpha also resolves adapter defaults; cover both omitted and materialized.
  const resolved=Object.freeze({...config,...version==='0.3.0-rc.3'?{reasoningEffort:'medium'}:{}})
  let used=false
  return Object.freeze({config:resolved,retryPolicy:Object.freeze({}),...version==='0.3.0-rc.3'?{adapterDefaults:Object.freeze({reasoningEffort:true})}:{},
   async *stream(opts){assert.equal(used,false);used=true;dispatched++;assert.ok(Object.isFrozen(opts));assert.equal(opts.provider,resolved.provider);assert.equal(opts.model,resolved.model);assert.equal(opts.maxTokens,resolved.maxTokens);assert.equal(opts.reasoningEffort,resolved.reasoningEffort);assert.equal(opts.signal,signal);assert.equal(opts.sessionId,undefined);assert.deepEqual(opts.tools,[]);assert.deepEqual(opts.messages,[{role:'user',content:[{type:'text',text:'test fixture'}]}]);
    yield {type:'block-start',index:0,blockType:'reasoning'};yield {type:'reasoning-delta',index:0,text:'hidden reasoning'};yield {type:'block-end',index:0,block:{type:'reasoning',text:'hidden reasoning'}};yield {type:'block-start',index:1,blockType:'text'};yield {type:'text-delta',index:1,text:'safe'};yield {type:'block-end',index:1,block:{type:'text',text:'safe'}};yield {type:'usage',usage:{inputTokens:2,outputTokens:1}};yield {type:'finish',reason:{kind:'stop'}}
   }})
 }
 const provider={info:{id:'sensevoice-local',name:'SenseVoiceSmall',location:'host-local',languages:['auto']}}
 const cloud={id:'cloud-fake',location:'cloud',languages:['auto'],preparation:{phase:'ready'}}
 const speech={snapshot:()=>({providers:[{...provider.info,preparation:{phase:'standby'}},cloud],selection:{providerId:'cloud-fake'}}),resolve(req){assert.equal(req.providerId,'sensevoice-local');assert.equal(req.language,'auto');assert.ok(Buffer.isBuffer(req.audio));return {provider,audio:req.audio,language:'auto'}},async transcribe(spec,signal){assert.equal(spec.provider,provider);assert.equal(spec.language,'auto');assert.ok(signal instanceof AbortSignal);transcribed++;return {text:'local speech',audioSeconds:0.1,inferenceSeconds:0.01}}}
 f.ctx.get=key=>key==='speechToText'?speech:undefined
 const status=await f.call('status');assert.deepEqual(status.capabilities,{plan:true,asr:true,asr_ready:true});assert.equal(status.reasoning_effort,'');assert.deepEqual([preparedCount,dispatched,transcribed],[0,0,0]);
 assert.equal((await f.call('plan',f.p())).text,'safe');assert.equal((await f.call('asr',f.a())).text,'local speech');assert.deepEqual([preparedCount,dispatched,transcribed],[1,1,1]);
 const goodResolve=speech.resolve;speech.resolve=req=>({...goodResolve(req),language:'en'});assert.equal((await f.call('asr',f.a())).error.code,'unavailable');assert.equal(transcribed,1)
 f.ctx.get=()=>undefined;assert.deepEqual((await f.call('status')).capabilities,{plan:true,asr:false,asr_ready:false});assert.equal((await f.call('asr',f.a())).error.code,'not_ready');assert.equal(transcribed,1)
})


test('Host loader receives actual startup rejection and fixed safe diagnostic', {skip:process.platform!=='win32'},async()=>{
 const {execFile}=await import('node:child_process');const {promisify}=await import('node:util')
 // Separate child with no LOCALAPPDATA: no real directories or profile touched.
 const code=`import {apply} from ${JSON.stringify(new URL('../index.mjs',import.meta.url).href)};import assert from 'node:assert/strict';let cleanup,logs=[];const ctx={effect(fn){cleanup=fn()},logger:{error(v){logs.push(v)}}};const started=apply(ctx,{enabled:true});assert.ok(started instanceof Promise);await assert.rejects(started,/Host LOCALAPPDATA is missing/);assert.deepEqual(logs,['OCU DSH bridge Host LOCALAPPDATA is missing or not an absolute path; restart Desktop or contact its administrator.']);await cleanup();`
 await promisify(execFile)(process.execPath,['--input-type=module','-e',code],{env:{...process.env,LOCALAPPDATA:''}})
})


test('Host loader startup promise resolves only after synthetic protected discovery, stop removes it', {skip:process.platform!=='win32'},async t=>{
 const {execFile}=await import('node:child_process');const {promisify}=await import('node:util')
 const base=await mkdtemp(join(tmpdir(),'ocu-dsh-loader-'));t.after(()=>rm(base,{recursive:true,force:true}))
 const code=`import {apply} from ${JSON.stringify(new URL('../index.mjs',import.meta.url).href)};import {lstat} from 'node:fs/promises';import {join} from 'node:path';import assert from 'node:assert/strict';let cleanup,logs=[];const ctx={effect(fn){cleanup=fn()},logger:{error(v){logs.push(v)},info(v){logs.push(v)}},agentDefaultModel:{currentSelection(){throw Error('must not call model')}},llm:{prepareCall(){throw Error('must not call model')}},get(){throw Error('must not call voice')}};const target=join(process.env.LOCALAPPDATA,'OpenComputerUse','dsh-bridge','discovery.json');const started=apply(ctx,{enabled:true});assert.ok(started instanceof Promise);await started;assert.ok((await lstat(target)).isFile());assert.deepEqual(logs,['OCU DSH bridge ready; waiting for explicit OCU connection.']);await cleanup();await assert.rejects(lstat(target),{code:'ENOENT'});`
 await promisify(execFile)(process.execPath,['--input-type=module','-e',code],{env:{...process.env,LOCALAPPDATA:base},timeout:60000})
})
