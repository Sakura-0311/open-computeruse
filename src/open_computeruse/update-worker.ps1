# Shared by CLI and desktop detached workers. Header supplies explicit paths.
$ErrorActionPreference = 'Stop'
# Hold each parent directory handle without FILE_SHARE_DELETE so an existing
# path cannot be renamed into a junction between policy check and mutation.
# Replacements use a newly created same-directory file and atomic MoveFileEx,
# never write the existing inode (including hostile/accidental hard links).
Add-Type -TypeDefinition @"
using System;
using System.IO;
using System.Text;
using System.ComponentModel;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using Microsoft.Win32.SafeHandles;
public static class OcuUpdateIo {
    [StructLayout(LayoutKind.Sequential)] struct Info {
        public uint Attr, C1,C2,A1,A2,W1,W2,Volume,SizeHigh,SizeLow,Links,IndexHigh,IndexLow;
    }
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern SafeFileHandle CreateFileW(string name,uint access,uint share,IntPtr sec,uint creation,uint flags,IntPtr template);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool GetFileInformationByHandle(SafeFileHandle file,out Info info);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern bool MoveFileExW(string oldName,string newName,uint flags);
    const uint ShareRead=1, ShareWrite=2, ReadAttrs=0x80, Open=3, Flags=0x02200000, Reparse=0x400, Dir=0x10;
    static IOException Error() { return new IOException(new Win32Exception(Marshal.GetLastWin32Error()).Message); }
    static SafeFileHandle OpenChecked(string path,uint access,uint share,bool directory,uint creation=Open) {
        var h=CreateFileW(path,access,share,IntPtr.Zero,creation,Flags,IntPtr.Zero);
        if(h.IsInvalid){var e=Error();h.Dispose();throw e;}
        Info info;
        if(!GetFileInformationByHandle(h,out info)){var e=Error();h.Dispose();throw e;}
        if((info.Attr&Reparse)!=0 || ((info.Attr&Dir)!=0)!=directory || (!directory && info.Links!=1)) { h.Dispose(); throw new IOException("Redirected, wrong-type or hardlinked update path refused: "+path); }
        return h;
    }
    sealed class Pins : IDisposable {
        readonly List<SafeFileHandle> handles=new List<SafeFileHandle>();
        public void Add(SafeFileHandle h){handles.Add(h);}
        public void Dispose(){for(int i=handles.Count-1;i>=0;i--) handles[i].Dispose();}
    }
    static Pins PinDirectory(string path,bool create) {
        var full=Path.GetFullPath(path); if(full.StartsWith(@"\\")) throw new IOException("UNC refused");
        var stack=new Stack<string>(); for(string d=full;d!=null;d=Path.GetDirectoryName(d)) stack.Push(d);
        var pins=new Pins();
        try {
            while(stack.Count>0){string d=stack.Pop();
                if(create && !Directory.Exists(d)) Directory.CreateDirectory(d);
                pins.Add(OpenChecked(d,ReadAttrs,ShareRead|ShareWrite,true));
            }
            return pins;
        } catch {pins.Dispose();throw;}
    }
    static Pins PinParents(string path,bool create=false){return PinDirectory(Path.GetDirectoryName(Path.GetFullPath(path)),create);}
    static bool ExistsChecked(string path) {
        try { File.GetAttributes(path); return true; }
        catch(FileNotFoundException){return false;} catch(DirectoryNotFoundException){return false;}
    }
    public static void EnsureDirectory(string path){using(PinDirectory(path,true)){} }
    public static string Hash(string path) {
        using(PinParents(path)) using(var h=OpenChecked(path,0x80000000,ShareRead,false)) using(var f=new FileStream(h,FileAccess.Read)) using(var sha=SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(f)).Replace("-","").ToLowerInvariant();
    }
    public static string ReadText(string path){using(PinParents(path)) using(var h=OpenChecked(path,0x80000000,ShareRead,false)) using(var f=new FileStream(h,FileAccess.Read)) using(var r=new StreamReader(f,Encoding.UTF8)) return r.ReadToEnd();}
    static void CheckLeaf(string path) { if(ExistsChecked(path)) using(OpenChecked(path,ReadAttrs,ShareRead|ShareWrite,false)) {} }
    static void MoveChecked(string src,string dst,bool replace) {
        using(PinParents(src)) using(PinParents(dst)){
            CheckLeaf(src); CheckLeaf(dst);
            if(!MoveFileExW(src,dst,8|(replace?1u:0u))) throw Error();
        }
    }
    public static void MoveNew(string src,string dst){MoveChecked(src,dst,false);}
    static void WriteAtomic(string path,Action<FileStream> write) {
        using(PinParents(path)){
            CheckLeaf(path);
            string tmp=Path.Combine(Path.GetDirectoryName(path),".ocu-update-"+Guid.NewGuid().ToString("N")+".tmp");
            bool own=false;
            try{
                using(var f=new FileStream(tmp,FileMode.CreateNew,FileAccess.Write,FileShare.None)){own=true;write(f);f.Flush(true);}
                CheckLeaf(tmp); CheckLeaf(path);
                if(!MoveFileExW(tmp,path,9)) throw Error(); own=false;
            }finally{if(own) try{DeleteFile(tmp);}catch{}}
        }
    }
    public static void Copy(string src,string dst) {
        using(PinParents(src)) using(var h=OpenChecked(src,0x80000000,ShareRead,false)) using(var f=new FileStream(h,FileAccess.Read)) WriteAtomic(dst,outFile=>f.CopyTo(outFile));
    }
    public static void WriteText(string path,string data){WriteAtomic(path,f=>{var bytes=Encoding.UTF8.GetBytes(data);f.Write(bytes,0,bytes.Length);});}
    public static void DeleteFile(string path){using(PinParents(path)){CheckLeaf(path);File.Delete(path);}}
    public static void RemoveTree(string path){
        using(PinDirectory(path,false)){
            foreach(string file in Directory.GetFiles(path)) DeleteFile(file);
            foreach(string dir in Directory.GetDirectories(path)) RemoveTree(dir);
        }
        using(PinParents(path)){using(OpenChecked(path,ReadAttrs,ShareRead|ShareWrite,true)){} Directory.Delete(path,false);}
    }
    sealed class LockHolder : IDisposable {
        Pins pins; SafeFileHandle file;
        public LockHolder(Pins p,SafeFileHandle h){pins=p;file=h;}
        public void Dispose(){file.Dispose();pins.Dispose();}
    }
    public static IDisposable AcquireLock(string path){
        var pins=PinParents(path,true);
        try{return new LockHolder(pins,OpenChecked(path,0xC0000000,0,false,4));}catch{pins.Dispose();throw;}
    }
    public static void AppendLog(string path,string text){
        using(PinParents(path,true)) using(var h=OpenChecked(path,0x40000000,ShareRead,false,4)) using(var f=new FileStream(h,FileAccess.Write)){
            f.Seek(0,SeekOrigin.End); var bytes=Encoding.UTF8.GetBytes(text+Environment.NewLine); f.Write(bytes,0,bytes.Length);
        }
    }
}
"@
function Assert-SafePath([string]$Path) {
    $current = [IO.Path]::GetFullPath($Path)
    if ($current.StartsWith('\\')) { throw 'UNC update path refused' }
    while ($current) {
        try { $attrs = [IO.File]::GetAttributes($current) }
        catch [IO.FileNotFoundException] { $attrs = 0 }
        catch [IO.DirectoryNotFoundException] { $attrs = 0 }
        if ($attrs -band [IO.FileAttributes]::ReparsePoint) { throw "Redirected update path refused: $current" }
        $parent = [IO.Path]::GetDirectoryName($current)
        if (!$parent -or $parent -eq $current) { break }
        $current = $parent
    }
}
function Safe-Child([string]$Root,[string]$Relative) {
    if ([IO.Path]::IsPathRooted($Relative) -or $Relative -match '(^|[\\/])\.\.?([\\/]|$)|[:<>"|?*]' -or !$Relative) { throw 'Invalid relative update path' }
    foreach ($part in ($Relative -split '[\\/]')) {
        if (!$part -or $part.EndsWith('.') -or $part.EndsWith(' ') -or $part -match '^(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)') { throw 'Invalid update path component' }
    }
    $rootFull = [IO.Path]::GetFullPath($Root).TrimEnd('\') + '\'
    $path = [IO.Path]::GetFullPath((Join-Path $Root $Relative))
    if (!$path.StartsWith($rootFull,[StringComparison]::OrdinalIgnoreCase)) { throw 'Update path escaped its root' }
    Assert-SafePath $path
    return $path
}
function Tree-Files([string]$Root) {
    Assert-SafePath $Root
    foreach ($item in Get-ChildItem -LiteralPath $Root -Force) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Redirected update tree refused' }
        if ($item.PSIsContainer) { Tree-Files $item.FullName } else { $item }
    }
}
function Safe-RemoveTree([string]$Root) {
    if (!(Test-Path -LiteralPath $Root)) { return }
    $actual = [IO.Path]::GetFullPath($Root)
    if ($actual -eq [IO.Path]::GetPathRoot($actual)) { throw 'Refusing drive-root cleanup' }
    Assert-SafePath $actual
    [OcuUpdateIo]::RemoveTree($actual)
}
function Write-Log([string]$Msg) {
    Assert-SafePath $LogPath
    [OcuUpdateIo]::AppendLog($LogPath,"[$((Get-Date).ToString('yyyy-MM-ddTHH:mm:ssK'))] $Msg")
}
function Test-Preserved([string]$Rel) {
    $parts = $Rel.Replace('/','\').Split('\')
    if ($PreservedDirs -contains $parts[0]) { return $true }
    $leaf = $parts[$parts.Count-1]
    if ($PreservedFiles -contains $leaf) { return $true }
    foreach($suffix in $PreservedSuffixes) { if ($leaf.EndsWith($suffix,[StringComparison]::OrdinalIgnoreCase)) { return $true } }
    return $false
}
# Scoped to the current official entry, in the actual unredirected Windows
# DesktopDirectory. Journals may name this single extra transaction target;
# neither the payload nor a journal can supply arbitrary destination paths.
function Resolve-DesktopEntry([string]$Path) {
    $desktop=[Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
    if (!$desktop -or !$Path -or ![IO.Path]::IsPathRooted($Path)) { throw 'Invalid desktop update entry' }
    $full=[IO.Path]::GetFullPath($Path)
    $leaf=[IO.Path]::GetFileName($full)
    if ($leaf -notin @('opencomputeruse.exe','Open Computer Use.exe','Gemini MCP.exe') -or
        ![string]::Equals([IO.Path]::GetDirectoryName($full),[IO.Path]::GetFullPath($desktop).TrimEnd('\'),[StringComparison]::OrdinalIgnoreCase)) {
        throw 'Refusing unsupported desktop update entry'
    }
    Assert-SafePath $full
    return $full
}
function Row-Destination($Row) {
    if ($Row.desktopEntry) {
        $dst=Resolve-DesktopEntry $Row.desktopEntry
        if ($Row.existed -isnot [bool] -or !$Row.existed -or [IO.Path]::GetFileName($dst) -ne $Row.rel) {
            throw 'Invalid desktop update journal entry'
        }
        return $dst
    }
    return Safe-Child $InstallDir $Row.rel
}
function Row-Backup($Row) {
    if ($Row.desktopEntry) { return Safe-Child $RecoveryDir 'desktop-entry.backup' }
    return Safe-Child $RecoveryDir ('files\'+[string]$Row.rel)
}
function Get-InstallExeProcs() {
    $targetExes = @((Join-Path $InstallDir 'opencomputeruse.exe'),(Join-Path $InstallDir 'Open Computer Use.exe'),(Join-Path $InstallDir 'Gemini MCP.exe'))
    if ($DesktopEntry) { $targetExes += $DesktopEntry }
    try { return @(Get-CimInstance Win32_Process -Filter "Name = 'opencomputeruse.exe' OR Name = 'Open Computer Use.exe' OR Name = 'Gemini MCP.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.ExecutablePath -and ($targetExes -contains [IO.Path]::GetFullPath($_.ExecutablePath)) }) } catch { return @() }
}
# BEGIN UPDATE RUNTIME PROBE
function Get-UpdateTcpListeners() {
    return [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
}
function Get-UpdateRuntimeStatus([string]$Root, [int]$CallerPid = 0) {
    try {
        $rootPrefix = [IO.Path]::GetFullPath($Root).TrimEnd('\') + '\'
        # Match the runtime's config precedence. The packaged endpoint is
        # only a fallback, not a second listener to check when the root
        # endpoint exists.
        $port = 8001
        foreach ($name in @('mcp-endpoint.json', 'src\open_computeruse\mcp-endpoint.json')) {
            $config = Join-Path $rootPrefix $name
            try {
                $raw = [Text.UTF8Encoding]::new($false, $true).GetString([IO.File]::ReadAllBytes($config))
                if ($raw.StartsWith([string][char]0xFEFF, [StringComparison]::Ordinal)) { $raw = $raw.Substring(1) }
            }
            catch {
                $cause = $_.Exception
                if ($cause.InnerException) { $cause = $cause.InnerException }
                if ($cause -is [IO.FileNotFoundException] -or $cause -is [IO.DirectoryNotFoundException]) { continue }
                throw
            }
            # Windows PowerShell enumerates arrays returned by ConvertFrom-Json.
            # Reject a non-object before the conversion can unwrap its members.
            if (!$raw.TrimStart().StartsWith('{')) { return 'unknown' }
            $endpoint = ConvertFrom-Json -InputObject $raw -ErrorAction Stop
            foreach ($property in @('bind_host', 'bind_port', 'tunnel_host', 'tunnel_port', 'path')) {
                if ($endpoint.PSObject.Properties.Name -cnotcontains $property) { return 'unknown' }
            }
            $bind = $endpoint.bind_port
            $tunnel = $endpoint.tunnel_port
            if (($bind -isnot [int] -and $bind -isnot [long]) -or $bind -lt 1 -or $bind -gt 65535 -or
                ($tunnel -isnot [int] -and $tunnel -isnot [long]) -or $tunnel -lt 1 -or $tunnel -gt 65535 -or
                $bind -eq $tunnel -or $endpoint.bind_host -isnot [string] -or $endpoint.bind_host -cne '127.0.0.1' -or
                $endpoint.tunnel_host -isnot [string] -or $endpoint.tunnel_host -cne '127.0.0.1' -or
                $endpoint.path -isnot [string] -or $endpoint.path -cne '/mcp') {
                return 'unknown'
            }
            $port = [int]$bind
            break
        }
        foreach ($listener in @(Get-UpdateTcpListeners)) {
            if ($port -eq $listener.Port) { return 'running' }
        }
        $processes = @(Get-CimInstance -ClassName Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe' OR Name = 'opencomputeruse.exe' OR Name = 'Open Computer Use.exe' OR Name = 'Gemini MCP.exe'" -Property ProcessId,ParentProcessId,ExecutablePath -ErrorAction Stop)
        # The CLI's Windows venv redirector can be its Python parent. Ignore
        # only the calling process and its Python ancestry, not other Python
        # processes from this install. The detached worker exempts nobody.
        $exempt = @()
        while ($CallerPid -gt 0 -and $exempt -notcontains $CallerPid) {
            $exempt += $CallerPid
            $caller = $processes | Where-Object { $_.ProcessId -eq $CallerPid } | Select-Object -First 1
            $CallerPid = if ($caller) { [int]$caller.ParentProcessId } else { 0 }
        }
        $unknown = $false
        foreach ($proc in $processes) {
            if ($exempt -contains $proc.ProcessId) { continue }
            if (!$proc.ExecutablePath) { $unknown = $true; continue }
            if ([IO.Path]::GetFullPath($proc.ExecutablePath).StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)) {
                return 'running'
            }
        }
        if ($unknown) { return 'unknown' }
        return 'stopped'
    } catch {
        return 'unknown'
    }
}
# END UPDATE RUNTIME PROBE
function Hash-File([string]$Path) {
    Assert-SafePath $Path
    return [OcuUpdateIo]::Hash($Path)
}
function Copy-WithRetry([string]$Src,[string]$Dst,[int]$MaxAttempts=5,[int]$DelayMs=200) {
    for($i=1;$i -le $MaxAttempts;$i++) {
        try { Assert-SafePath $Src; Assert-SafePath $Dst; [OcuUpdateIo]::Copy($Src,$Dst); return }
        catch { if($i -eq $MaxAttempts){throw}; Start-Sleep -Milliseconds $DelayMs }
    }
}
function Save-Journal($Rows) {
    Assert-SafePath $Journal
    [OcuUpdateIo]::WriteText($Journal,(ConvertTo-Json -InputObject @($Rows | ForEach-Object { $_ }) -Depth 5 -Compress))
}
function Write-RecoveryScript {
    $recoveryScript=Safe-Child $RecoveryDir 'Recover.ps1'
    [OcuUpdateIo]::WriteText($recoveryScript,([char]0xFEFF + [OcuUpdateIo]::ReadText($PSCommandPath).Replace('param([switch]$RecoverOnly)','param([switch]$RecoverOnly = $true)')))
}
function Check-VerifiedJournal([string]$Path) {
    Assert-SafePath $Path
    $verifiedRows=@(([OcuUpdateIo]::ReadText($Path) | ConvertFrom-Json) | ForEach-Object { $_ })
    $seen=New-Object 'Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
    if ($verifiedRows.Count -eq 0) { throw 'Empty verified journal; recovery evidence retained' }
    # Validate the entire manifest even if only one path was changed. Never
    # bless changed hashes, including documentation, using this check.
    foreach ($row in $verifiedRows) {
        $rowKey=if ($row.desktopEntry) { 'desktop-entry' } else { 'install:'+([string]$row.rel).Replace('/','\') }
        if (!$row -or $row.rel -isnot [string] -or $row.newHash -isnot [string] -or
            $row.newHash -notmatch '^[0-9a-fA-F]{64}$' -or $row.attempted -isnot [bool] -or !$row.attempted -or
            (Test-Preserved $row.rel) -or !$seen.Add($rowKey) -or ($row.desktopEntry -and ($row.desktopEntry -isnot [string] -or $row.existed -ne $true))) {
            throw 'Invalid or duplicate verified journal row; recovery evidence retained'
        }
    }
    $clean=$true
    foreach ($row in $verifiedRows) {
        try {
            $dst=Row-Destination $row
            # This is a committed manifest, not an incomplete rollback. A
            # former, optional desktop copy may be removed after commit. Still
            # validate its supported path above and never exempt the current
            # external launch target, a present file, or an inspection error.
            if ($row.desktopEntry -and ![string]::Equals($dst,$DesktopEntry,[StringComparison]::OrdinalIgnoreCase)) {
                try { [void][IO.File]::GetAttributes($dst) }
                catch [IO.FileNotFoundException] { Assert-SafePath $dst; continue }
                catch [IO.DirectoryNotFoundException] { Assert-SafePath $dst; continue }
            }
            $actual=Hash-File $dst
            if ($actual -eq $row.newHash) { continue }
            $problem="actual SHA256=$actual"
        } catch { $problem="missing, unreadable or unsafe file ($($_.Exception.Message))" }
        $clean=$false
        $msg="Verified installation differs: $($row.rel); expected SHA256=$($row.newHash); $problem"
        Write-Log $msg
        Write-Warning $msg
    }
    if (!$clean) {
        $msg='No files updated. Back up personal edits separately. From the exact previous trusted release ZIP (same language), restore each listed file with the expected SHA256. Do not delete or edit the journal. Close OCU, run .state/update-recovery/Recover.ps1 -RecoverOnly from the installation folder, then retry the update after the check passes.'
        Write-Log $msg
        Write-Warning $msg
    }
    return $clean
}
function Restore-Journal {
    Assert-SafePath $Journal
    $rows=([OcuUpdateIo]::ReadText($Journal) | ConvertFrom-Json)
    $complete=$true
    foreach($row in $rows) {
        if (!$row.attempted) { continue }
        try {
            if (Test-Preserved ([string]$row.rel)) { throw 'Preserved path in recovery journal' }
            $dst=Row-Destination $row
            if ($row.existed) {
                $bak=Row-Backup $row
                if ((Hash-File $bak) -ne $row.oldHash) { throw 'Backup checksum mismatch' }
                [OcuUpdateIo]::EnsureDirectory([IO.Path]::GetDirectoryName($dst))
                Copy-WithRetry $bak $dst
                if ((Hash-File $dst) -ne $row.oldHash) { throw 'Restored checksum mismatch' }
            } elseif (Test-Path -LiteralPath $dst) {
                if ((Get-Item -LiteralPath $dst -Force).PSIsContainer) { throw 'Unexpected directory in rollback' }
                [OcuUpdateIo]::DeleteFile($dst)
                if (Test-Path -LiteralPath $dst) { throw 'New file could not be removed' }
            }
            $row.attempted=$false
            Save-Journal $rows
        } catch { $complete=$false; Write-Log "WARN: Rollback error for $($row.rel): $($_.Exception.Message)" }
    }
    if ($complete) { Write-Log 'Rollback verified.'; Safe-RemoveTree $RecoveryDir }
    else { Write-Log "Rollback incomplete; recovery journal and backups retained at $RecoveryDir. Close the app and run Recover.ps1 -RecoverOnly to retry." }
    return $complete
}
$InstallDir=[IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
# Validate the optional extra target before moving any existing journal marker.
if ($DesktopEntry) {
    if (![string]::Equals($DesktopEntry,$RestartExe,[StringComparison]::OrdinalIgnoreCase)) {
        throw 'The desktop entry does not match the running console'
    }
    $DesktopEntry=Resolve-DesktopEntry $DesktopEntry
    if ([IO.Path]::GetDirectoryName($DesktopEntry) -eq $InstallDir) { throw 'Desktop entry already inside installation' }
}
$RecoveryDir=Safe-Child $InstallDir '.state\update-recovery'
$Journal=Safe-Child $RecoveryDir 'journal.json'
$VerifiedJournal=Safe-Child $RecoveryDir 'journal-verified.json'
$PreviousJournal=Safe-Child $RecoveryDir 'journal-previous.json'
$LockPath=Safe-Child $InstallDir '.state\update-recovery.lock'
[OcuUpdateIo]::EnsureDirectory([IO.Path]::GetDirectoryName($LockPath))
Assert-SafePath $LockPath
try { $updateLock=[OcuUpdateIo]::AcquireLock($LockPath) }
catch { Write-Warning 'Another updater or inaccessible update lock; no changes made.'; exit 4 }
try {
Assert-SafePath $LogPath
[OcuUpdateIo]::EnsureDirectory([IO.Path]::GetDirectoryName($LogPath))
Write-Log "Updater started (TargetPid=$TargetPid, InstallDir=$InstallDir)"
if (Test-Path -LiteralPath (Join-Path $InstallDir ".git")) { Write-Log "WARN: InstallDir contains .git; overwrite explicitly allowed; .git preserved." }
# Retire the verified startup handoff while waiting, so another runtime
# cannot start under the update lock. If waiting times out, restore precisely
# the unchanged marker: this invocation has made no installation mutations.
$movedVerified=$false
if (!(Test-Path -LiteralPath $Journal) -and (Test-Path -LiteralPath $VerifiedJournal)) {
    if (Test-Path -LiteralPath $PreviousJournal) { throw 'Conflicting previous update journal; recovery evidence retained' }
    [OcuUpdateIo]::MoveNew($VerifiedJournal,$PreviousJournal)
    $movedVerified=$true
}
# Recover-only is always explicit. A later update will recover first and stop;
# no mixed update is attempted on top of an incomplete rollback.
$deadline=(Get-Date).AddSeconds($TimeoutSec)
while ($true) {
    $mainAlive=if($RecoverOnly){$null}else{Get-Process -Id $TargetPid -ErrorAction SilentlyContinue}
    if (!$mainAlive -and @(Get-InstallExeProcs).Count -eq 0) { break }
    if ((Get-Date) -gt $deadline) {
        if ($movedVerified) { [OcuUpdateIo]::MoveNew($PreviousJournal,$VerifiedJournal) }
        Write-Log 'Timeout waiting for installation processes; no changes.'
        Write-Warning 'Close OCU and retry the update or recovery check.'
        exit 2
    }
    Start-Sleep -Milliseconds 250
}
$ownsRecovery=$false
try {
    # Check after the launcher exits and while the startup-blocking lock is
    # held, just before recovery or replacement can mutate install files.
    $runtimeStatus = Get-UpdateRuntimeStatus $InstallDir
    if ($runtimeStatus -ne 'stopped') {
        if ($movedVerified) { [OcuUpdateIo]::MoveNew($PreviousJournal,$VerifiedJournal) }
        Write-Log "Update blocked: runtime status is $runtimeStatus; no installation files changed."
        Write-Warning 'Close OCU services and consoles, then retry. Update requires a verified stopped runtime.'
        exit 6
    }
    if (Test-Path -LiteralPath $Journal) {
        if (Restore-Journal) { if($RecoverOnly){exit 0}; exit 1 }; exit 3
    }
    if (Test-Path -LiteralPath $PreviousJournal) {
        # An earlier updater may have left an old Recover.ps1 that reports
        # success without checking verified files. Refresh it with this worker
        # before leaving a blocked update, but never replace pending rollback.
        if (!$RecoverOnly) { Write-RecoveryScript }
        if (!(Check-VerifiedJournal $PreviousJournal)) { exit 5 }
        if ($RecoverOnly) {
            [OcuUpdateIo]::MoveNew($PreviousJournal,$VerifiedJournal)
            Write-Log 'Verified installation check passed. Retained journal and backup; retry update.'
            Write-Output 'Verified installation check passed. Retry update.'
            exit 0
        }
        Safe-RemoveTree $RecoveryDir
    } elseif ($RecoverOnly) {
        if (Test-Path -LiteralPath $RecoveryDir) { throw 'Existing recovery directory without journal; inspect it before updating' }
        Write-Log 'No pending rollback or verified installation journal.'
        exit 0
    }
    if (Test-Path -LiteralPath $RecoveryDir) { throw 'Existing recovery directory without journal; inspect it before updating' }
    Assert-SafePath $PayloadDir
    Assert-SafePath $StagingDir
    $root=[IO.Path]::GetFullPath($PayloadDir).TrimEnd('\')+'\'
    $rows=New-Object Collections.Generic.List[object]
    $seen=New-Object 'Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
    # Validate every path and read old/new hashes before the first mutation.
    foreach ($src in @(Tree-Files $PayloadDir)) {
        $rel=$src.FullName.Substring($root.Length)
        if (Test-Preserved $rel) { continue }
        if (!$seen.Add($rel)) { throw 'Duplicate update path' }
        $dst=Safe-Child $InstallDir $rel
        $exists=Test-Path -LiteralPath $dst
        if ($exists -and (Get-Item -LiteralPath $dst -Force).PSIsContainer) { throw 'Update file would replace directory' }
        $oldHash=if($exists){Hash-File $dst}else{''}
        $rows.Add([pscustomobject]@{rel=$rel;existed=$exists;oldHash=$oldHash;newHash=(Hash-File $src.FullName);attempted=$false})
    }
    if ($DesktopEntry) {
        $official=@($rows | Where-Object { $_.rel -eq 'opencomputeruse.exe' })
        if ($official.Count -ne 1) { throw 'Verified update archive has no canonical console' }
        $dst=Resolve-DesktopEntry $DesktopEntry
        $rows.Add([pscustomobject]@{rel=[IO.Path]::GetFileName($dst);desktopEntry=$dst;existed=$true;oldHash=(Hash-File $dst);newHash=$official[0].newHash;attempted=$false})
    }
    if ($rows.Count -eq 0) { throw "No update files" }
    [OcuUpdateIo]::EnsureDirectory($RecoveryDir)
    $ownsRecovery=$true
    foreach ($row in $rows) {
        if (!$row.existed) { continue }
        $dst=Row-Destination $row
        $bak=Row-Backup $row
        [OcuUpdateIo]::EnsureDirectory([IO.Path]::GetDirectoryName($bak))
        Copy-WithRetry $dst $bak
        if ((Hash-File $bak) -ne $row.oldHash) { throw 'Backup checksum mismatch' }
    }
    Write-RecoveryScript
    Save-Journal $rows
    foreach($row in $rows) {
        $src=if($row.desktopEntry){Safe-Child $PayloadDir 'opencomputeruse.exe'}else{Safe-Child $PayloadDir $row.rel}
        $dst=Row-Destination $row
        if ((Hash-File $src) -ne $row.newHash) { throw 'Payload changed after preflight' }
        if ($row.existed) { if ((Hash-File $dst) -ne $row.oldHash) { throw 'Destination changed after preflight' } }
        elseif (Test-Path -LiteralPath $dst) { throw 'Destination appeared after preflight' }
        $row.attempted=$true
        Save-Journal $rows
        [OcuUpdateIo]::EnsureDirectory([IO.Path]::GetDirectoryName($dst))
        Copy-WithRetry $src $dst
        if ((Hash-File $dst) -ne $row.newHash) { throw 'Updated checksum mismatch' }
    }
    # Copy and hash verification completed. Atomically retire the pending marker
    # before launch so the new runtime does not see an incomplete installation.
    # The complete journal remains available for a launch exception.
    [OcuUpdateIo]::MoveNew($Journal,$VerifiedJournal)
    $launchExe=$RestartExe
    $newExe=Safe-Child $InstallDir 'opencomputeruse.exe'
    $oldExe=Safe-Child $InstallDir 'Open Computer Use.exe'
    $legacyExe=Safe-Child $InstallDir 'Gemini MCP.exe'
    if ($DesktopEntry) { $launchExe=Resolve-DesktopEntry $DesktopEntry }
    elseif (Test-Path -LiteralPath $newExe) { $launchExe=$newExe }
    elseif ((!$launchExe -or !(Test-Path -LiteralPath $launchExe)) -and (Test-Path -LiteralPath $oldExe)) { $launchExe=$oldExe }
    elseif ((!$launchExe -or !(Test-Path -LiteralPath $launchExe)) -and (Test-Path -LiteralPath $legacyExe)) { $launchExe=$legacyExe }
    if ($launchExe) {
        Assert-SafePath $launchExe
        if (@($RestartArgs).Count -gt 0) { $launched=Start-Process -FilePath $launchExe -ArgumentList $RestartArgs -WorkingDirectory $InstallDir -PassThru }
        else { $launched=Start-Process -FilePath $launchExe -WorkingDirectory $InstallDir -PassThru }
        if ($null -ne $launched -and $launched.WaitForExit(1000) -and $launched.ExitCode -ne 0) { throw 'Updated console exited immediately with failure' }
    }
    try {
        Write-Log 'Update committed and launch accepted; verified journal and backup retained until the next update re-verifies all new files.'
    } catch { Write-Warning 'Verified recovery evidence retained for inspection.' }
} catch {
    Write-Log "ERROR: Update failed ($($_.Exception.Message)). Recovery evidence retained unless rollback is verified."
    Write-Warning "Update failed: $($_.Exception.Message)"
    if ($ownsRecovery -and (Test-Path -LiteralPath $VerifiedJournal) -and !(Test-Path -LiteralPath $Journal)) {
        [OcuUpdateIo]::MoveNew($VerifiedJournal,$Journal)
    }
    if ($ownsRecovery -and (Test-Path -LiteralPath $Journal)) {
        if (!(Restore-Journal)) { exit 3 }
    } elseif ($ownsRecovery) { Safe-RemoveTree $RecoveryDir }
    exit 1
} finally {
    # Never delete durable recovery data. The only disposable tree is the
    # explicit sibling download staging path, checked against the install.
    if (!$RecoverOnly -and $StagingDir) {
        $stage=[IO.Path]::GetFullPath($StagingDir).TrimEnd('\')
        if ($stage -ne $InstallDir -and !$InstallDir.StartsWith($stage+'\',[StringComparison]::OrdinalIgnoreCase) -and !$stage.StartsWith($InstallDir+'\',[StringComparison]::OrdinalIgnoreCase)) {
            try { Safe-RemoveTree $stage } catch { Write-Log 'Staging cleanup refused; preserved for inspection.' }
        }
    }
}

} finally { $updateLock.Dispose() }
