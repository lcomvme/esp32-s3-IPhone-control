[CmdletBinding()]
param(
    [int]$X = -1, [int]$Y = -1, [switch]$Click, [string]$Text,
    [string]$Key, [string]$Label, [string]$Region, [switch]$FindOnly,
    [string]$CapturePath, [string]$Port = 'COM6'
)
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) { $python = (Get-Command python.exe).Source }
$cli = Join-Path $PSScriptRoot 'PhoneControl\phone_control.py'
$cliArgs = @('-B', $cli, '--port', $Port)
if ($X -ne -1 -or $Y -ne -1) {
    if ($X -lt 0 -or $Y -lt 0) { throw 'Supply both X and Y in mirrored window pixels.' }
    $cliArgs += @('--x', $X, '--y', $Y)
}
if ($Click) { $cliArgs += '--click' }
if ($Text) { $cliArgs += ('--text=' + $Text) }
if ($Key) { $cliArgs += @('--key', $Key) }
if ($Label) { $cliArgs += @('--label', $Label) }
if ($Region) { $cliArgs += @('--region', $Region) }
if ($FindOnly) { $cliArgs += '--find-only' }
if ($CapturePath) { $cliArgs += @('--capture', $CapturePath) }
& $python @cliArgs
exit $LASTEXITCODE
