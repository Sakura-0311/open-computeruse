param(
    [switch]$NoPause
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$stateDir = Join-Path $PSScriptRoot '.state'
$logPath = Join-Path $stateDir 'install.log'
New-Item -ItemType Directory -Force -Path $stateDir | Out-Null

function Write-InstallLog {
    param([string]$Message)
    $stamp = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    $line = "[$stamp] $Message"
    Write-Host $line
    Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8
}

$exitCode = 0
$oldEnvironment = $env:UV_PROJECT_ENVIRONMENT
$oldBrowserPath = $env:PLAYWRIGHT_BROWSERS_PATH

try {
    Set-Content -LiteralPath $logPath -Value '' -Encoding UTF8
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

    $environment = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '.venv'))
    $config = Join-Path $environment 'pyvenv.cfg'
    if (Test-Path -LiteralPath $environment) {
        if ((Get-Item -LiteralPath $environment -Force).Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
            throw 'The V2 environment directory is redirected.'
        }
        if (Test-Path -LiteralPath $config) {
            $settings = Get-Content -LiteralPath $config -Raw
            $pythonHome = [regex]::Match($settings, '(?im)^home\s*=\s*(.+)$').Groups[1].Value.Trim()
            if (-not $pythonHome -or [IO.Path]::GetPathRoot($pythonHome).TrimEnd('\') -eq $pythonHome.TrimEnd('\')) {
                throw 'The existing V2 environment references an unsafe Python installation.'
            }
        }
    }

    $env:UV_PROJECT_ENVIRONMENT = $environment
    Write-InstallLog "步骤 1/2: 同步 Python 依赖（uv sync）..."
    $syncOut = & uv sync --frozen --managed-python --python 3.13 --extra browser --extra ocr --extra capture --link-mode copy 2>&1
    $syncCode = $LASTEXITCODE
    foreach ($line in $syncOut) {
        $text = [string]$line
        Write-Host $text
        Add-Content -LiteralPath $logPath -Value $text -Encoding UTF8
    }
    Write-InstallLog "uv sync 退出码: $syncCode"
    if ($syncCode -ne 0) {
        $exitCode = $syncCode
        throw "uv sync 执行失败（退出码 $syncCode）"
    }

    $env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $PSScriptRoot '.state/playwright'
    $venvPython = Join-Path $environment 'Scripts/python.exe'
    Write-InstallLog "步骤 2/2: 安装 Playwright Chromium..."
    $pwOut = & $venvPython -m playwright install chromium 2>&1
    $pwCode = $LASTEXITCODE
    foreach ($line in $pwOut) {
        $text = [string]$line
        Write-Host $text
        Add-Content -LiteralPath $logPath -Value $text -Encoding UTF8
    }
    Write-InstallLog "playwright install 退出码: $pwCode"
    if ($pwCode -ne 0) {
        $exitCode = $pwCode
        throw "Playwright Chromium 安装失败（退出码 $pwCode）"
    }

    Write-InstallLog "=== 环境安装完成 ==="
} catch {
    if ($exitCode -eq 0) { $exitCode = 1 }
    $errMsg = $_.Exception.Message
    Write-Host ""
    Write-Host "安装失败（退出码 $exitCode）：$errMsg" -ForegroundColor Red
    Write-Host "完整日志已保存到：$logPath" -ForegroundColor Yellow
    Add-Content -LiteralPath $logPath -Value "[ERROR] $errMsg" -Encoding UTF8
    Add-Content -LiteralPath $logPath -Value "[EXIT] $exitCode" -Encoding UTF8
} finally {
    $env:UV_PROJECT_ENVIRONMENT = $oldEnvironment
    $env:PLAYWRIGHT_BROWSERS_PATH = $oldBrowserPath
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
