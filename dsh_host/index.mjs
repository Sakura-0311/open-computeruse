import { createBridge } from './bridge.mjs'
import { createDiscovery } from './discovery.mjs'
export const name = 'dsh-sidekick'
export const inject = ['llm', 'agentDefaultModel']
// All diagnostics are fixed messages: never forward provider errors, paths,
// ACL command output or secrets into the Host logs or plugin status.
const messages=Object.freeze({
  ocu_host_platform:'Windows Host required.',
  ocu_host_localappdata:'Host LOCALAPPDATA is missing or not an absolute path; restart Desktop or contact its administrator.',
  ocu_host_systemroot:'Host SystemRoot is missing or not an absolute path; restart Desktop or contact its administrator.',
  ocu_acl_script_missing:'Trusted ACL helper is unavailable to native Windows PowerShell. Reinstall the official plugin package.',
  ocu_powershell_policy:'Blocked by Windows PowerShell execution policy. No policy changed; consult your administrator and use a trusted signed/local package permitted by policy.',
  ocu_powershell_start:'Windows PowerShell could not start; contact your administrator.',
  ocu_powershell_timeout:'Windows PowerShell ACL helper did not finish in time.',
  ocu_acl_directory:'Could not create or verify the protected bridge directory. No permissions were relaxed.',
  ocu_acl_claim:'Could not claim the protected bridge owner lock. Another Host may own it or stale metadata may need documented recovery.',
  ocu_acl_file:'Could not verify a protected bridge file. No permissions were relaxed.',
})
function startupError(error) {
  const key=typeof error?.code==='string'&&Object.hasOwn(messages,error.code)?error.code:null
  return new Error('OCU DSH bridge '+(key?messages[key]:'could not start; see local setup guidance.'))
}
// Explicit local profile configuration only. No model or speech service is
// called on startup, and the bridge never starts when enabled is omitted.
export function apply(ctx, config = {}) {
  if (config?.enabled === false) {ctx.logger?.warn('OCU DSH bridge disabled by explicit config.');return}
  if (config?.enabled !== true) throw new Error('OCU DSH bridge configuration missing explicit enabled=true; remains disabled.')
  let bridge
  let stopped = false
  let starting=Promise.resolve()
  const lifetime=new AbortController()
  // Register the lifetime before starting asynchronous work. Cordis awaits the
  // returned startup promise, so the component cannot appear running when
  // discovery has failed. A stop cancels admission synchronously.
  ctx.effect(() => async () => {
    stopped = true
    lifetime.abort()
    bridge?.stop()
    await starting.catch(() => {})
    await bridge?.close()
  }, 'open-computeruse: bridge lifetime')
  starting = (async () => {
    let discovery
    try {
      lifetime.signal.throwIfAborted()
      discovery = await createDiscovery()
      if (stopped) { await discovery.close(); return }
      bridge = await createBridge(ctx, discovery, {lifetime:lifetime.signal})
      if (stopped) { await bridge.close();return }
      ctx.logger?.info('OCU DSH bridge ready; waiting for explicit OCU connection.')
    } catch (error) {
      if(bridge){try{bridge.stop();await bridge.close()}catch{}}
      else if(discovery){try{await discovery.close()}catch{}}
      if(stopped)return
      const safe=startupError(error)
      ctx.logger?.error(safe.message)
      throw safe
    }
  })()
  // Return the original rejection to Cordis. Mark it handled for callers that
  // dispose or ignore the promise, without turning failure into success.
  void starting.catch(()=>{})
  return starting
}
