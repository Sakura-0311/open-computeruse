param([ValidateSet('zh-CN','zh-TW','en-US','ja-JP','ko-KR','fr-FR','de-DE','it-IT','ru-RU')][string]$Locale)
$ErrorActionPreference='Stop'
Import-Module (Join-Path $PSScriptRoot 'ocu-install.psm1') -Force
if($Locale){$result=Install-OcuLocal -Locale $Locale}else{$result=Install-OcuLocal}
if($result -isnot [int] -or $result -notin @(0,1,2)){exit 1}
exit $result