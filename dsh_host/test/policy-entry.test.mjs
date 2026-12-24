import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync,mkdtempSync,writeFileSync,rmSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {spawnSync} from 'node:child_process'

const setup=readFileSync(new URL('../setup.mjs',import.meta.url),'utf8')
const discovery=readFileSync(new URL('../discovery.mjs',import.meta.url),'utf8')
const cmd=readFileSync(new URL('../Install-OCU.cmd',import.meta.url),'utf8')
const install=readFileSync(new URL('../install-ocu.ps1',import.meta.url),'utf8')
const extract=source=>source.match(/const command\s*=\s*"([^"\n]+)"/)?.[1]
const setupCommand=extract(setup), aclCommand=extract(discovery)
const cmdCommand=cmd.match(/-Command "([^"\r\n]+)"/)?.[1]

test('all entrypoints preserve policy and classify policy denial',()=>{
  for(const command of [setupCommand,aclCommand,cmdCommand]){
    assert.ok(command)
    assert.match(command,/catch \[System\.Management\.Automation\.PSSecurityException\]/)
    assert.match(command,/exit 3/)
    assert.doesNotMatch(command,/Set-ExecutionPolicy|ExecutionPolicy\s+Bypass|Invoke-Expression/i)
  }
  assert.match(setupCommand,/exit \$LASTEXITCODE/)
  assert.match(cmdCommand,/exit \$LASTEXITCODE/)
  assert.match(install,/exit \$result/)
})

test('restricted child policy denies synthetic script without executing it', {skip:process.platform!=='win32'},t=>{
  const ps=join(process.env.SystemRoot,'System32','WindowsPowerShell','v1.0','powershell.exe')
  // Explicitly more restrictive in a child process only; leave machine/user/GPO untouched.
  const args=['-NoProfile','-NonInteractive','-ExecutionPolicy','Restricted','-Command']
  const isolatedEnv={...process.env,PSModulePath:join(process.env.SystemRoot,'System32','WindowsPowerShell','v1.0','Modules')}
  const mode=spawnSync(ps,[...args,'Get-ExecutionPolicy'],{env:isolatedEnv,encoding:'utf8',timeout:10000})
  assert.equal(mode.status,0)
  if(mode.stdout.trim()!=='Restricted'){t.skip('An overriding organization policy is respected');return}
  const dir=mkdtempSync(join(tmpdir(),'ocu-dsh-policy-'))
  try{
    const file=join(dir,"fixture's script.ps1")
    writeFileSync(file,"[Console]::WriteLine('FIXTURE_EXECUTED'); exit 0\n")
    const env={...isolatedEnv,OCU_DSH_INSTALL_SCRIPT:file,OCU_DSH_INSTALL_LOCALE:'',OCU_DSH_ACL_SCRIPT:file,OCU_DSH_ACL_TARGET:dir,OCU_DSH_ACL_MODE:'checkfile',OCU_DSH_ACL_PID:'',OCU_DSH_ACL_INSTANCE:''}
    for(const command of [setupCommand,cmdCommand,aclCommand]){
      const result=spawnSync(ps,[...args,command],{env,encoding:'utf8',timeout:10000})
      assert.equal(result.status,3,`policy denial must be exit 3: ${result.stderr}`)
      assert.doesNotMatch(result.stdout,/FIXTURE_EXECUTED/)
    }
  }finally{rmSync(dir,{recursive:true,force:true})}
})


test('setup entry commands preserve permitted script exit codes', {skip:process.platform!=='win32'},t=>{
  const ps=join(process.env.SystemRoot,'System32','WindowsPowerShell','v1.0','powershell.exe')
  const args=['-NoProfile','-NonInteractive','-Command']
  const baseEnv={...process.env,PSModulePath:join(process.env.SystemRoot,'System32','WindowsPowerShell','v1.0','Modules')}
  const mode=spawnSync(ps,[...args,'Get-ExecutionPolicy'],{env:baseEnv,encoding:'utf8',timeout:10000})
  if(mode.status!==0||!['RemoteSigned','Unrestricted','Bypass'].includes(mode.stdout.trim())){t.skip('Effective policy does not permit unsigned local synthetic script');return}
  const dir=mkdtempSync(join(tmpdir(),'ocu-dsh-result-'))
  try{
    const file=join(dir,"fixed fixture's script.ps1")
    for(const exitCode of [0,1,2]){
      writeFileSync(file,`exit ${exitCode}\n`)
      const env={...baseEnv,OCU_DSH_INSTALL_SCRIPT:file,OCU_DSH_INSTALL_LOCALE:''}
      for(const command of [setupCommand,cmdCommand]){
        const result=spawnSync(ps,[...args,command],{env,encoding:'utf8',timeout:10000})
        assert.equal(result.status,exitCode,result.stderr)
      }
    }
  }finally{rmSync(dir,{recursive:true,force:true})}
})
