import { lstat, open, readFile, rename, unlink } from 'node:fs/promises'
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { randomUUID } from 'node:crypto'
import { join, isAbsolute } from 'node:path'
import { fileURLToPath } from 'node:url'
const exec=promisify(execFile)
const aclScript=fileURLToPath(new URL('./acl.ps1',import.meta.url))
// Only fixed allowlisted reasons cross the DSH plugin diagnostic boundary.
function fault(code){const e=new Error(code);e.code=code;return e}
async function acl(path,mode,args=[]) {
  if(process.platform!=='win32')throw fault('ocu_host_platform')
  const systemRoot=process.env.SystemRoot
  if(!systemRoot||!isAbsolute(systemRoot))throw fault('ocu_host_systemroot')
  // Node package resolution may expose a virtual path; WinPS must see the
  // actual trusted packaged helper on disk. Never fall back to another script.
  try{if(!(await lstat(aclScript)).isFile())throw Error()}catch{throw fault('ocu_acl_script_missing')}
  // Fixed command with literal environment data; never interpolate a path or
  // disable the effective Windows PowerShell policy (including enterprise GPO).
  const command="$ErrorActionPreference='Stop'; try { if ($env:OCU_DSH_ACL_MODE -eq 'claim') { & $env:OCU_DSH_ACL_SCRIPT -Target $env:OCU_DSH_ACL_TARGET -Mode claim -OwnerPid ([int]$env:OCU_DSH_ACL_PID) -Instance $env:OCU_DSH_ACL_INSTANCE } else { & $env:OCU_DSH_ACL_SCRIPT -Target $env:OCU_DSH_ACL_TARGET -Mode $env:OCU_DSH_ACL_MODE }; exit 0 } catch [System.Management.Automation.PSSecurityException] { exit 3 } catch { exit 1 }"
  try {
    return await exec(join(systemRoot,'System32','WindowsPowerShell','v1.0','powershell.exe'),['-NoProfile','-NonInteractive','-Command',command],{env:{...process.env,PSModulePath:join(systemRoot,'System32','WindowsPowerShell','v1.0','Modules'),OCU_DSH_ACL_SCRIPT:aclScript,OCU_DSH_ACL_TARGET:path,OCU_DSH_ACL_MODE:mode,OCU_DSH_ACL_PID:args[1]??'',OCU_DSH_ACL_INSTANCE:args[3]??''},windowsHide:true,timeout:15000,maxBuffer:8192})
  } catch(e) {
    if(e.code===3)throw fault('ocu_powershell_policy')
    if(e.code==='ENOENT'||e.code==='EACCES'||e.code==='EPERM')throw fault('ocu_powershell_start')
    if(e.killed||e.signal)throw fault('ocu_powershell_timeout')
    throw fault(mode==='directory'?'ocu_acl_directory':mode==='claim'?'ocu_acl_claim':'ocu_acl_file')
  }
}
export async function createDiscovery(options={}) {
  // options only used by isolated synthetic tests; Host entry cannot accept
  // path overrides from config or IPC.
  const base=options.base??process.env.LOCALAPPDATA
  if(process.platform!=='win32')throw fault('ocu_host_platform')
  if(!base||!isAbsolute(base))throw fault('ocu_host_localappdata')
  const dir=join(base,'OpenComputerUse','dsh-bridge')
  await acl(dir,'directory')
  const file=join(dir,'discovery.json'), lock=join(dir,'owner.lock')
  // Claim serializes ownership checks across concurrent Host processes. Only
  // a provably dead owner is recoverable; malformed/legacy ambiguous metadata
  // require manual recovery rather than guessing based on age.
  const instance=randomUUID()
  const claimed=await acl(lock,'claim',['-OwnerPid',String(process.pid),'-Instance',instance])
  let owner
  try{owner=JSON.parse(claimed.stdout)}catch{throw fault('ocu_acl_claim')}
  if(!owner||owner.instance!==instance||owner.pid!==process.pid)throw fault('ocu_acl_claim')
  let published,closed=false,revoking
  async function publish(record) {
    if(closed||published)throw new Error('closed')
    const tmp=join(dir,'discovery-'+randomUUID()+'.tmp')
    await acl(tmp,'newfile')
    try {
      // Atomic publish only inside verified protected directory.
      const h=await open(tmp,'r+')
      try {await h.writeFile(JSON.stringify(record),'utf8');await h.sync()}finally{await h.close()}
      await acl(tmp,'checkfile')
      // no preexisting record, including unreadable/reparse points
      try {await lstat(file);throw new Error('existing discovery')}catch(e){if(e.code!=='ENOENT')throw e}
      await rename(tmp,file)
      published=record.generation
      await acl(file,'checkfile')
    }catch(e){await unlink(tmp).catch(()=>{});throw e}
  }
  async function revoke(generation) {
    if(!published||generation&&generation!==published)return
    if(!revoking)revoking=(async()=>{
      await acl(file,'checkfile')
      const info=await lstat(file);if(info.nlink!==1)throw new Error('Unsafe discovery link')
      const v=JSON.parse(await readFile(file,'utf8'))
      if(v.generation!==published)throw new Error('Discovery generation changed')
      await unlink(file)
    })()
    await revoking
  }
  async function close(generation) {
    if(closed)return;closed=true
    if(published&&generation&&generation!==published)throw new Error('Discovery generation changed')
    await revoke(generation)
    await acl(lock,'checkfile')
    const info=await lstat(lock);if(info.nlink!==1)throw new Error('Unsafe lock link')
    const value=JSON.parse(await readFile(lock,'utf8'))
    if(value.instance!==owner.instance||value.pid!==owner.pid)throw new Error('Lock owner changed')
    await unlink(lock)
  }
  return {publish,revoke,close}
}
