$ErrorActionPreference = 'Stop'
$root = Join-Path $PSScriptRoot '..'
$td = Join-Path ([IO.Path]::GetTempPath()) ('ocu-tab-draft-'+[Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $td | Out-Null
$framework = Join-Path $env:SystemRoot 'Microsoft.NET/Framework64/v4.0.30319'
$csc = Join-Path $framework 'csc.exe'
$wpf = Join-Path $framework 'WPF'
$refs = @('WindowsBase','PresentationCore','PresentationFramework') | ForEach-Object { "/reference:$wpf/$_.dll" }
$refs += @('System.Xaml','System.Drawing','System.Windows.Forms','System.IO.Compression.FileSystem','System.IO.Compression','System.Security','System.Net.Http','System.Web.Extensions') | ForEach-Object { "/reference:$framework/$_.dll" }
$sources = Get-ChildItem -LiteralPath (Join-Path $root 'desktop') -Filter '*.cs' | ForEach-Object FullName
$output = Join-Path $td 'TabSiteDraftTests.dll'
try {
  & $csc /nologo /target:library /platform:x64 /langversion:5 /codepage:65001 "/out:$output" @refs @sources (Join-Path $PSScriptRoot 'fixtures/tab_site_draft_fixture.cs')
  if ($LASTEXITCODE) { throw 'WPF sources and fixture failed to compile' }
  $a = [Reflection.Assembly]::Load([IO.File]::ReadAllBytes($output))
  $a.GetType('OpenComputerUseDesktop.TabSiteDraftFixture').GetMethod('Run').Invoke($null,@())
} finally {
  if ([IO.File]::Exists($output)) { Remove-Item -LiteralPath $output }
  Remove-Item -LiteralPath $td
}
