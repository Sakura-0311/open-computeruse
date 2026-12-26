Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$script:Version='4.3.0'
$script:Locales=@('zh-CN','zh-TW','en-US','ja-JP','ko-KR','fr-FR','de-DE','it-IT','ru-RU')
$script:Release="https://github.com/Sakura-0311/open-computeruse/releases/download/v$script:Version/"
$script:ExpectedFileVersion="$script:Version.0"
$script:ExeNames=@('opencomputeruse.exe','Open Computer Use.exe')
$script:ProductNames=@('opencomputeruse Console','Open Computer Use Console')
$script:ZipLimit=512MB
function Stop-Install([string]$Code){throw [InvalidOperationException]::new($Code)}
function Get-OcuAsset([string]$Locale){
 if($Locale -cnotin $script:Locales){Stop-Install 'invalid_locale'}
 return "Open-Computer-Use-v$script:Version-win64-$Locale.zip"
}
function Assert-NoReparse([string]$Path){
 $p=[IO.Path]::GetFullPath($Path)
 while($p){
  if(Test-Path -LiteralPath $p){if(((Get-Item -Force -LiteralPath $p).Attributes -band [IO.FileAttributes]::ReparsePoint)-ne 0){Stop-Install 'unsafe_path'}}
  $parent=[IO.Path]::GetDirectoryName($p);if(!$parent -or $parent -eq $p){break};$p=$parent
 }
}
function Test-FixedLocalPath([string]$Path){
 if(!$Path -or ![IO.Path]::IsPathRooted($Path)){return $false}
 try {
  $root=[IO.Path]::GetPathRoot([IO.Path]::GetFullPath($Path))
  return ($root -match '^[A-Za-z]:\\$' -and [IO.DriveInfo]::new($root).DriveType -eq [IO.DriveType]::Fixed)
 }catch{return $false}
}
function Test-OcuInstalled([string]$Base,[string[]]$AdditionalRoots=@()){
 $roots=@($Base)+$AdditionalRoots
 foreach($root in $roots){
  if(!(Test-FixedLocalPath $root) -or !(Test-Path -LiteralPath $root -PathType Container)){continue}
  try{Assert-NoReparse $root}catch{continue}
  if((Test-Path -LiteralPath (Join-Path $root 'opencomputeruse.exe') -PathType Leaf) -or (Test-Path -LiteralPath (Join-Path $root 'Open Computer Use.exe') -PathType Leaf)){return $true}
  foreach($item in Get-ChildItem -LiteralPath $root -Directory -Force -ErrorAction SilentlyContinue | Where-Object {$_.Name -match '(?i)^open[-_ ]?computer[-_ ]?use' }){
   if(($item.Attributes -band [IO.FileAttributes]::ReparsePoint)-ne 0){continue}
   if((Test-Path -LiteralPath (Join-Path $item.FullName 'opencomputeruse.exe') -PathType Leaf) -or (Test-Path -LiteralPath (Join-Path $item.FullName 'Open Computer Use.exe') -PathType Leaf)){return $true}
  }
 }
 return $false
}
function Assert-ReleaseUri([uri]$Uri,[bool]$Initial,[string]$Asset){
 if(!$Uri.IsAbsoluteUri -or $Uri.Scheme -cne 'https' -or $Uri.Port -ne 443 -or $Uri.UserInfo -or $Uri.Fragment){Stop-Install 'unsafe_redirect'}
 if($Initial){
  if($Uri.AbsoluteUri -cne ($script:Release+$Asset)){Stop-Install 'unsafe_redirect'}
 } else {
  # GitHub release download uses signed, expiring query strings only on
  # official release asset CDN. Never follow to another repo/page or proxy.
  if($Uri.Host -cnotin @('release-assets.githubusercontent.com','objects.githubusercontent.com') -or
     $Uri.AbsolutePath -notmatch '^/github-production-release-asset(?:-[A-Za-z0-9]+)?/[A-Za-z0-9/_\-.]+$'){Stop-Install 'unsafe_redirect'}
 }
}
function Assert-OfficialAsset([string]$Asset){
 if($Asset -ceq 'SHA256SUMS.txt'){return}
 foreach($locale in $script:Locales){
  $name=Get-OcuAsset $locale
  if($Asset -ceq $name -or $Asset -ceq ($name+'.sha256')){return}
 }
 Stop-Install 'unsafe_redirect'
}
function Get-OfficialAsset([string]$Asset,[string]$Destination,[long]$Limit){
 Assert-OfficialAsset $Asset
 Add-Type -AssemblyName System.Net.Http
 $handler=[Net.Http.HttpClientHandler]::new()
 $handler.AllowAutoRedirect=$false;$handler.UseCookies=$false;$handler.UseProxy=$false;$handler.UseDefaultCredentials=$false
 $client=[Net.Http.HttpClient]::new($handler)
 $client.Timeout=[TimeSpan]::FromSeconds(180)
 $client.DefaultRequestHeaders.UserAgent.ParseAdd("OpenComputerUse-DSH-Installer/$script:Version")
 $cts=[Threading.CancellationTokenSource]::new();$cts.CancelAfter(180000)
 $uri=[uri]($script:Release+$Asset)
 try{
  for($i=0;$i -le 3;$i++){
   Assert-ReleaseUri $uri ($i -eq 0) $Asset
   $response=$client.GetAsync($uri,[Net.Http.HttpCompletionOption]::ResponseHeadersRead,$cts.Token).GetAwaiter().GetResult()
   try{
    $status=[int]$response.StatusCode
    if($status -eq 404){Stop-Install 'not_published'}
    if($status -in @(301,302,303,307,308)){
     if($i -eq 3 -or !$response.Headers.Location){Stop-Install 'unsafe_redirect'}
     $uri=[uri]::new($uri,$response.Headers.Location);continue
    }
    if($status -ne 200){Stop-Install 'network_error'}
    if($response.Content.Headers.ContentLength -gt $Limit){Stop-Install 'size_limit'}
    $in=$response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
    $out=[IO.FileStream]::new($Destination,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
    try{
     $buf=New-Object byte[] 65536;$received=0L
     while(($n=$in.ReadAsync($buf,0,$buf.Length,$cts.Token).GetAwaiter().GetResult()) -gt 0){
      $received+=$n;if($received -gt $Limit){Stop-Install 'size_limit'};$out.Write($buf,0,$n)
     }
     if($received -le 0 -or ($null-ne $response.Content.Headers.ContentLength -and $received-ne $response.Content.Headers.ContentLength)){Stop-Install 'network_error'}
    }finally{$out.Dispose();$in.Dispose()}
    return
   }finally{$response.Dispose()}
  }
  Stop-Install 'network_error'
 }finally{$cts.Dispose();$client.Dispose();$handler.Dispose()}
}
function Read-Sums([string]$Path,[string]$Asset,[bool]$Single){
 if((Get-Item -LiteralPath $Path).Length -gt 65536){Stop-Install 'checksum_invalid'}
 $lines=@([IO.File]::ReadAllLines($Path) | Where-Object {$_ -ne ''})
 if($Single -and $lines.Count-ne 1){Stop-Install 'checksum_invalid'}
 $seen=[Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
 $found=$null
 foreach($line in $lines){
  if($line -cnotmatch '^([a-fA-F0-9]{64})  ([A-Za-z0-9_.-]+)$'){Stop-Install 'checksum_invalid'}
  $hash=$Matches[1].ToLowerInvariant();$name=$Matches[2]
  if(!$seen.Add($name)){Stop-Install 'checksum_invalid'}
  if($name -ceq $Asset){$found=$hash}
 }
 if(!$found){Stop-Install 'checksum_invalid'}
 return $found
}
function Expand-SafeZip([string]$Zip,[string]$Destination,[string]$RootName){
 Add-Type -AssemblyName System.IO.Compression
 Add-Type -AssemblyName System.IO.Compression.FileSystem
 Assert-NoReparse $Destination
 if(Test-Path -LiteralPath $Destination){Stop-Install 'unsafe_path'}
 [IO.Directory]::CreateDirectory($Destination)|Out-Null
 $archive=[IO.Compression.ZipFile]::OpenRead($Zip)
 try {
  if($archive.Entries.Count -eq 0 -or $archive.Entries.Count -gt 10000){Stop-Install 'size_limit'}
  $map=[Collections.Generic.Dictionary[string,string]]::new([StringComparer]::OrdinalIgnoreCase)
  $explicit=[Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
  $spellings=[Collections.Generic.Dictionary[string,string]]::new([StringComparer]::OrdinalIgnoreCase)
  $full=[IO.Path]::GetFullPath($Destination).TrimEnd('\')+'\'
  $total=0L
  # Validate complete directory before writing any archive content.
  foreach($e in $archive.Entries){
   $n=$e.FullName.Replace('\','/')
   $dir=$n.EndsWith('/');$n=$n.TrimEnd('/')
   $parts=@($n.Split('/'))
   $unix=($e.ExternalAttributes -shr 16) -band 0xF000
   if(!$n -or $parts[0] -cne $RootName -or $n.Length -gt 220 -or ($e.ExternalAttributes -band 0x400) -ne 0 -or ($unix -ne 0 -and $unix -ne 0x8000 -and $unix -ne 0x4000) -or
      ($unix -eq 0x4000 -and !$dir) -or ($unix -eq 0x8000 -and $dir)){Stop-Install 'unsafe_zip'}
   foreach($piece in $parts){
    if(!$piece -or $piece -in @('.','..') -or $piece.EndsWith('.') -or $piece.EndsWith(' ') -or $piece -match '[<>:"|?*\x00-\x1F]' -or
      $piece -match '^(?i:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)'){Stop-Install 'unsafe_zip'}
   }
   if(!$explicit.Add($n)){Stop-Install 'unsafe_zip'}
   for($i=0;$i -lt $parts.Count;$i++){
    $key=($parts[0..$i]-join '/')
    $kind=if($i-lt $parts.Count-1 -or $dir){'dir'}else{'file'}
    if($map.ContainsKey($key)){if($map[$key] -ne $kind -or $spellings[$key] -cne $key){Stop-Install 'unsafe_zip'}}else{$map.Add($key,$kind);$spellings.Add($key,$key)}
   }
   $target=[IO.Path]::GetFullPath((Join-Path $Destination ($n.Replace('/','\'))))
   if(!$target.StartsWith($full,[StringComparison]::OrdinalIgnoreCase)){Stop-Install 'unsafe_zip'}
   if($dir -and $e.Length -ne 0){Stop-Install 'unsafe_zip'}
   $total+=$e.Length
   if($e.Length -gt 512MB -or $total -gt 1GB -or ($e.Length -gt 10MB -and ($e.CompressedLength -eq 0 -or $e.Length/$e.CompressedLength -gt 500))){Stop-Install 'size_limit'}
  }
  $hasExe=$false
  foreach($exeName in $script:ExeNames){
   if($map.ContainsKey("$RootName/$exeName") -and $map["$RootName/$exeName"] -ceq 'file'){$hasExe=$true;break}
  }
  if(!$hasExe){Stop-Install 'unsafe_zip'}
  foreach($e in $archive.Entries){
   $n=$e.FullName.Replace('\','/');$dir=$n.EndsWith('/');$n=$n.TrimEnd('/')
   $target=Join-Path $Destination ($n.Replace('/','\'))
   Assert-NoReparse $target
   if($dir){[IO.Directory]::CreateDirectory($target)|Out-Null;continue}
   [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))|Out-Null
   $in=$e.Open();$out=[IO.FileStream]::new($target,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
   try{$written=0L;$buf=New-Object byte[] 65536;while(($nread=$in.Read($buf,0,$buf.Length)) -gt 0){$written+=$nread;if($written-gt $e.Length){Stop-Install 'size_limit'};$out.Write($buf,0,$nread)};if($written-ne $e.Length){Stop-Install 'unsafe_zip'}}finally{$out.Dispose();$in.Dispose()}
  }
 }finally{$archive.Dispose()}
 return (Join-Path $Destination $RootName)
}
function Remove-OwnedStage([string]$Base,[string]$Stage){
 if(!$Stage -or !(Test-Path -LiteralPath $Stage)){return}
 $root=[IO.Path]::GetFullPath($Base).TrimEnd('\')+'\';$actual=[IO.Path]::GetFullPath($Stage)
 if(!$actual.StartsWith($root,[StringComparison]::OrdinalIgnoreCase) -or [IO.Path]::GetFileName($actual)-notmatch '^ocu-install-[0-9a-f]{32}$'){Stop-Install 'unsafe_path'}
 Assert-NoReparse $actual
 # Archive validation rejects links. If anything modified staging afterward,
 # refuse recursive cleanup rather than follow a reparse point.
 $queue=[Collections.Generic.Queue[string]]::new();$queue.Enqueue($actual)
 while($queue.Count){$here=$queue.Dequeue();foreach($item in Get-ChildItem -LiteralPath $here -Force){if(($item.Attributes-band [IO.FileAttributes]::ReparsePoint)-ne 0){Stop-Install 'unsafe_path'};if($item.PSIsContainer){$queue.Enqueue($item.FullName)}}}
 Remove-Item -LiteralPath $actual -Recurse -Force
}
function Invoke-OcuInstall([string]$Locale,[string]$Base,[scriptblock]$Confirm,[scriptblock]$Launch,[scriptblock]$Fetch={param($a,$p,$l) Get-OfficialAsset $a $p $l},[scriptblock]$Installed={param($b) Test-OcuInstalled $b}){
 $asset=Get-OcuAsset $Locale;$stem=[IO.Path]::GetFileNameWithoutExtension($asset)
 Assert-NoReparse $Base
 $target=Join-Path $Base $stem
 if((Test-Path -LiteralPath $target) -or (& $Installed $Base)){return 'already_installed'}
 # No directory creation or network activity before explicit local consent.
 if(!(& $Confirm 'download' $target $asset)){return 'cancelled'}
 $stage=Join-Path $Base ('ocu-install-'+[guid]::NewGuid().ToString('N'))
 $owns=$false
 try{
  if(Test-Path -LiteralPath $stage){Stop-Install 'unsafe_path'}
  & (Join-Path $PSScriptRoot 'acl.ps1') -Target $stage -Mode directory
  $owns=$true
  $zip=Join-Path $stage $asset;$sum=Join-Path $stage 'SHA256SUMS.txt';$side=Join-Path $stage ($asset+'.sha256')
  & $Fetch 'SHA256SUMS.txt' $sum 65536
  & $Fetch ($asset+'.sha256') $side 65536
  $expected=Read-Sums $sum $asset $false
  if((Read-Sums $side $asset $true) -cne $expected){Stop-Install 'checksum_invalid'}
  & $Fetch $asset $zip $script:ZipLimit
  if((Get-Item -LiteralPath $zip).Length-gt $script:ZipLimit -or (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()-cne $expected){Stop-Install 'checksum_invalid'}
  $inner=Expand-SafeZip $zip (Join-Path $stage 'extracted') $stem
  $matchedExeName=$null
  foreach($exeName in $script:ExeNames){
   $cand=Join-Path $inner $exeName
   if(Test-Path -LiteralPath $cand -PathType Leaf){$matchedExeName=$exeName;break}
  }
  if(!$matchedExeName){Stop-Install 'unsafe_zip'}
  $exe=Join-Path $inner $matchedExeName;$ver=[Diagnostics.FileVersionInfo]::GetVersionInfo($exe)
  if($ver.ProductVersion -cne $script:ExpectedFileVersion -or $ver.FileVersion -cne $script:ExpectedFileVersion -or ($ver.ProductName -cnotin $script:ProductNames)){Stop-Install 'version_invalid'}
  $exeHash=(Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
  # One last local confirmation after verification and before any committed
  # directory or process. Cancel removes only this temporary staging.
  if(!(& $Confirm 'launch' $target $asset)){return 'cancelled'}
  Assert-NoReparse $Base;Assert-NoReparse $inner
  if((Test-Path -LiteralPath $target) -or (& $Installed $Base)){return 'already_installed'}
  [IO.Directory]::Move($inner,$target)
  $launchExe=Join-Path $target $matchedExeName;Assert-NoReparse $launchExe
  if((Get-FileHash -LiteralPath $launchExe -Algorithm SHA256).Hash-cne $exeHash){Stop-Install 'checksum_invalid'}
  try { & $Launch $launchExe $target } catch { return 'launch_failed' }
  return 'launched'
 }finally{if($owns){Remove-OwnedStage $Base $stage}}
}
function Get-InstallExitCode([string]$Result) {
 switch -CaseSensitive ($Result) {
  "launched" {return 0}
  "already_installed" {return 0}
  "cancelled" {return 2}
  default {return 1}
 }
}
function Install-OcuLocal {
 param([ValidateSet('zh-CN','zh-TW','en-US','ja-JP','ko-KR','fr-FR','de-DE','it-IT','ru-RU')][string]$Locale)
$ErrorActionPreference='Stop'
if(!$Locale){$Locale=[Globalization.CultureInfo]::CurrentUICulture.Name;if($Locale-notin @('zh-CN','zh-TW','en-US','ja-JP','ko-KR','fr-FR','de-DE','it-IT','ru-RU')){$Locale='en-US'}}
Add-Type -AssemblyName System.Windows.Forms
$messages=Get-Content -LiteralPath (Join-Path $PSScriptRoot "locale\$Locale.json") -Raw -Encoding UTF8 | ConvertFrom-Json
$m=$messages.install
$base=[Environment]::GetFolderPath([Environment+SpecialFolder]::LocalApplicationData)
if(![Environment]::UserInteractive -or !(Test-FixedLocalPath $base)){throw 'Interactive Windows local app data required'}
$roots=@([Environment]::GetFolderPath('DesktopDirectory'),(Join-Path $base 'Programs'),$env:ProgramFiles,${env:ProgramFiles(x86)})
$installed={param($b) if(Get-Process -Name 'opencomputeruse','Open Computer Use' -ErrorAction SilentlyContinue){return $true};Test-OcuInstalled $b $roots}
$confirm={param($step,$target,$asset)
 $body=if($step-eq 'download'){$m.download}else{$m.launch}
 $body=$body.Replace('{asset}',$asset).Replace('{target}',$target)
 return [Windows.Forms.MessageBox]::Show($body,$m.title,[Windows.Forms.MessageBoxButtons]::OKCancel,[Windows.Forms.MessageBoxIcon]::Question,[Windows.Forms.MessageBoxDefaultButton]::Button2)-eq [Windows.Forms.DialogResult]::OK
}
$launch={param($exe,$dir)
 # No shell command interpolation, no elevation or silent /update flag.
 $si=[Diagnostics.ProcessStartInfo]::new();$si.FileName=$exe;$si.WorkingDirectory=$dir;$si.UseShellExecute=$false
 [Diagnostics.Process]::Start($si)|Out-Null
}
try{
 $result=Invoke-OcuInstall $Locale $base $confirm $launch -Installed $installed
 if($result-ne 'cancelled'){
  $message=[string]$m.$result
  if($result-eq 'launch_failed'){
   $target=Join-Path $base ([IO.Path]::GetFileNameWithoutExtension((Get-OcuAsset $Locale)))
   $message=$message.Replace('{target}',$target)
  }
  [Windows.Forms.MessageBox]::Show($message,$m.title)|Out-Null
 }
 return (Get-InstallExitCode $result)
}catch [System.Management.Automation.PSSecurityException]{throw}
catch{
 $code=$_.Exception.Message
 if($code-notin @('invalid_locale','unsafe_path','unsafe_redirect','network_error','not_published','size_limit','checksum_invalid','unsafe_zip','version_invalid')){$code='network_error'}
 [Windows.Forms.MessageBox]::Show([string]$m.$code,$m.title,[Windows.Forms.MessageBoxButtons]::OK,[Windows.Forms.MessageBoxIcon]::Error)|Out-Null
 return 1
}

}
Export-ModuleMember -Function Install-OcuLocal
