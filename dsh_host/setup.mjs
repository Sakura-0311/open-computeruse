#!/usr/bin/env node
import { spawnSync } from 'node:child_process'
import { join, isAbsolute } from 'node:path'
import { fileURLToPath } from 'node:url'
const args = process.argv.slice(2)
const locales = new Set(['zh-CN','zh-TW','en-US','ja-JP','ko-KR','fr-FR','de-DE','it-IT','ru-RU'])
if (args.length === 1 && args[0] === '--help') {
  process.stdout.write('dsh-sidekick-setup [--locale zh-CN|zh-TW|en-US|ja-JP|ko-KR|fr-FR|de-DE|it-IT|ru-RU]\nOptional local OCU setup; Windows native user confirmation is required.\n')
  process.exit(0)
}
if (args.length !== 0 && (args.length !== 2 || args[0] !== '--locale' || !locales.has(args[1]))) {
  process.stderr.write('Unsupported arguments. Use --help.\n')
  process.exit(2)
}
if (process.platform !== 'win32' || !process.env.SystemRoot || !isAbsolute(process.env.SystemRoot)) {
  process.stderr.write('Windows is required.\n')
  process.exit(1)
}
const ps = join(process.env.SystemRoot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
const script = fileURLToPath(new URL('./install-ocu.ps1', import.meta.url))
// Invoke only the fixed packaged script, passing path/locale as data. The
// call operator still honors the effective Windows PowerShell policy.
const command = "$ErrorActionPreference='Stop'; try { if ($env:OCU_DSH_INSTALL_LOCALE) { & $env:OCU_DSH_INSTALL_SCRIPT -Locale $env:OCU_DSH_INSTALL_LOCALE } else { & $env:OCU_DSH_INSTALL_SCRIPT }; if ($null -eq $LASTEXITCODE) { exit 1 }; exit $LASTEXITCODE } catch [System.Management.Automation.PSSecurityException] { [Console]::Error.WriteLine('PowerShell policy blocked the trusted OCU script. No policy changed. Contact your administrator or install from the official ZIP manually.'); exit 3 } catch { [Console]::Error.WriteLine('OCU setup could not start.'); exit 1 }"
const result = spawnSync(ps, ['-NoProfile','-Command',command], { env:{...process.env,PSModulePath:join(process.env.SystemRoot,'System32','WindowsPowerShell','v1.0','Modules'),OCU_DSH_INSTALL_SCRIPT:script,OCU_DSH_INSTALL_LOCALE:args[1]??''},shell:false, stdio:'inherit', windowsHide:false })
if (result.error) process.stderr.write('Local OCU setup could not start.\n')
process.exit(result.status ?? 1)
