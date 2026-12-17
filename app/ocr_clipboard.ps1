param([string]$ImagePath)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Windows.Forms, System.Drawing, System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Foundation, ContentType=WindowsRuntime]

$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetGenericArguments().Count -eq 1 -and
    $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1

function Wait-WinRT($operation, [type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    $null = $task.GetAwaiter().GetResult()
    return $task.Result
}

function Read-CardColumn($image, [int]$left, [int]$width, $engine) {
    $source = [System.Drawing.Rectangle]::new($left, 0, $width, $image.Height)
    $limit = [int][Windows.Media.Ocr.OcrEngine]::MaxImageDimension
    $scale = [Math]::Min(2.0, $limit / [Math]::Max($width, $image.Height))
    $targetWidth = [Math]::Max(1, [int]($width * $scale))
    $targetHeight = [Math]::Max(1, [int]($image.Height * $scale))
    $crop = [System.Drawing.Bitmap]::new($targetWidth, $targetHeight)
    $graphics = [System.Drawing.Graphics]::FromImage($crop)
    $bytes = [System.IO.MemoryStream]::new()
    try {
        $graphics.Clear([System.Drawing.Color]::White)
        $graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $target = [System.Drawing.Rectangle]::new(0, 0, $targetWidth, $targetHeight)
        $graphics.DrawImage($image, $target, $source, [System.Drawing.GraphicsUnit]::Pixel)
        $crop.Save($bytes, [System.Drawing.Imaging.ImageFormat]::Bmp)
        $bytes.Position = 0
        $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($bytes)
        try {
            $decoder = Wait-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $bitmap = Wait-WinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
            try {
                $result = Wait-WinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
                foreach ($line in $result.Lines) { $line.Text }
            } finally { $bitmap.Dispose() }
        } finally { $stream.Dispose() }
    } finally {
        $bytes.Dispose()
        $graphics.Dispose()
        $crop.Dispose()
    }
}

if ($ImagePath) {
    $image = [System.Drawing.Image]::FromFile($ImagePath)
} else {
    try { $image = [System.Windows.Forms.Clipboard]::GetImage() } catch { throw 'CLIPBOARD_ACCESS' }
}
if ($null -eq $image) { throw 'CLIPBOARD_EMPTY' }

try {
    if ($image.Width -lt 150 -or $image.Height -lt 18 -or $image.Width / $image.Height -lt 2) { throw 'CROP_NEEDED' }
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    if ($null -eq $engine) { throw 'OCR_LANGUAGE' }
    $columns = for ($index = 0; $index -lt 3; $index++) {
        $left = [int][Math]::Floor($image.Width * $index / 3)
        $right = [int][Math]::Floor($image.Width * ($index + 1) / 3)
        @{ lines = @(Read-CardColumn $image $left ($right - $left) $engine) }
    }
    ConvertTo-Json -InputObject @($columns) -Depth 4 -Compress
} finally { $image.Dispose() }
