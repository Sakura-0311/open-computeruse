param(
    [string]$Version,
    [string]$ProjectName = 'Open-Computer-Use',
    [string]$OutputDir,
    [string[]]$Locales = @('zh-CN', 'zh-TW', 'en-US', 'ja-JP', 'ko-KR', 'fr-FR', 'de-DE', 'it-IT', 'ru-RU')
)

$ErrorActionPreference = 'Stop'

$SupportedLocales = @('zh-CN', 'zh-TW', 'en-US', 'ja-JP', 'ko-KR', 'fr-FR', 'de-DE', 'it-IT', 'ru-RU')
$ResolvedLocales = New-Object System.Collections.Generic.List[string]
foreach ($item in $Locales) {
    foreach ($part in ($item -split ',')) {
        $trimmed = $part.Trim()
        if (-not $trimmed) { continue }
        $canonical = $SupportedLocales | Where-Object { $_.Equals($trimmed, [System.StringComparison]::OrdinalIgnoreCase) } | Select-Object -First 1
        if (-not $canonical) {
            throw "Unsupported locale '$trimmed'. Supported locales: $($SupportedLocales -join ', ')"
        }
        if (-not ($ResolvedLocales -contains $canonical)) {
            $ResolvedLocales.Add($canonical)
        }
    }
}
if ($ResolvedLocales.Count -eq 0) {
    throw 'At least one locale must be specified via -Locales.'
}

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$PyProjectPath = Join-Path $RepoRoot 'pyproject.toml'
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$Utf8Bom = New-Object System.Text.UTF8Encoding($true)

if (-not $Version) {
    if (-not (Test-Path -LiteralPath $PyProjectPath)) {
        throw "pyproject.toml not found at $PyProjectPath"
    }
    $pyProjectText = [System.IO.File]::ReadAllText($PyProjectPath, $Utf8NoBom)
    $match = [regex]::Match($pyProjectText, '(?m)^\s*version\s*=\s*"([^"]+)"')
    if (-not $match.Success) {
        throw 'Could not parse version from pyproject.toml'
    }
    $Version = $match.Groups[1].Value.Trim()
}

$SafeVersion = $Version.TrimStart('v', 'V')
if (-not $OutputDir) {
    $OutputDir = Join-Path $RepoRoot 'dist'
}
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null

# Explicit allowlist of runtime directories and root files
$IncludeDirs = @('src', 'desktop', 'extension', 'native_host', 'scripts')
# Explicit allowlist of user-facing docs (excludes internal POCs, baselines, and dev logs).
$IncludeDocDirs = @('docs/locales')
$IncludeDocFiles = @(
    'docs/browser-tabs-v3.7.1.md',
    'docs/console-preauthorization-3.9.md',
    'docs/dsh-host-companion.md',
    'docs/egolite-optional-v3.7.1.md',
    'docs/FULL_ACCESS_TUNNEL_GUIDE.md',
    'docs/local-agents-v3.4.0.md',
    'docs/multi-interface-upgrade-notes.md',
    'docs/SHARED_PUBLIC_TUNNEL_SETUP.md',
    'docs/sidekick-v3.8.0.md',
    'docs/voice-routing-v3.8.0.md'
)
$IncludeFiles = @(
    'LICENSE',
    'pyproject.toml',
    'uv.lock',
    'install.ps1',
    'uninstall.ps1',
    'start.cmd',
    'start-public.cmd',
    'start-public.py',
    'tunnel.ps1',
    'policy_loader.py',
    'config.example.toml',
    'mcp-endpoint.example.json',
    'README_EN.md',
    'server.json',
    'glama.json',
    'smithery.yaml',
    'llms.txt',
    'opencomputeruse.exe'
)

# Strict denylist for secrets, local state, caches, and build artifacts
$ExcludedDirNames = @(
    '.git', '.venv', '.venv-external-attempt', '.state', '.pytest_cache',
    '__pycache__', 'dist', 'work', 'bin', 'obj', 'node_modules'
)
$ExcludedFileNames = @(
    '.env', 'policy.json', 'mcp-endpoint.json', 'oauth-clients.json', 'oauth-access-tokens.json', 'tunnel-extension.json', 'known_hosts'
)
$ExcludedExtensions = @(
    '.pyc', '.pyo', '.log', '.dpapi', '.key', '.pem', '.sqlite', '.sqlite3', '.db', '.db-wal', '.db-shm', '.tmp'
)

function Get-Sha256([string]$Path) {
    # .NET hashing instead of Get-FileHash: Windows PowerShell 5.1 can lose its
    # module path when spawned from pwsh, and this must work in either host.
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $stream = [System.IO.File]::OpenRead($Path)
        try {
            return ([System.BitConverter]::ToString($sha.ComputeHash($stream)) -replace '-', '').ToLowerInvariant()
        } finally { $stream.Dispose() }
    } finally { $sha.Dispose() }
}

function Test-ExcludedFile([System.IO.FileInfo]$File) {
    if ($ExcludedFileNames -contains $File.Name) { return $true }
    if ($File.Name -like 'id_ed25519*' -or $File.Name -like 'id_rsa*') { return $true }
    if ($ExcludedExtensions -contains $File.Extension.ToLowerInvariant()) { return $true }
    return $false
}

function Copy-FilteredTree([string]$SourceDir, [string]$DestDir) {
    New-Item -ItemType Directory -Force -Path $DestDir | Out-Null
    foreach ($entry in Get-ChildItem -LiteralPath $SourceDir -Force) {
        if ($entry.PSIsContainer) {
            if ($ExcludedDirNames -contains $entry.Name) { continue }
            Copy-FilteredTree -SourceDir $entry.FullName -DestDir (Join-Path $DestDir $entry.Name)
        } else {
            if (Test-ExcludedFile $entry) { continue }
            Copy-Item -LiteralPath $entry.FullName -Destination (Join-Path $DestDir $entry.Name) -Force
        }
    }
}

function Convert-MarkdownToQuickStart([string]$MarkdownText) {
    $lines = New-Object System.Collections.Generic.List[string]
    foreach ($raw in ($MarkdownText -split "`r?`n")) {
        $line = $raw.TrimEnd()
        if ($line -match '^```') { continue }
        $line = [regex]::Replace($line, '^#{1,6}\s*', '')
        $line = [regex]::Replace($line, '^>\s*', '')
        $line = $line -replace '\*\*([^*]+)\*\*', '$1'
        $lines.Add($line)
    }
    return (($lines.ToArray()) -join "`r`n").Trim() + "`r`n"
}

$StagingRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("ocu-release-" + [System.Guid]::NewGuid().ToString('N'))
$BaseDir = Join-Path $StagingRoot 'base'

try {
    New-Item -ItemType Directory -Force -Path $BaseDir | Out-Null

    foreach ($dirName in $IncludeDirs) {
        $srcDir = Join-Path $RepoRoot $dirName
        if (Test-Path -LiteralPath $srcDir) {
            Copy-FilteredTree -SourceDir $srcDir -DestDir (Join-Path $BaseDir $dirName)
        }
    }

    foreach ($docDir in $IncludeDocDirs) {
        $srcDocDir = Join-Path $RepoRoot $docDir
        if (Test-Path -LiteralPath $srcDocDir) {
            Copy-FilteredTree -SourceDir $srcDocDir -DestDir (Join-Path $BaseDir $docDir)
        }
    }

    foreach ($docFile in $IncludeDocFiles) {
        $srcDocFile = Join-Path $RepoRoot $docFile
        if (Test-Path -LiteralPath $srcDocFile -PathType Leaf) {
            $dstDocFile = Join-Path $BaseDir $docFile
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dstDocFile) | Out-Null
            Copy-Item -LiteralPath $srcDocFile -Destination $dstDocFile -Force
        }
    }

    foreach ($fileName in $IncludeFiles) {
        $srcFile = Join-Path $RepoRoot $fileName
        if (Test-Path -LiteralPath $srcFile) {
            $item = Get-Item -LiteralPath $srcFile -Force
            if (-not (Test-ExcludedFile $item)) {
                Copy-Item -LiteralPath $srcFile -Destination (Join-Path $BaseDir $fileName) -Force
            }
        }
    }

    # Package the optional DSH Host bridge from the local, reviewed package only.
    # It ships inside each Windows ZIP and is not automatically installed.
    $dshSource = Join-Path $RepoRoot 'dsh_host'
    $dshManifest = Join-Path $dshSource 'package.json'
    if (-not (Test-Path -LiteralPath $dshManifest -PathType Leaf)) {
        throw 'Missing optional DSH Host plugin package'
    }
    $dshMeta = Get-Content -LiteralPath $dshManifest -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($dshMeta.version -ne $SafeVersion) { throw 'DSH Host package version mismatch' }
    if (-not $dshMeta.files -or @($dshMeta.files).Count -lt 1) {
        throw 'DSH Host package requires an explicit files allowlist'
    }
    if (-not (Test-Path -LiteralPath (Join-Path $RepoRoot 'opencomputeruse.exe') -PathType Leaf)) {
        throw "Missing required console binary 'opencomputeruse.exe'. Run desktop/build.ps1 before packaging release ZIPs."
    }
    $dshTarget = Join-Path $BaseDir 'dsh_host'
    New-Item -ItemType Directory -Force -Path $dshTarget | Out-Null
    $npm = Get-Command npm.cmd -ErrorAction Stop
    $packedJson = & $npm.Source pack --offline --ignore-scripts --json --pack-destination $dshTarget $dshSource
    if ($LASTEXITCODE -ne 0) { throw 'DSH Host package build failed' }
    $packed = @(($packedJson | Out-String) | ConvertFrom-Json)
    if ($packed.Count -ne 1 -or $packed[0].name -ne $dshMeta.name -or $packed[0].version -ne $SafeVersion -or
        $packed[0].filename -notmatch '^[A-Za-z0-9._-]+[.]tgz$') {
        throw 'Unexpected DSH Host package identity'
    }
    foreach ($file in $packed[0].files) {
        if ($file.path -match '(?i)(^|/)([.]git|[.]state|node_modules|tests?|fixtures?|[.]env)(/|$)|[.](log|dpapi|key|pem|sqlite|db)$') {
            throw "Unexpected private or development file in DSH Host package: $($file.path)"
        }
    }
    $dshZip = Join-Path $dshTarget $packed[0].filename
    if (-not (Test-Path -LiteralPath $dshZip -PathType Leaf)) { throw 'DSH Host tarball was not created' }
    $dshHash = Get-Sha256 $dshZip
    [System.IO.File]::WriteAllText("$dshZip.sha256", "$dshHash  $($packed[0].filename)`n", $Utf8NoBom)
    Write-Output "Built optional DSH Host plugin: $($packed[0].filename) ($dshHash)"

    $BuiltArchives = New-Object System.Collections.Generic.List[string]

    function New-ReleasePackage([string]$packageFolderName, [string]$zipName, [string]$locale, [string]$readmeText, [string]$quickStartText) {
        $packageDir = Join-Path $StagingRoot $packageFolderName
        New-Item -ItemType Directory -Force -Path $packageDir | Out-Null
        Copy-Item -Path (Join-Path $BaseDir '*') -Destination $packageDir -Recurse -Force

        $packageLocaleJson = "{`n  `"schema_version`": 1,`n  `"locale`": `"$locale`"`n}`n"
        [System.IO.File]::WriteAllText((Join-Path $packageDir 'package-locale.json'), $packageLocaleJson, $Utf8NoBom)
        [System.IO.File]::WriteAllText((Join-Path $packageDir 'README.md'), $readmeText, $Utf8NoBom)
        [System.IO.File]::WriteAllText((Join-Path $packageDir 'QuickStart.txt'), $quickStartText, $Utf8Bom)

        $zipPath = Join-Path $OutputDir $zipName
        $shaPath = "$zipPath.sha256"
        if (Test-Path -LiteralPath $zipPath) { Remove-Item -LiteralPath $zipPath -Force }
        if (Test-Path -LiteralPath $shaPath) { Remove-Item -LiteralPath $shaPath -Force }

        Compress-Archive -Path $packageDir -DestinationPath $zipPath -CompressionLevel Optimal -Force

        $hash = Get-Sha256 $zipPath
        $shaLine = "$hash  $zipName"
        [System.IO.File]::WriteAllText($shaPath, "$shaLine`n", $Utf8NoBom)
        $BuiltArchives.Add($zipName)
        Write-Output "Built release archive [$locale]: $zipPath ($hash)"

        Remove-Item -LiteralPath $packageDir -Recurse -Force -ErrorAction SilentlyContinue
    }

    foreach ($locale in $ResolvedLocales) {
        $localeDocPath = Join-Path $RepoRoot (Join-Path 'docs\locales' "README.$locale.md")
        if (-not (Test-Path -LiteralPath $localeDocPath)) {
            throw "Missing localized doc for '$locale' at $localeDocPath"
        }
        $readmeText = [System.IO.File]::ReadAllText($localeDocPath, $Utf8NoBom)
        $readmeText = [regex]::Replace($readmeText, '\(v\d+\.\d+\.\d+(?:[-+][^)]+)?\)', "(v$SafeVersion)")
        $quickStartText = Convert-MarkdownToQuickStart $readmeText

        New-ReleasePackage "$ProjectName-v$SafeVersion-win64-$locale" "$ProjectName-v$SafeVersion-win64-$locale.zip" `
            $locale $readmeText $quickStartText
    }

    # The default archive mirrors the Simplified Chinese package under a locale-free name.
    if ($ResolvedLocales -contains 'zh-CN') {
        $zhDocPath = Join-Path $RepoRoot 'docs\locales\README.zh-CN.md'
        $zhReadme = [System.IO.File]::ReadAllText($zhDocPath, $Utf8NoBom)
        $zhReadme = [regex]::Replace($zhReadme, '\(v\d+\.\d+\.\d+(?:[-+][^)]+)?\)', "(v$SafeVersion)")
        New-ReleasePackage "$ProjectName-v$SafeVersion-win64" "$ProjectName-v$SafeVersion-win64.zip" `
            'zh-CN' $zhReadme (Convert-MarkdownToQuickStart $zhReadme)
    }

    # Build unified SHA256SUMS.txt covering all built locale ZIPs + Python packages in OutputDir
    $sumLines = New-Object System.Collections.Generic.List[string]
    $sumTargets = Get-ChildItem -LiteralPath $OutputDir -File | Where-Object {
        ($_.Name -like "$ProjectName-v$SafeVersion-win64-*.zip") -or
        ($_.Name -eq "$ProjectName-v$SafeVersion-win64.zip") -or
        ($_.Extension -eq '.whl') -or
        ($_.Name -like '*.tar.gz')
    } | Sort-Object Name

    foreach ($artifact in $sumTargets) {
        $artifactHash = Get-Sha256 $artifact.FullName
        $sumLines.Add("$artifactHash  $($artifact.Name)")
    }

    $SumsPath = Join-Path $OutputDir 'SHA256SUMS.txt'
    [System.IO.File]::WriteAllText($SumsPath, (($sumLines.ToArray()) -join "`n") + "`n", $Utf8NoBom)
    Write-Output "SHA256SUMS.txt updated ($($sumLines.Count) artifacts): $SumsPath"
} finally {
    if (Test-Path -LiteralPath $StagingRoot) {
        Remove-Item -LiteralPath $StagingRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
