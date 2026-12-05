[CmdletBinding()]
param([string]$Python = 'python', [string]$Port = 'COM6')
$ErrorActionPreference = 'Stop'
& $Python -c "import sys; assert sys.version_info >= (3, 10), 'Python 3.10 or newer is required'"
if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.10 or newer and add it to PATH.' }
$venv = Join-Path $PSScriptRoot '.venv'
if (!(Test-Path -LiteralPath (Join-Path $venv 'Scripts\python.exe'))) {
    & $Python -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'Failed to create the Python environment.' }
}
$runtime = Join-Path $venv 'Scripts\python.exe'
& $runtime -m pip install -r (Join-Path $PSScriptRoot 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Failed to install dependencies.' }
$config = @{
    mcpServers = @{
        'iphone-s3-control' = @{
            command = $runtime
            args = @('-B', (Join-Path $PSScriptRoot 'PhoneControl\muse_mcp.py'), '--port', $Port)
        }
    }
}
$config | ConvertTo-Json -Depth 5 | Set-Content (Join-Path $PSScriptRoot 'muse-mcp.local.json') -Encoding UTF8
Write-Output 'Environment ready. Import muse-mcp.local.json into MuseWork.'
