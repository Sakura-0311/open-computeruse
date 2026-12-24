param([Parameter(Mandatory=$true)][string]$Target,[ValidateSet('directory','newfile','checkfile','claim')][string]$Mode,[int]$OwnerPid,[string]$Instance)
$ErrorActionPreference='Stop'
$uid=[Security.Principal.WindowsIdentity]::GetCurrent().User
$sys=New-Object Security.Principal.SecurityIdentifier('S-1-5-18')
function Test-NoReparse([string]$Path) {
  $p=[IO.Path]::GetFullPath($Path)
  while ($p) {
    if (Test-Path -LiteralPath $p) {
      $item=Get-Item -Force -LiteralPath $p
      if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {throw 'Reparse path'}
    }
    $parent=[IO.Path]::GetDirectoryName($p)
    if (!$parent -or $parent -eq $p) {break}; $p=$parent
  }
}
function Make-Security([bool]$Directory) {
  if ($Directory) {$a=New-Object Security.AccessControl.DirectorySecurity} else {$a=New-Object Security.AccessControl.FileSecurity}
  $a.SetOwner($uid); $a.SetAccessRuleProtection($true,$false)
  foreach ($sid in @($uid,$sys)) {
    $inh=if ($Directory) {[Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit'} else {[Security.AccessControl.InheritanceFlags]::None}
    $r=New-Object Security.AccessControl.FileSystemAccessRule($sid,[Security.AccessControl.FileSystemRights]::FullControl,$inh,[Security.AccessControl.PropagationFlags]::None,[Security.AccessControl.AccessControlType]::Allow)
    $a.AddAccessRule($r)
  }
  return $a
}
function Check-Security([string]$Path,[bool]$Directory) {
  Test-NoReparse $Path
  $item=Get-Item -Force -LiteralPath $Path
  if ($item.PSIsContainer -ne $Directory) {throw 'Wrong path type'}
  $a=if ($Directory) {[IO.Directory]::GetAccessControl($Path)} else {[IO.File]::GetAccessControl($Path)}
  if (!$a.AreAccessRulesProtected -or $a.GetOwner([Security.Principal.SecurityIdentifier]).Value -ne $uid.Value) {throw 'Unsafe ACL'}
  $rules=$a.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])
  $found=@{}
  foreach ($r in $rules) {
    $sid=$r.IdentityReference.Value
    if ($sid -ne $uid.Value -and $sid -ne $sys.Value) {throw 'Unsafe ACL principal'}
    if ($r.IsInherited -or $r.AccessControlType -ne [Security.AccessControl.AccessControlType]::Allow -or ($r.FileSystemRights -band [Security.AccessControl.FileSystemRights]::FullControl) -ne [Security.AccessControl.FileSystemRights]::FullControl) {throw 'Unsafe ACL rights'}
    $found[$sid]=$true
  }
  if (!$found[$uid.Value] -or !$found[$sys.Value]) {throw 'Missing ACL'}
}
# Open and check a read handle before inspecting a stale file.  Windows
# reports actual attributes / hard-link count from the handle, not a path.
function Read-SafeJson([string]$Path) {
  Check-Security $Path $false
  if (-not ('OcuDshFileInfo' -as [type])) {
    Add-Type @"
using System;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
public static class OcuDshFileInfo {
  [StructLayout(LayoutKind.Sequential)] public struct Info {
    public uint attr, c1,c2,a1,a2,w1,w2,vol,sizeHi,sizeLo,links,indexHi,indexLo;
  }
  [DllImport("kernel32.dll", SetLastError=true)]
  public static extern bool GetFileInformationByHandle(SafeFileHandle h, out Info info);
}
"@
  }
  $f=[IO.File]::Open($Path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::None)
  try {
    $i=New-Object OcuDshFileInfo+Info
    if (-not [OcuDshFileInfo]::GetFileInformationByHandle($f.SafeFileHandle,[ref]$i) -or $i.links -ne 1 -or ($i.attr -band 1024) -ne 0 -or $f.Length -lt 2 -or $f.Length -gt 4096) {throw 'Unsafe lock metadata'}
    $r=New-Object IO.StreamReader($f,[Text.Encoding]::UTF8)
    try {return ($r.ReadToEnd() | ConvertFrom-Json -ErrorAction Stop)} finally {$r.Dispose()}
  } finally {$f.Dispose()}
}
function Get-ProcessStartTicks([int]$Id) {
  try {$proc=[Diagnostics.Process]::GetProcessById($Id)} catch [ArgumentException] {return $null}
  try {return [string]$proc.StartTime.ToUniversalTime().Ticks} finally {$proc.Dispose()}
}
function New-ProtectedFile([string]$Path) {
  $stream=New-Object IO.FileStream($Path,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
  $stream.Dispose()
  [IO.File]::SetAccessControl($Path,(Make-Security $false))
  Check-Security $Path $false
}
function Claim-Owner {
  $dir=[IO.Path]::GetDirectoryName($Target)
  if ([IO.Path]::GetFileName($Target) -ne 'owner.lock' -or $OwnerPid -lt 1 -or $Instance -notmatch '^[0-9a-f-]{36}$') {throw 'Invalid claim'}
  Check-Security $dir $true
  $sha=[Security.Cryptography.SHA256]::Create()
  try {$digest=[BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes(([IO.Path]::GetFullPath($dir).ToUpperInvariant()+'|'+$uid.Value)))) -replace '-',''} finally {$sha.Dispose()}
  $mutex=New-Object Threading.Mutex($false,('Local\OcuDshClaim-'+$digest))
  $held=$false
  try {
    try {$held=$mutex.WaitOne(10000)} catch [Threading.AbandonedMutexException] {$held=$true}
    if (!$held) {throw 'Owner claim timeout'}
    Check-Security $dir $true
    $record=Join-Path $dir 'discovery.json'
    if (Test-Path -LiteralPath $Target) {
      $old=Read-SafeJson $Target
      if ($old.pid -isnot [int] -or $old.pid -lt 1 -or $old.instance -notmatch '^[0-9a-f-]{36}$' -or $old.start_ticks -notmatch '^[0-9]{18}$') {throw 'Unverifiable owner; manual recovery required'}
      $live=Get-ProcessStartTicks $old.pid
      if ($null -ne $live -and $live -eq $old.start_ticks) {throw 'Owner process is live'}
      if (Test-Path -LiteralPath $record) {
        $stale=Read-SafeJson $record
        if ($stale.pid -ne $old.pid -or $stale.generation -notmatch '^[0-9a-f-]{36}$') {throw 'Unverifiable discovery; manual recovery required'}
        # Revalidate immediately before deleting; claims are serialized and
        # a verified dead owner has no live writer.
        $again=Read-SafeJson $record
        if ($again.pid -ne $stale.pid -or $again.generation -ne $stale.generation) {throw 'Discovery changed'}
        [IO.File]::Delete($record)
      }
      $again=Read-SafeJson $Target
      if ($again.pid -ne $old.pid -or $again.start_ticks -ne $old.start_ticks -or $again.instance -ne $old.instance) {throw 'Owner changed'}
      [IO.File]::Delete($Target)
    } elseif (Test-Path -LiteralPath $record) {throw 'Discovery has no verified owner'}
    $ticks=Get-ProcessStartTicks $OwnerPid
    if (!$ticks) {throw 'Claimant process is not live'}
    New-ProtectedFile $Target
    $owner=@{pid=$OwnerPid;start_ticks=$ticks;instance=$Instance}
    $json=$owner|ConvertTo-Json -Compress
    [IO.File]::WriteAllText($Target,$json,(New-Object Text.UTF8Encoding($false)))
    Check-Security $Target $false
    Write-Output $json
  } finally {if ($held) {$mutex.ReleaseMutex()};$mutex.Dispose()}
}
Test-NoReparse $Target
if ($Mode -eq 'claim') { Claim-Owner } elseif ($Mode -eq 'directory') {
  $parent=[IO.Path]::GetDirectoryName($Target)
  if (!(Test-Path -LiteralPath $parent)) {[IO.Directory]::CreateDirectory($parent) | Out-Null}
  Test-NoReparse $parent
  if (!(Test-Path -LiteralPath $Target)) {[IO.Directory]::CreateDirectory($Target,(Make-Security $true)) | Out-Null}
  Check-Security $Target $true
} elseif ($Mode -eq 'newfile') {
  Check-Security ([IO.Path]::GetDirectoryName($Target)) $true
  # CreateNew refuses overwrite; directory ACL protects the empty file before
  # explicit protected file ACL is applied. Token is never a PS argument.
  $stream=New-Object IO.FileStream($Target,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
  $stream.Dispose()
  [IO.File]::SetAccessControl($Target,(Make-Security $false))
  Check-Security $Target $false
} else {
  Check-Security ([IO.Path]::GetDirectoryName($Target)) $true
  Check-Security $Target $false
}
