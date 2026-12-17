param([Parameter(Mandatory=$true)][string]$ImagePath)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Foundation, ContentType=WindowsRuntime]
$waitMethod = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetGenericArguments().Count -eq 1 -and
    $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1

function Wait-Operation($operation, [type]$resultType) {
    $task = $waitMethod.MakeGenericMethod($resultType).Invoke($null, @($operation))
    $null = $task.GetAwaiter().GetResult()
    $task.Result
}

$chinese = [Windows.Globalization.Language]::new('zh-Hans')
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($chinese)
if ($null -eq $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if ($null -eq $engine) { throw 'OCR_LANGUAGE' }
function Read-Atlas([string]$path) {
    $file = [System.IO.File]::OpenRead($path)
    $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($file)
    try {
        $decoder = Wait-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Wait-Operation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        try {
            $result = Wait-Operation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            foreach ($line in $result.Lines) {
                $words = foreach ($word in $line.Words) {
                    $bounds = $word.BoundingRect
                    @{ text = $word.Text; x = $bounds.X + $bounds.Width / 2; y = $bounds.Y + $bounds.Height / 2 }
                }
                @{ words = @($words) }
            }
        } finally { $bitmap.Dispose() }
    } finally {
        $stream.Dispose()
        $file.Dispose()
    }
}
if ([System.IO.Directory]::Exists($ImagePath)) {
    $atlases = @{}
    foreach ($item in [System.IO.Directory]::GetFiles($ImagePath, '*.png')) {
        $atlases[[System.IO.Path]::GetFileNameWithoutExtension($item)] = @(Read-Atlas $item)
    }
    ConvertTo-Json -InputObject $atlases -Depth 6 -Compress
} else {
    ConvertTo-Json -InputObject @(Read-Atlas $ImagePath) -Depth 5 -Compress
}
