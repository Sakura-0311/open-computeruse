param([Parameter(Mandatory=$true)][string]$FixtureExe)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$base=Join-Path ([IO.Path]::GetTempPath()) ('ocu-installer-qa-'+[guid]::NewGuid().ToString('N'))
[IO.Directory]::CreateDirectory($base)|Out-Null
$fixtures=Join-Path $base 'fixtures';[IO.Directory]::CreateDirectory($fixtures)|Out-Null
$exe=$FixtureExe
$asset=Get-OcuAsset 'en-US';$stem=[IO.Path]::GetFileNameWithoutExtension($asset)
$script:passed=0
function Check($value,[string]$msg){if(!$value){throw "FAIL: $msg"};$script:passed++;Write-Output "PASS: $msg"}
function Throws([scriptblock]$Run,[string]$Expected){try{& $Run|Out-Null;return $false}catch{return $_.Exception.Message -eq $Expected}}
function Make-Zip([string]$File,[string]$Mode='valid'){
 $z=[IO.Compression.ZipFile]::Open($File,[IO.Compression.ZipArchiveMode]::Create)
 try{
  if($Mode-eq 'badversion'){$e=$z.CreateEntry("$stem/opencomputeruse.exe");$s=$e.Open();$s.WriteByte(0);$s.Dispose()}
  else{[IO.Compression.ZipFileExtensions]::CreateEntryFromFile($z,$exe,"$stem/opencomputeruse.exe")|Out-Null}
  switch($Mode){
   'traversal'{$z.CreateEntry("$stem/../escape.txt")|Out-Null}
   'ads'{$z.CreateEntry("$stem/evil.txt:stream")|Out-Null}
   'case'{$z.CreateEntry("$stem/Foo/a")|Out-Null;$z.CreateEntry("$stem/foo/b")|Out-Null}
   'duplicate'{$z.CreateEntry("$stem/opencomputeruse.exe")|Out-Null}
   'symlink'{$e=$z.CreateEntry("$stem/link");$e.ExternalAttributes=-1610612736}
   'reserved'{$z.CreateEntry("$stem/CON.txt")|Out-Null}
  }
 }finally{$z.Dispose()}
}
function Prepare-Fixture([string]$Mode,[bool]$BadHash=$false){
 $zip=Join-Path $fixtures $asset;if(Test-Path -LiteralPath $zip){Remove-Item -LiteralPath $zip}
 Make-Zip $zip $Mode
 $hash=(Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
 [IO.File]::WriteAllText((Join-Path $fixtures 'SHA256SUMS.txt'),"$hash  $asset`n")
 if($BadHash){$hash='0'*64}
 [IO.File]::WriteAllText((Join-Path $fixtures ($asset+'.sha256')),"$hash  $asset`n")
}
try{
 foreach($result in @('launched','already_installed','cancelled','launch_failed','network_error','checksum_invalid','version_invalid','unexpected')){
  $expected=if($result-in @('launched','already_installed')){0}elseif($result-eq 'cancelled'){2}else{1}
  Check ((Get-InstallExitCode $result)-eq $expected) "public result exit mapping: $result"
 }
 Check ((Test-FixedLocalPath $base) -and !(Test-FixedLocalPath '\\server\share\target')) 'fixed local drive only, UNC rejected without traversal'
 Check ((Get-OcuAsset 'zh-TW')-ceq 'Open-Computer-Use-v4.6.2-win64-zh-TW.zip') 'exact localized asset'
 Check (Throws {Get-OcuAsset '../evil'} 'invalid_locale') 'locale whitelist'
 foreach($locale in $script:Locales){
  $name=Get-OcuAsset $locale
  Assert-OfficialAsset $name
  Assert-OfficialAsset ($name+'.sha256')
  Check $true "official download whitelist: $locale"
 }
 Assert-OfficialAsset 'SHA256SUMS.txt'
 Check $true 'official release manifest allowed'
 foreach($bad in @('Open-Computer-Use-v3.8.0-win64-en-US.zip','Open-Computer-Use-v3.9.0-win64-en-US.zip','Open-Computer-Use-v4.0.0-win64-en-US.zip','Open-Computer-Use-v4.1.0-win64-en-US.zip','Open-Computer-Use-v4.1.1-win64-en-US.zip','Open-Computer-Use-v4.2.0-win64-en-US.zip','Open-Computer-Use-v4.2.1-win64-en-US.zip','Open-Computer-Use-v4.3.0-win64-en-US.zip','Open-Computer-Use-v4.4.0-win64-en-US.zip','Open-Computer-Use-v4.6.0-win64-en-US.zip','Open-Computer-Use-v4.6.2-win64-xx-XX.zip','Open-Computer-Use-v4.6.2-win64-en-US.zip.exe','../SHA256SUMS.txt','sha256sums.txt',($asset+[char]10))){
  Check (Throws {Get-OfficialAsset $bad 'unused' 1} 'unsafe_redirect') 'download rejects non-allowlisted asset before network'
 }
 Assert-ReleaseUri ([uri]("https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.2/$asset")) $true $asset
 Assert-ReleaseUri ([uri]'https://release-assets.githubusercontent.com/github-production-release-asset-2e65be/123/abc?sig=secret') $false $asset
 Check (Throws {Assert-ReleaseUri ([uri]'https://evil.test/a') $false $asset} 'unsafe_redirect') 'off-host redirect denied'
 Check (Throws {Assert-ReleaseUri ([uri]'https://user@release-assets.githubusercontent.com/github-production-release-asset-2e65be/123/abc') $false $asset} 'unsafe_redirect') 'userinfo redirect denied'
 Check (Throws {Assert-ReleaseUri ([uri]'https://release-assets.githubusercontent.com:444/github-production-release-asset-2e65be/123/abc') $false $asset} 'unsafe_redirect') 'nonstandard port denied'
 Check (Throws {Assert-ReleaseUri ([uri]'https://release-assets.githubusercontent.com/other-path') $false $asset} 'unsafe_redirect') 'wrong CDN path denied'
 $script:fetches=0;$script:launches=0
 $fetch={param($a,$p,$limit)$script:fetches++;[IO.File]::Copy((Join-Path $fixtures $a),$p,$false)}
 $launch={param($e,$d)$script:launches++;if(!(Test-Path -LiteralPath $e -PathType Leaf)){throw 'missing'}}
 $no={param($step,$target,$a)return $false}
 $yes={param($step,$target,$a)return $true}
 $stopBeforeLaunch={param($step,$target,$a)return $step-eq 'download'}
 $notInstalled={param($b)return $false}
 Check ((Invoke-OcuInstall 'en-US' $base $no $launch $fetch $notInstalled)-eq 'cancelled' -and $script:fetches-eq 0 -and $script:launches-eq 0) 'initial cancel no network or launch'
 Check ((Invoke-OcuInstall 'en-US' $base $yes $launch $fetch {param($b)return $true})-eq 'already_installed' -and $script:fetches-eq 0) 'existing installed blocks'
 Check ((Test-OcuInstalled $base)-eq $false) 'no existing synthetic app'
 $existing=Join-Path $base 'Open-Computer-Use-existing';[IO.Directory]::CreateDirectory($existing)|Out-Null;Copy-Item -LiteralPath $exe -Destination (Join-Path $existing 'opencomputeruse.exe')
 Check (Test-OcuInstalled $base) 'existing executable detected'
 Remove-Item -LiteralPath (Join-Path $existing 'opencomputeruse.exe');[IO.Directory]::Delete($existing)
 $unpublished={param($a,$p,$l)throw [InvalidOperationException]::new('not_published')}
 Check (Throws {Invoke-OcuInstall 'en-US' $base $yes $launch $unpublished $notInstalled} 'not_published') 'unpublished fails without launch'
 Prepare-Fixture 'valid' $true
 Check (Throws {Invoke-OcuInstall 'en-US' $base $yes $launch $fetch $notInstalled} 'checksum_invalid') 'checksum disagreement refused'
 Prepare-Fixture 'valid'
 $wrong=('0'*64)+'  '+$asset+"`n";[IO.File]::WriteAllText((Join-Path $fixtures 'SHA256SUMS.txt'),$wrong);[IO.File]::WriteAllText((Join-Path $fixtures ($asset+'.sha256')),$wrong)
 Check (Throws {Invoke-OcuInstall 'en-US' $base $yes $launch $fetch $notInstalled} 'checksum_invalid') 'matching published hashes but actual ZIP mismatch refused'
 Prepare-Fixture 'valid'
 Check ((Invoke-OcuInstall 'en-US' $base $stopBeforeLaunch $launch $fetch $notInstalled)-eq 'cancelled' -and !(Test-Path -LiteralPath (Join-Path $base $stem)) -and $script:launches-eq 0) 'cancel verified install before commit'
 foreach($mode in @('traversal','ads','case','duplicate','symlink','reserved')){
  Prepare-Fixture $mode
  Check (Throws {Invoke-OcuInstall 'en-US' $base $yes $launch $fetch $notInstalled} 'unsafe_zip') "unsafe ZIP $mode refused"
 }
 Prepare-Fixture 'badversion'
 Check (Throws {Invoke-OcuInstall 'en-US' $base $yes $launch $fetch $notInstalled} 'version_invalid') 'wrong executable version refused'
 Prepare-Fixture 'valid'
 Check ((Invoke-OcuInstall 'en-US' $base $yes $launch $fetch $notInstalled)-eq 'launched' -and $script:launches-eq 1) 'verified ZIP committed and mock launch'
 Check ((Invoke-OcuInstall 'en-US' $base $yes $launch $fetch $notInstalled)-eq 'already_installed' -and $script:launches-eq 1) 'no overwrite of committed target'
 $secondBase=Join-Path $base 'failed-launch';[IO.Directory]::CreateDirectory($secondBase)|Out-Null
 $badLaunch={param($exe,$dir)throw 'fixture process launch failed'}
 Check ((Invoke-OcuInstall 'en-US' $secondBase $yes $badLaunch $fetch $notInstalled)-eq 'launch_failed') 'launch failure reports a committed installation'
 Check ((Test-Path -LiteralPath (Join-Path $secondBase "$stem\opencomputeruse.exe")) -and (Invoke-OcuInstall 'en-US' $secondBase $yes $launch $fetch $notInstalled)-eq 'already_installed') 'verified files retained after launch failure; no overwrite'
 Check (@(Get-ChildItem -LiteralPath $base -Directory | Where-Object Name -like 'ocu-install-*').Count-eq 0) 'all owned temporary staging removed'
 Write-Output "PASS: $script:passed fixture assertions"
}finally{
 $actual=[IO.Path]::GetFullPath($base);$temp=[IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')+'\'
 if($actual.StartsWith($temp,[StringComparison]::OrdinalIgnoreCase) -and [IO.Path]::GetFileName($actual)-match '^ocu-installer-qa-[0-9a-f]{32}$'){Remove-Item -LiteralPath $actual -Recurse -Force}
}
