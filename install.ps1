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
    Write-InstallLog "=== Open Computer Use 环境安装开始 ==="
    Write-InstallLog "目录: $PSScriptRoot"
    Write-InstallLog "PowerShell: $($PSVersionTable.PSVersion)"

    $uvCmd = Get-Command uv -ErrorAction SilentlyContinue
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
        $syncOut = & uv sync --frozen --managed-python --python 3.13 --extra browser --extra ocr --extra capture --link-mode copy 2>&1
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

    [OcuInstallIo]::ValidateTree($browserPath)
    [OcuInstallIo]::ValidateFile($markerPath)
    [OcuInstallIo]::DeleteFile($markerPath)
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
