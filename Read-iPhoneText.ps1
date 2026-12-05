#requires -Version 5.1
<#
.SYNOPSIS
Read a mirrored iPhone screenshot with the installed Windows Chinese OCR engine.
.DESCRIPTION
Coordinates use pixels in the input PNG, including any window frame. Region is
"left,top,width,height". Target selects whole words or adjacent whole words in
one OCR line, ignoring spaces and case. A caller should require one match and
verify that the same screen is still displayed before clicking.

Use Windows PowerShell 5.1. For repeated calls start with -Server and write one
UTF-8 JSON object per line with path, optional region string, and optional
target. One JSON result is returned per line. Close stdin to stop the worker.
The most recent recognized region stays in memory until replaced or closed.
#>
[CmdletBinding(DefaultParameterSetName='Image')]
param(
    [Parameter(Mandatory, Position=0, ParameterSetName='Image')] [string] $Path,
    [Parameter(ParameterSetName='Image')] [string] $Region,
    [Parameter(ParameterSetName='Image')] [string] $Target,
    [Parameter(Mandatory, ParameterSetName='Server')] [switch] $Server
)
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapTransform, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$script:engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('zh-Hans'))
if (!$script:engine) { throw 'Install the Windows Simplified Chinese OCR language feature.' }
$script:asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1

function Wait-WinRT($Operation, [Type] $ResultType) {
    $task = $script:asTask.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    $task.GetAwaiter().GetResult()
}

function Get-OcrLines([string] $ImagePath, [string] $Crop) {
    $source = [IO.File]::OpenRead((Resolve-Path -LiteralPath $ImagePath).ProviderPath)
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
        $cacheKey = [Convert]::ToBase64String($hash.ComputeHash($source)) + '|' + $Crop
        if ($cacheKey -eq $script:lastKey) { return $true }
        $source.Position = 0
        $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($source)
        $decoder = Wait-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $left = $top = 0
        $width = $decoder.PixelWidth
        $height = $decoder.PixelHeight
        $transform = [Windows.Graphics.Imaging.BitmapTransform]::new()
        if ($Crop) {
            if ($Crop -notmatch '^\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*$') {
                throw 'Region must have the form left,top,width,height.'
            }
            $left, $top, $w, $h = ([int]$Matches[1]), ([int]$Matches[2]), ([int]$Matches[3]), ([int]$Matches[4])
            if ($w -le 0 -or $h -le 0 -or ($left+$w) -gt $width -or ($top+$h) -gt $height) {
                throw 'Region is outside the image.'
            }
            $bounds = [Windows.Graphics.Imaging.BitmapBounds]::new()
            $bounds.X = $left
            $bounds.Y = $top
            $bounds.Width = $w
            $bounds.Height = $h
            $transform.Bounds = $bounds
        }
        $operation = $decoder.GetSoftwareBitmapAsync('Bgra8', 'Premultiplied', $transform, 'IgnoreExifOrientation', 'DoNotColorManage')
        $bitmap = Wait-WinRT $operation ([Windows.Graphics.Imaging.SoftwareBitmap])
        try { $recognized = Wait-WinRT ($script:engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult]) }
        finally { $bitmap.Dispose() }
        $lines = foreach ($line in $recognized.Lines) {
            $words = foreach ($word in $line.Words) {
                $r = $word.BoundingRect
                [pscustomobject]@{
                    text = $word.Text
                    x = [int]($left + $r.X)
                    y = [int]($top + $r.Y)
                    right = [int]($left + $r.X + $r.Width)
                    bottom = [int]($top + $r.Y + $r.Height)
                }
            }
            [pscustomobject]@{text=$line.Text; words=@($words)}
        }
        $script:lastLines = @($lines)
        $script:lastKey = $cacheKey
        $script:lastSize = @([int]$width, [int]$height)
        return $false
    } finally {
        if ($stream) { $stream.Dispose() }
        $hash.Dispose()
        $source.Dispose()
    }
}

function Get-LabelBox($Words, [string] $Label) {
    $minX = $minY = [int]::MaxValue
    $maxX = $maxY = 0
    foreach ($word in $Words) {
        $minX = [Math]::Min($minX, $word.x)
        $minY = [Math]::Min($minY, $word.y)
        $maxX = [Math]::Max($maxX, $word.right)
        $maxY = [Math]::Max($maxY, $word.bottom)
    }
    [pscustomobject]@{text=$Label; x=$minX; y=$minY; width=$maxX-$minX; height=$maxY-$minY
                      centerX=[int][Math]::Floor(($minX+$maxX)/2); centerY=[int][Math]::Floor(($minY+$maxY)/2)}
}

function Read-Labels([string] $ImagePath, [string] $Crop, [string] $Needle) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $cached = Get-OcrLines $ImagePath $Crop
    $key = $Needle -replace '\s',''
    $labels = foreach ($line in $script:lastLines) {
        $words = $line.words
        if (!$key) {
            if ($words.Count) { Get-LabelBox $words $line.text }
            continue
        }
        for ($i = 0; $i -lt $words.Count; $i++) {
            $candidate = ''
            for ($j = $i; $j -lt $words.Count; $j++) {
                $candidate += ($words[$j].text -replace '\s','')
                if ($candidate -eq $key) {
                    Get-LabelBox $words[$i..$j] $candidate
                    break
                }
                if (!$key.StartsWith($candidate, [StringComparison]::OrdinalIgnoreCase)) { break }
            }
        }
    }
    [pscustomobject]@{ok=$true; imageWidth=$script:lastSize[0]; imageHeight=$script:lastSize[1]; matches=@($labels)
                      cached=$cached; elapsedMs=[Math]::Round($timer.Elapsed.TotalMilliseconds,1)}
}

if ($Server) {
    while ($null -ne ($requestLine = [Console]::ReadLine())) {
        try {
            $request = ConvertFrom-Json -InputObject $requestLine
            $result = Read-Labels $request.path $request.region $request.target
        } catch { $result = @{ok=$false; error=$_.Exception.Message} }
        [Console]::WriteLine((ConvertTo-Json -InputObject $result -Depth 5 -Compress))
    }
} else {
    $result = Read-Labels $Path $Region $Target
    [Console]::WriteLine((ConvertTo-Json -InputObject $result -Depth 5 -Compress))
}
