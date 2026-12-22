$ErrorActionPreference='Stop'
$module=Import-Module (Join-Path (Split-Path $PSScriptRoot -Parent) 'ocu-install.psm1') -Force -PassThru
$exports=@($module.ExportedFunctions.Keys)
if($exports.Count-ne 1 -or $exports[0]-cne 'Install-OcuLocal'){throw 'Public install API must be fixed native wrapper only'}
if(Get-Command Invoke-OcuInstall -ErrorAction SilentlyContinue){throw 'Private test seam is publicly available'}
Write-Output 'PASS: public module export only native wrapper'
& $module {param($Fixture) . $Fixture} (Join-Path $PSScriptRoot 'installer.fixture.ps1')