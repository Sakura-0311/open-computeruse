param(
    [switch]$NoPause
)

$ErrorActionPreference = 'Stop'
$stateDir = Join-Path $PSScriptRoot '.state'
$logPath = Join-Path $stateDir 'install.log'
$markerPath = Join-Path $stateDir 'install-incomplete'
$browserPath = Join-Path $stateDir 'playwright'
$environment = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '.venv'))
$config = Join-Path $environment 'pyvenv.cfg'
$venvPython = Join-Path $environment 'Scripts/python.exe'
$rootPin = $null
$statePin = $null
$browserPin = $null
$logReady = $false
$uvWarmupProcess = $null
$uvWarmupStopwatch = $null
$uvWarmupTimeoutMs = 180000
$uvWarmupHandled = $false

# Use no-follow Win32 handles for every existing component. In particular,
# directory junctions, dangling symlinks, wrong-type leaves and hardlinks
# must be rejected before truncating either installer file. Retain directory
# handles without share-delete to prevent ancestor replacement during writes.
function Initialize-InstallIo {
    Add-Type -TypeDefinition @"
using System;
using System.IO;
using System.Text;
using System.ComponentModel;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
public static class OcuInstallIo {
    [StructLayout(LayoutKind.Sequential)] struct Info {
        public uint Attr,C1,C2,A1,A2,W1,W2,Volume,SizeHigh,SizeLow,Links,IndexHigh,IndexLow;
    }
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern SafeFileHandle CreateFileW(string name,uint access,uint share,IntPtr sec,uint creation,uint flags,IntPtr template);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool GetFileInformationByHandle(SafeFileHandle file,out Info info);
    const uint ReadAttrs=0x80, ShareRead=1, ShareWrite=2, Open=3, OpenAlways=4, NoFollow=0x02200000, Reparse=0x400, Dir=0x10;
    static IOException Error(int code){return new IOException(new Win32Exception(code).Message);}
    static SafeFileHandle OpenChecked(string path,uint access,uint share,bool? directory,bool optional,uint creation,out bool isDirectory) {
        isDirectory=false;
        var h=CreateFileW(path,access,share,IntPtr.Zero,creation,NoFollow,IntPtr.Zero);
        if(h.IsInvalid){int code=Marshal.GetLastWin32Error();h.Dispose();if(optional&&(code==2||code==3))return null;throw Error(code);}
        Info info;
        if(!GetFileInformationByHandle(h,out info)){int code=Marshal.GetLastWin32Error();h.Dispose();throw Error(code);}
        isDirectory=(info.Attr&Dir)!=0;
        if((info.Attr&Reparse)!=0 || (directory.HasValue&&isDirectory!=directory.Value) || (!isDirectory&&info.Links!=1)) {
            h.Dispose();throw new IOException("Redirected, wrong-type or hardlinked installer path refused: "+path);
        }
        return h;
    }
    sealed class Pins : IDisposable {
        readonly List<SafeFileHandle> handles=new List<SafeFileHandle>();
        public bool Complete;
        public void Add(SafeFileHandle h){handles.Add(h);}
        public void Dispose(){for(int i=handles.Count-1;i>=0;i--)handles[i].Dispose();}
    }
    static string LocalPath(string path){string full=Path.GetFullPath(path);if(full.StartsWith(@"\\")||Path.GetPathRoot(full).Length!=3)throw new IOException("Non-local installer path refused");return full;}
    static Pins PinDirectories(string path,bool create,bool required) {
        string full=LocalPath(path);var stack=new Stack<string>();
        for(string d=full;d!=null;d=Path.GetDirectoryName(d))stack.Push(d);
        var pins=new Pins();
        try {
            while(stack.Count>0){
                string d=stack.Pop();bool dir;
                var h=OpenChecked(d,ReadAttrs,ShareRead|ShareWrite,true,true,Open,out dir);
                if(h==null){
                    if(create){Directory.CreateDirectory(d);h=OpenChecked(d,ReadAttrs,ShareRead|ShareWrite,true,false,Open,out dir);}
                    else {if(required)throw new IOException("Missing installer directory: "+d);return pins;}
                }
                pins.Add(h);
            }
            pins.Complete=true;return pins;
        }catch{pins.Dispose();throw;}
    }
    static Pins PinParents(string path,bool required){return PinDirectories(Path.GetDirectoryName(LocalPath(path)),false,required);}
    public static IDisposable PinRequiredDirectory(string path){return PinDirectories(path,false,true);}
    public static IDisposable EnsurePinnedDirectory(string path){return PinDirectories(path,true,true);}
    public static void ValidateDirectory(string path){using(PinDirectories(path,false,false)){} }
    public static void ValidateFile(string path){
        using(var pins=PinParents(path,false)){if(!pins.Complete)return;bool dir;using(OpenChecked(path,ReadAttrs,ShareRead|ShareWrite,false,true,Open,out dir)){} }
    }
    static void ValidateContents(string root,int depth){
        if(depth>128)throw new IOException("Installer tree nesting exceeds the safety limit");
        // Do not recurse through a reparse point; inspect each immediate child
        // with a no-follow handle before enumerating that child directory.
        foreach(string child in Directory.GetFileSystemEntries(root)){
            bool dir;using(OpenChecked(child,ReadAttrs,ShareRead|ShareWrite,null,false,Open,out dir)){
                if(dir)ValidateContents(child,depth+1);
            }
        }
    }
    public static void ValidateTree(string path){using(var pins=PinDirectories(path,false,false)){if(pins.Complete)ValidateContents(path,0);}}
    public static string ReadText(string path){
        using(PinParents(path,true)){bool dir;using(var h=OpenChecked(path,0x80000000|ReadAttrs,ShareRead,false,false,Open,out dir))
        using(var f=new FileStream(h,FileAccess.Read))using(var r=new StreamReader(f,Encoding.UTF8,true))return r.ReadToEnd();}
    }
    public static void WriteText(string path,string text,bool append){
        using(PinParents(path,true)){
            bool dir;using(var h=OpenChecked(path,0x40000000|ReadAttrs,ShareRead,false,false,OpenAlways,out dir))
            using(var f=new FileStream(h,FileAccess.Write)){
                if(append)f.Seek(0,SeekOrigin.End);else f.SetLength(0);
                byte[] bytes=Encoding.UTF8.GetBytes(text);f.Write(bytes,0,bytes.Length);f.Flush(true);
            }
        }
    }
    public static void DeleteFile(string path){
        using(PinParents(path,true)){bool dir;using(OpenChecked(path,ReadAttrs,ShareRead|ShareWrite,false,true,Open,out dir)){}File.Delete(path);}
    }
}
"@
}

function Write-InstallLog {
    param([string]$Message)
    $stamp = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    $line = "[$stamp] $Message"
    Write-Host $line
    [OcuInstallIo]::WriteText($logPath, $line + [Environment]::NewLine, $true)
}

function Stop-InstallUvWarmup {
    if ($null -eq $uvWarmupProcess) { return }
    try {
        $proc = $uvWarmupProcess
        $uvWarmupProcess = $null
        if (-not $proc.HasExited) {
            try {
                $taskkill = Join-Path $env:SystemRoot 'System32\taskkill.exe'
                if (Test-Path -LiteralPath $taskkill -PathType Leaf -and $null -ne $proc.Id) {
                    & $taskkill /PID $proc.Id /T /F 2>&1 | Out-Null
                }
            } catch { }
            try { if (-not $proc.HasExited) { $proc.Kill() } } catch { }
        }
        try { $proc.Dispose() } catch { }
    } catch { }
}

# OCU-UV-WARMUP-FINISH: bounded wait, mirror fallback and cache marker recording.
function Complete-InstallUvWarmup {
    if ($null -eq $uvWarmupProcess) { return }
    try {
        $proc = $uvWarmupProcess
        $candidates = @()
        if ($null -ne $uvWarmupIndexCandidates) { $candidates = @($uvWarmupIndexCandidates) }
        if ($candidates.Count -eq 0) {
            $candidates = @('https://mirrors.ustc.edu.cn/pypi/simple', 'https://pypi.tuna.tsinghua.edu.cn/simple', 'https://pypi.org/simple')
        }
        $attemptIdx = 0
        if ($null -ne $uvWarmupAttemptIndex) { $attemptIdx = [int]$uvWarmupAttemptIndex }

        while ($true) {
            $elapsed = if ($null -ne $uvWarmupStopwatch) { [int]$uvWarmupStopwatch.ElapsedMilliseconds } else { 0 }
            $remaining = [Math]::Max(0, $uvWarmupTimeoutMs - $elapsed)
            if (-not $proc.HasExited -and $remaining -gt 0) {
                [void]$proc.WaitForExit($remaining)
            }
            $proc.Refresh()
            $elapsed = if ($null -ne $uvWarmupStopwatch) { [int]$uvWarmupStopwatch.ElapsedMilliseconds } else { $elapsed }
            $currentIdxUrl = $candidates[[Math]::Min($attemptIdx, $candidates.Count - 1)]

            if (-not $proc.HasExited) {
                Write-InstallLog "警告: 本地 Agent uv 缓存预热超过 180 秒，已终止预热进程树（不影响安装）"
                try {
                    $taskkill = Join-Path $env:SystemRoot 'System32\taskkill.exe'
                    if (Test-Path -LiteralPath $taskkill -PathType Leaf) {
                        & $taskkill /PID $proc.Id /T /F 2>&1 | Out-Null
                    }
                } catch { }
                try { if (-not $proc.HasExited) { $proc.Kill() } } catch { }
                break
            }

            if ($proc.ExitCode -eq 0) {
                Write-InstallLog "本地 Agent uv 缓存预热完成（镜像源 $currentIdxUrl，退出码 0，耗时 $([Math]::Round($elapsed / 1000.0, 1)) 秒）"
                try {
                    $hasIo = ($null -ne ('OcuInstallIo' -as [type]))
                    if ($hasIo -and $uvWarmupIndexStatePath -and $uvWarmupMarkerPath) {
                        $statePinTmp = $null
                        $cachePinTmp = $null
                        try {
                            $stateParent = [IO.Path]::GetDirectoryName($uvWarmupIndexStatePath)
                            if ($stateParent) { $statePinTmp = [OcuInstallIo]::EnsurePinnedDirectory($stateParent) }
                            [OcuInstallIo]::WriteText($uvWarmupIndexStatePath, ($currentIdxUrl + "`n"), $false)
                        } finally { if ($statePinTmp) { $statePinTmp.Dispose() } }
                        try {
                            $cacheParent = [IO.Path]::GetDirectoryName($uvWarmupMarkerPath)
                            if ($cacheParent) { $cachePinTmp = [OcuInstallIo]::EnsurePinnedDirectory($cacheParent) }
                            $markerBody = "open-computeruse --help`r`npreparedAtUtc=" + [DateTime]::UtcNow.ToString('O') + "`r`nindexUrl=" + $currentIdxUrl + "`r`n"
                            [OcuInstallIo]::WriteText($uvWarmupMarkerPath, $markerBody, $false)
                        } finally { if ($cachePinTmp) { $cachePinTmp.Dispose() } }
                    }
                } catch {
                    Write-InstallLog ("提示: 记录本地 Agent 预热标记失败（不影响后续使用）: " + $_.Exception.Message)
                }
                break
            }

            Write-InstallLog "警告: 本地 Agent uv 缓存预热镜像源 $currentIdxUrl 退出码 $($proc.ExitCode)（已忽略，不影响安装）"
            $nextIdx = $attemptIdx + 1
            $remAfter = [int]($uvWarmupTimeoutMs - $elapsed)
            $isRealProc = ($proc.GetType().FullName -eq 'System.Diagnostics.Process')
            if ($null -eq $uvxSource -or $nextIdx -ge $candidates.Count -or $remAfter -lt 2000 -or -not $isRealProc) {
                break
            }

            try { $proc.Dispose() } catch { }
            $attemptIdx = $nextIdx
            $uvWarmupAttemptIndex = $attemptIdx
            $nextIndexUrl = $candidates[$attemptIdx]
            Write-InstallLog "本地 Agent uv 缓存预热切换镜像源重试: $nextIndexUrl"
            $oldIdx = $env:UV_DEFAULT_INDEX
            $oldIdxUrl = $env:UV_INDEX_URL
            $oldExcl = $env:UV_EXCLUDE
            $oldOvr = $env:UV_OVERRIDE
            $oldConc = $env:UV_CONCURRENT_DOWNLOADS
            try {
                $env:UV_DEFAULT_INDEX = $nextIndexUrl
                $env:UV_INDEX_URL = $null
                $env:UV_EXCLUDE = $null
                if ($uvWarmupOverridesPath) { $env:UV_OVERRIDE = $uvWarmupOverridesPath }
                $env:UV_CONCURRENT_DOWNLOADS = '50'
                $proc = Start-Process -FilePath $uvxSource -ArgumentList @('--from', 'open-computeruse', 'open-computeruse', '--help') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -ErrorAction Stop
                $uvWarmupProcess = $proc
            } finally {
                $env:UV_DEFAULT_INDEX = $oldIdx
                $env:UV_INDEX_URL = $oldIdxUrl
                $env:UV_EXCLUDE = $oldExcl
                $env:UV_OVERRIDE = $oldOvr
                $env:UV_CONCURRENT_DOWNLOADS = $oldConc
            }
        }
    } catch {
        try { Write-InstallLog "警告: 本地 Agent uv 缓存预热结果记录失败（已忽略，不影响安装）: $($_.Exception.Message)" } catch { }
        try { if (-not $uvWarmupProcess.HasExited) { $uvWarmupProcess.Kill() } } catch { }
        try {
            $taskkill = Join-Path $env:SystemRoot 'System32\taskkill.exe'
            if (Test-Path -LiteralPath $taskkill -PathType Leaf -and $null -ne $uvWarmupProcess.Id) {
                & $taskkill /PID $uvWarmupProcess.Id /T /F 2>&1 | Out-Null
            }
        } catch { }
    } finally {
        try { $uvWarmupProcess.Dispose() } catch { }
    }
}
# OCU-UV-WARMUP-FINISH-END

$exitCode = 0
$oldEnvironment = $env:UV_PROJECT_ENVIRONMENT
$oldBrowserPath = $env:PLAYWRIGHT_BROWSERS_PATH

try {
    Initialize-InstallIo
    if ([IO.Path]::GetFullPath($PSScriptRoot).TrimEnd('\') -eq [IO.Path]::GetPathRoot($PSScriptRoot).TrimEnd('\')) {
        throw 'Refusing to install at a drive root.'
    }
    $rootPin = [OcuInstallIo]::PinRequiredDirectory($PSScriptRoot)
    Set-Location -LiteralPath $PSScriptRoot
    # Complete read-only preflight of every installer destination before even
    # creating .state or writing the first marker/log byte.
    [OcuInstallIo]::ValidateDirectory($stateDir)
    [OcuInstallIo]::ValidateFile($markerPath)
    [OcuInstallIo]::ValidateFile($logPath)
    [OcuInstallIo]::ValidateTree($browserPath)
    [OcuInstallIo]::ValidateTree($environment)
    [OcuInstallIo]::ValidateFile($config)
    [OcuInstallIo]::ValidateFile($venvPython)
    if (Test-Path -LiteralPath $config -PathType Leaf) {
        $settings = [OcuInstallIo]::ReadText($config)
        $pythonHome = [regex]::Match($settings, '(?im)^home\s*=\s*(.+)$').Groups[1].Value.Trim()
        if (-not $pythonHome -or $pythonHome -notmatch '^[A-Za-z]:[\\/]' -or [IO.Path]::GetPathRoot($pythonHome).TrimEnd('\','/') -eq $pythonHome.TrimEnd('\','/')) {
            throw 'The existing V2 environment references an unsafe Python installation.'
        }
    }
    $statePin = [OcuInstallIo]::EnsurePinnedDirectory($stateDir)
    [OcuInstallIo]::WriteText($markerPath, 'Environment setup in progress' + [Environment]::NewLine, $false)
    [OcuInstallIo]::WriteText($logPath, '', $false)
    $logReady = $true
    Write-InstallLog "=== opencomputeruse 环境安装开始 ==="
    Write-InstallLog "目录: $PSScriptRoot"
    Write-InstallLog "PowerShell: $($PSVersionTable.PSVersion)"

    $uvCmd = Get-Command uv -ErrorAction SilentlyContinue
    if (-not $uvCmd) {
        $uvCandidates = New-Object System.Collections.Generic.List[string]
        if ($env:USERPROFILE) {
            $uvCandidates.Add((Join-Path $env:USERPROFILE '.local\bin\uv.exe'))
            $uvCandidates.Add((Join-Path $env:USERPROFILE '.cargo\bin\uv.exe'))
        }
        $localDataRoot = [Environment]::GetFolderPath('LocalApplicationData')
        if ($localDataRoot) {
            $uvCandidates.Add((Join-Path $localDataRoot 'Microsoft\WinGet\Links\uv.exe'))
        }
        foreach ($regTarget in @('User', 'Machine')) {
            try {
                $regPath = [Environment]::GetEnvironmentVariable('Path', $regTarget)
                if ($regPath) {
                    foreach ($dir in ([Environment]::ExpandEnvironmentVariables($regPath) -split ';')) {
                        $cleanDir = $dir.Trim().Trim('"')
                        if ($cleanDir) { $uvCandidates.Add((Join-Path $cleanDir 'uv.exe')) }
                    }
                }
            } catch { }
        }
        foreach ($cand in $uvCandidates) {
            if ($cand -and (Test-Path -LiteralPath $cand -PathType Leaf)) {
                $candDir = Split-Path -Parent $cand
                $env:PATH = "$candDir;$env:PATH"
                $uvCmd = Get-Command uv -ErrorAction SilentlyContinue
                break
            }
        }
    }
    if ($uvCmd) {
        Write-InstallLog "uv: $($uvCmd.Source)"
    } else {
        Write-InstallLog "uv: 未在 PATH 中找到"
        throw "未找到 uv 命令，请先安装 uv（例如 winget install astral-sh.uv）。"
    }

    $env:UV_PROJECT_ENVIRONMENT = $environment
    Write-InstallLog "步骤 1/2: 同步 Python 依赖（uv sync）..."
    # Native stderr is informational for uv and Playwright. WinPS 5.1 turns
    # redirected stderr into ErrorRecords under Stop, so use Continue narrowly
    # and judge the actual process exit status.
    $savedEap = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        $global:LASTEXITCODE = $null
        $syncOut = & uv sync --frozen --managed-python --python 3.13 --extra browser --extra ocr --extra capture --extra streaming --link-mode copy 2>&1
        $syncCode = $LASTEXITCODE
    } finally { $ErrorActionPreference = $savedEap }
    foreach ($line in $syncOut) {
        $text = [string]$line
        Write-Host $text
        [OcuInstallIo]::WriteText($logPath, $text + [Environment]::NewLine, $true)
    }
    if ($null -eq $syncCode) { throw "uv did not return a process exit code" }
    Write-InstallLog "uv sync 退出码: $syncCode"
    if ($syncCode -ne 0) {
        $exitCode = $syncCode
        throw "uv sync 执行失败（退出码 $syncCode）"
    }

    # OCU-UV-WARMUP-START: run concurrently with the remaining installation steps.
    # A missing/broken uvx or a network error is logged and deliberately ignored.
    $uvWarmupTimeoutMs = 180000
    $uvWarmupAttemptIndex = 0
    $isZhCnLocale = [System.Globalization.CultureInfo]::CurrentUICulture.Name -like 'zh-CN*'
    $uvWarmupIndexCandidates = if ($isZhCnLocale) {
        @('https://mirrors.ustc.edu.cn/pypi/simple', 'https://pypi.tuna.tsinghua.edu.cn/simple', 'https://pypi.org/simple')
    } else {
        @('https://pypi.org/simple', 'https://mirrors.ustc.edu.cn/pypi/simple', 'https://pypi.tuna.tsinghua.edu.cn/simple')
    }
    $uvUserIndexPref = if ($env:UV_DEFAULT_INDEX) { $env:UV_DEFAULT_INDEX } elseif ($env:UV_INDEX_URL) { $env:UV_INDEX_URL } else { $null }
    if ($uvUserIndexPref -and ($uvWarmupIndexCandidates -notcontains $uvUserIndexPref)) {
        $uvWarmupIndexCandidates = @($uvUserIndexPref) + $uvWarmupIndexCandidates
    }
    $uvWarmupStateDir = if ($env:GEMINI_MCP_STATE_DIR) { $env:GEMINI_MCP_STATE_DIR } else { Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'OpenComputerUse' }
    $uvWarmupOverridesPath = Join-Path $uvWarmupStateDir 'local-agent-uv-overrides.txt'
    $uvWarmupIndexStatePath = Join-Path $uvWarmupStateDir 'local-agent-uv-index.txt'
    $uvWarmupMarkerPath = $null
    try {
        $uvxCmd = Get-Command uvx -ErrorAction Stop
        $uvxSource = $uvxCmd.Source
        if (-not [string]::IsNullOrWhiteSpace($uvxSource) -and (Test-Path -LiteralPath $uvxSource -PathType Leaf)) {
            $uvWarmupCacheDir = $env:UV_CACHE_DIR
            if (-not $uvWarmupCacheDir) {
                $uvSiblingDir = Split-Path -Parent $uvxSource
                $uvBinCandidate = Join-Path $uvSiblingDir 'uv.exe'
                if (Test-Path -LiteralPath $uvBinCandidate -PathType Leaf) {
                    $cacheOut = & $uvBinCandidate cache dir 2>$null
                    if ($LASTEXITCODE -eq 0 -and $cacheOut) { $uvWarmupCacheDir = ([string]($cacheOut | Select-Object -First 1)).Trim() }
                }
            }
            if (-not $uvWarmupCacheDir) { $uvWarmupCacheDir = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'uv\cache' }
            $uvWarmupMarkerPath = Join-Path $uvWarmupCacheDir '.ocu-open-computeruse-warmup-v1'
            $uvWarmupOverridesPin = $null
            try {
                $uvWarmupOverridesPin = [OcuInstallIo]::EnsurePinnedDirectory($uvWarmupStateDir)
                [OcuInstallIo]::WriteText($uvWarmupOverridesPath, ("opencv-python; python_version < `"0`"`n"), $false)
            } catch {
                Write-InstallLog ("提示: 本地 Agent uv 覆盖配置预写入跳过: " + $_.Exception.Message)
            } finally {
                if ($uvWarmupOverridesPin) { $uvWarmupOverridesPin.Dispose() }
            }

            $uvWarmupSkipReady = $false
            if ($null -ne $uvWarmupMarkerPath -and (Test-Path -LiteralPath $uvWarmupMarkerPath -PathType Leaf -ErrorAction SilentlyContinue) -and (Test-Path -LiteralPath $uvWarmupIndexStatePath -PathType Leaf -ErrorAction SilentlyContinue)) {
                try {
                    $markerText = [IO.File]::ReadAllText($uvWarmupMarkerPath, [Text.Encoding]::UTF8)
                    $mIdx = [regex]::Match($markerText, '(?m)^indexUrl=(.+)$')
                    $recordedIdx = ([string](Get-Content -LiteralPath $uvWarmupIndexStatePath -Raw -Encoding UTF8 -ErrorAction Stop)).Trim()
                    if ($mIdx.Success -and -not [string]::IsNullOrWhiteSpace($mIdx.Groups[1].Value) -and $recordedIdx) {
                        $uvWarmupSkipReady = [string]::Equals($mIdx.Groups[1].Value.Trim(), $recordedIdx, [StringComparison]::OrdinalIgnoreCase)
                    }
                } catch { $uvWarmupSkipReady = $false }
            }
            if ($uvWarmupSkipReady) {
                Write-InstallLog "本地 Agent uv 缓存已预热（缓存标记与索引记录一致），跳过重复预热"
            } else {
                if ($null -ne $uvWarmupMarkerPath -and (Test-Path -LiteralPath $uvWarmupMarkerPath -PathType Leaf -ErrorAction SilentlyContinue)) {
                    Write-InstallLog "提示: 检测到旧版或不匹配的预热标记（缺少一致的 indexUrl 记录），重新执行预热以对齐缓存与索引"
                }
                $oldWarmupIdx = $env:UV_DEFAULT_INDEX
                $oldWarmupIdxUrl = $env:UV_INDEX_URL
                $oldWarmupExcl = $env:UV_EXCLUDE
                $oldWarmupOvr = $env:UV_OVERRIDE
                $oldWarmupConc = $env:UV_CONCURRENT_DOWNLOADS
                try {
                    $env:UV_DEFAULT_INDEX = $uvWarmupIndexCandidates[0]
                    $env:UV_INDEX_URL = $null
                    $env:UV_EXCLUDE = $null
                    if ($uvWarmupOverridesPath) { $env:UV_OVERRIDE = $uvWarmupOverridesPath }
                    $env:UV_CONCURRENT_DOWNLOADS = '50'
                    $uvWarmupProcess = Start-Process -FilePath $uvxSource -ArgumentList @('--from', 'open-computeruse', 'open-computeruse', '--help') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -ErrorAction Stop
                    $uvWarmupStopwatch = [Diagnostics.Stopwatch]::StartNew()
                    Write-InstallLog "本地 Agent uv 缓存预热已在后台启动（PID: $($uvWarmupProcess.Id)，镜像源 $($uvWarmupIndexCandidates[0])，上限 180 秒）"
                } finally {
                    $env:UV_DEFAULT_INDEX = $oldWarmupIdx
                    $env:UV_INDEX_URL = $oldWarmupIdxUrl
                    $env:UV_EXCLUDE = $oldWarmupExcl
                    $env:UV_OVERRIDE = $oldWarmupOvr
                    $env:UV_CONCURRENT_DOWNLOADS = $oldWarmupConc
                }
            }
        } else {
            Write-InstallLog "警告: 未找到 uvx 绝对路径，跳过本地 Agent 缓存预热；不影响安装"
        }
    } catch {
        $uvWarmupProcess = $null
        Write-InstallLog "警告: 本地 Agent uv 缓存预热启动失败（已忽略，不影响安装）: $($_.Exception.Message)"
    }
    # OCU-UV-WARMUP-START-END

    # uv ran as a subprocess: inspect the browser destination and interpreter
    # again before any browser-cache creation or Python execution.
    [OcuInstallIo]::ValidateTree($browserPath)
    [OcuInstallIo]::ValidateTree($environment)
    [OcuInstallIo]::ValidateFile($venvPython)
    if (!(Test-Path -LiteralPath $venvPython -PathType Leaf)) { throw "Python interpreter was not created" }
    $browserPin = [OcuInstallIo]::EnsurePinnedDirectory($browserPath)
    $env:PLAYWRIGHT_BROWSERS_PATH = $browserPath
    Write-InstallLog "步骤 2/2: 安装 Playwright Chromium..."
    try {
        $ErrorActionPreference = "Continue"
        $global:LASTEXITCODE = $null
        $pwOut = & $venvPython -m playwright install chromium 2>&1
        $pwCode = $LASTEXITCODE
    } finally { $ErrorActionPreference = $savedEap }
    foreach ($line in $pwOut) {
        $text = [string]$line
        Write-Host $text
        [OcuInstallIo]::WriteText($logPath, $text + [Environment]::NewLine, $true)
    }
    if ($null -eq $pwCode) { throw "Playwright did not return a process exit code" }
    Write-InstallLog "playwright install 退出码: $pwCode"
    if ($pwCode -ne 0) {
        $exitCode = $pwCode
        throw "Playwright Chromium 安装失败（退出码 $pwCode）"
    }

    $identityPath = Join-Path $stateDir 'ssh-v2\id_ed25519'
    if (Test-Path -LiteralPath $identityPath -PathType Leaf) {
        try {
            [OcuInstallIo]::ValidateFile($identityPath)
            $acl = Get-Acl -LiteralPath $identityPath
            $acl.SetAccessRuleProtection($true, $false)
            foreach ($rule in @($acl.Access)) { [void]$acl.RemoveAccessRuleSpecific($rule) }
            $currentUserSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
            $systemSid = New-Object System.Security.Principal.SecurityIdentifier('S-1-5-18')
            $acl.SetAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule(
                $currentUserSid, [System.Security.AccessControl.FileSystemRights]::FullControl,
                [System.Security.AccessControl.AccessControlType]::Allow)))
            $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule(
                $systemSid, [System.Security.AccessControl.FileSystemRights]::Read,
                [System.Security.AccessControl.AccessControlType]::Allow)))
            Set-Acl -LiteralPath $identityPath -AclObject $acl
            Write-InstallLog "已收紧隧道身份文件 ACL（禁用继承，仅保留当前用户完全控制与 SYSTEM 读取）。"
        } catch {
            Write-InstallLog "警告：收紧隧道身份文件 ACL 失败：$($_.Exception.Message)"
        }
    }

    [OcuInstallIo]::ValidateTree($browserPath)
    [OcuInstallIo]::ValidateFile($markerPath)
    [OcuInstallIo]::DeleteFile($markerPath)
    Complete-InstallUvWarmup
    $uvWarmupHandled = $true
    Write-InstallLog "=== 环境安装完成 ==="
} catch {
    if ($exitCode -eq 0) { $exitCode = 1 }
    $errMsg = $_.Exception.Message
    Write-Host ""
    Write-Host "安装失败（退出码 $exitCode）：$errMsg" -ForegroundColor Red
    if ($logReady) {
        try {
            [OcuInstallIo]::WriteText($logPath, "[ERROR] $errMsg" + [Environment]::NewLine + "[EXIT] $exitCode" + [Environment]::NewLine, $true)
            Write-Host "Install log: $logPath" -ForegroundColor Yellow
        } catch {
            Write-Host 'Install log not written: its path is no longer safe.' -ForegroundColor Yellow
        }
    } else {
        Write-Host 'Install log not written: destination preflight or initialization failed.' -ForegroundColor Yellow
    }
} finally {
    # Prewarm has its own timeout/catch and never changes the installer exit code.
    # On installer failure, terminate background warmup immediately so exit never stalls.
    if (-not $uvWarmupHandled) {
        if ($exitCode -ne 0) { Stop-InstallUvWarmup }
        else { Complete-InstallUvWarmup }
    }
    $env:UV_PROJECT_ENVIRONMENT = $oldEnvironment
    $env:PLAYWRIGHT_BROWSERS_PATH = $oldBrowserPath
    if ($browserPin) { $browserPin.Dispose() }
    if ($statePin) { $statePin.Dispose() }
    if ($rootPin) { $rootPin.Dispose() }
}

if ($exitCode -ne 0 -and -not $NoPause) {
    Write-Host ""
    try {
        [void](Read-Host '安装出错，请查看上方信息或 install.log；按回车键关闭窗口')
    } catch {
        # Ignore non-interactive stdin errors.
    }
}
exit $exitCode
