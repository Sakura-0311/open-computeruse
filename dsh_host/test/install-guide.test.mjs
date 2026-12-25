import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'

const code=readFileSync(new URL('../client.js',import.meta.url),'utf8')
function fixture(version='0.1.7-alpha.1') {
  const declaredSlot=version==='0.3.0-rc.3'?'plugins.tab':'settings.plugins.tab'
  const subscriptions=[]
  let spec,registration,component,language='en',dictionary,clipboard=[],states=[],cursor=0
  const React={createElement:(tag,props,...children)=>({tag,props:props??{},children}),
    useState:initial=>{const i=cursor++;if(!(i in states))states[i]=initial;return[states[i],value=>{states[i]=value}]}}
  const context={window:{__ModuleLoader__:{load:function(value){spec=value}}},navigator:{clipboard:{writeText:async s=>{clipboard.push(s)}}}}
  runInNewContext(code,context)
  assert.equal(spec.id,'dsh-sidekick')
  const face=spec.factory(name=>{assert.equal(name,'react');return React})
  assert.deepEqual([...face.inject],['slots','locale'])
  face.apply({effect:fn=>fn(),locale:{register:(ns,d)=>{dictionary=d},bind:()=>key=>dictionary[language][key]},
    slots:{inject:(name,fn)=>{subscriptions.push(name);if(name===declaredSlot)fn()},register:(spec,fn)=>{assert.equal(spec.name,declaredSlot);assert.equal(registration,undefined);registration=spec;component=fn}}})
  assert.deepEqual(subscriptions,['settings.plugins.tab','plugins.tab'])
  assert.equal(registration.name,declaredSlot)
  assert.equal(registration.id,'dsh-sidekick-install-guide')
  const render=()=>{cursor=0;return component({t:key=>dictionary[language][key]})}
  return { registration,render,clipboard,dictionary,lang:l=>{language=l},denied:()=>{context.navigator.clipboard.writeText=async()=>{throw Error('denied')}} }
}
function traverse(node,predicate) {
  if(!node||typeof node!=='object')return null
  if(predicate(node))return node
  for(const child of node.children??[]) {const found=traverse(child,predicate);if(found)return found}
  return null
}
function copyText(node) {
  if(typeof node==='string')return node
  return node && typeof node==='object'?(node.children??[]).map(copyText).join(' '):''
}
for(const version of ['0.1.7-alpha.1','0.3.0-rc.3']) test(`official ${version} factory mounts a guidance-only Plugins tab with nine-language render`,()=>{
  const f=fixture(version);let tree=f.render()
  assert.equal(f.registration.label(),'dsh-Sidekick setup')
  assert.match(copyText(tree),/does not install OpenComputerUse automatically/)
  assert.match(copyText(tree),/checks common installation locations/)
  assert.match(copyText(tree),/stops without overwriting/)
  const field=traverse(tree,n=>n.tag==='input');assert.equal(field.props.readOnly,true)
  assert.equal(field.props.value,'.\\Install-OCU.cmd')
  assert.equal(f.clipboard.length,0,'no browser operation before user click')
  f.lang('zh');tree=f.render()
  assert.equal(f.registration.label(),'dsh-Sidekick 安装指引')
  assert.match(copyText(tree),/明确确认/)
  assert.match(copyText(tree),/本页不读取本机安装/)
  assert.equal(Object.keys(f.dictionary).length,9)
  for(const [language,dict] of Object.entries(f.dictionary)) {
    assert.deepEqual(Object.keys(dict).sort(),Object.keys(f.dictionary.en).sort(),language)
    const select=traverse(f.render(),n=>n.tag==='select')
    select.props.onChange({currentTarget:{value:language}})
    const tree=f.render()
    assert.match(copyText(tree),new RegExp(dict.title.replace(/[.*+?^{}$()|[\]\\]/g,'\\$&')))
    assert.ok(copyText(tree).includes(dict.features),language)
    assert.ok(copyText(tree).includes('Install-OCU.cmd'),language)
    const link=traverse(tree,n=>n.tag==='a')
    assert.equal(link.props.href,'https://github.com/Sakura-0311/open-computeruse')
    assert.equal(link.props.rel,'noopener noreferrer')
  }
})
test('copy is explicitly user triggered; fallback is selectable manual text, never installs',async()=>{
  const f=fixture();await traverse(f.render(),n=>n.tag==='button').props.onClick()
  assert.deepEqual(f.clipboard,['.\\Install-OCU.cmd'])
  assert.match(copyText(f.render()),/Nothing has been installed/)
  f.denied();await traverse(f.render(),n=>n.tag==='button').props.onClick()
  assert.match(copyText(f.render()),/manually/)
  assert.equal(f.clipboard.length,1)
})
test('package declares official Web client entry and no hidden auto-install path',()=>{
  const pkg=JSON.parse(readFileSync(new URL('../package.json',import.meta.url),'utf8'))
  assert.equal(pkg.name,'dsh-sidekick')
  assert.equal(pkg.exports['./client'],'./client.js')
  assert.ok(pkg.files.includes('client.js'))
  assert.equal(pkg.dsh.client.platform,'web')
  assert.deepEqual(pkg.dsh.client.inject,['@deepseek-ai/dsh-client-locale','@deepseek-ai/dsh-client-ui-renderer','@deepseek-ai/dsh-client-ui-settings'])
  const exact='0.1.7-alpha.1 || 0.3.0-rc.3 || 0.3.1 || 0.3.2'
  const peerExact='0.1.5-rc.1 || 0.1.6-alpha.2 || 0.1.7-alpha.1 || 0.3.0-rc.3 || 0.3.1 || 0.3.2'
  assert.equal(pkg.engines.dsh,exact)
  for(const range of Object.values(pkg.peerDependencies)) assert.equal(range,peerExact)
  assert.ok(!pkg.dsh.client.inject.includes('@deepseek-ai/dsh-client-ui-settings-plugins'))
  const bundle=readFileSync(new URL('../cordis.patch.yml',import.meta.url),'utf8')
  assert.match(bundle,/disabled:\s*true/)
  assert.doesNotMatch(code,/\bfetch\s*\(|\bctx\.remote\b|\bXMLHttpRequest\b|\bchild_process\b|\bwindow\.open\b|\beval\s*\(/)
})
