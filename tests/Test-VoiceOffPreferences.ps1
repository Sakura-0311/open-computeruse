$ErrorActionPreference='Stop'
Set-Location -LiteralPath (Join-Path $PSScriptRoot '..')
$td=Join-Path ([IO.Path]::GetTempPath()) ('ocu-voice-prefs-'+[Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $td | Out-Null
$env:GEMINI_MCP_STATE_DIR=Join-Path $td 'state'
$framework = Join-Path $env:SystemRoot 'Microsoft.NET/Framework64/v4.0.30319'
$csc = Join-Path $framework 'csc.exe'
$wpf = Join-Path $framework 'WPF'
$refs=@('WindowsBase','PresentationCore','PresentationFramework') | % {"/reference:$wpf/$_.dll"}
$refs+=@('System.Xaml','System.Drawing','System.Windows.Forms','System.IO.Compression.FileSystem','System.IO.Compression','System.Security','System.Net.Http','System.Web.Extensions') | % {"/reference:$framework/$_.dll"}
$sources=Get-ChildItem desktop/*.cs | % FullName
$resources=Get-ChildItem desktop/locales/*.json | % { "/resource:$($_.FullName),OpenComputerUseDesktop.locales.$($_.Name)" }
$output=Join-Path $td 'VoiceOffTests.dll'
try {
 & $csc /nologo /target:library /platform:x64 /langversion:5 /codepage:65001 "/out:$output" @refs @sources @resources (Resolve-Path -LiteralPath 'tests/fixtures/voice_off_preferences_fixture.cs').Path
 if($LASTEXITCODE){throw 'Desktop and fixture compile failed'}
 $a=[Reflection.Assembly]::Load([IO.File]::ReadAllBytes($output))
 $a.GetType('OpenComputerUseDesktop.VoiceOffPreferencesFixture').GetMethod('Run').Invoke($null,@())
} finally {
 $resolved=(Resolve-Path -LiteralPath $td).Path
 if($resolved -eq $td -and [IO.Path]::GetFileName($td).StartsWith('ocu-voice-prefs-')){ Remove-Item -LiteralPath $td -Recurse -Force }
}
$locales=@(Get-ChildItem desktop/locales/*.json)
if($locales.Count -ne 9){throw 'Expected all nine locales'}
foreach($locale in $locales){
 $content=Get-Content -Encoding UTF8 -Raw -LiteralPath $locale.FullName | ConvertFrom-Json
 foreach($key in @('bar.voice_save_not_revoked','sidekick.voice_lang_label')){
  if([string]::IsNullOrWhiteSpace($content.$key)){throw ('Missing '+$key+' in '+$locale.Name)}
 }
}
Write-Output 'PASS: 9 locale voice settings/failure keys'
