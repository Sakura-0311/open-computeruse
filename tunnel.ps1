param([switch]$PlanOnly)
$ErrorActionPreference = 'Stop'
if ($PlanOnly) {
    $endpointPath = Join-Path $PSScriptRoot 'mcp-endpoint.json'
    if (-not (Test-Path -LiteralPath $endpointPath -PathType Leaf)) {
        $examplePath = Join-Path $PSScriptRoot 'mcp-endpoint.example.json'
        if (Test-Path -LiteralPath $examplePath -PathType Leaf) {
            Copy-Item -LiteralPath $examplePath -Destination $endpointPath -Force
        } else {
            @'
{
  "bind_host": "127.0.0.1",
  "bind_port": 8001,
  "tunnel_host": "127.0.0.1",
  "tunnel_port": 18001,
  "path": "/mcp"
}
'@ | Set-Content -LiteralPath $endpointPath -Encoding UTF8
        }
    }
    $endpoint = Get-Content -LiteralPath $endpointPath -Raw | ConvertFrom-Json
    $forward = '{0}:{1}:{2}:{3}' -f $endpoint.tunnel_host, $endpoint.tunnel_port, $endpoint.bind_host, $endpoint.bind_port
    [pscustomobject]@{
        Forward = $forward
        HostKeyVerification = 'Strict ED25519'
        AccountSource = '.state/ssh-v2/gateway.json'
        Connects = $false
    }
    return
}
$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Run install.ps1 first.'
}
& $python (Join-Path $PSScriptRoot 'start-public.py') --tunnel-only
exit $LASTEXITCODE
