param(
    [Parameter(Mandatory)][ValidateSet('excel', 'legacy', 'ocr')][string]$Action,
    [Parameter(Mandatory)][string]$Source,
    [string]$Target
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

function Wait-OfficeOcrOperation($Operation, [type]$ResultType) {
    $method = [System.WindowsRuntimeSystemExtensions].GetMethods() |
        Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and
            $_.GetGenericArguments().Count -eq 1 -and $_.GetParameters().Count -eq 1 } |
        Select-Object -First 1
    $task = $method.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    return $task.GetAwaiter().GetResult()
}

function Read-ImageWords {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $fileType = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
    $streamType = [Windows.Storage.Streams.IRandomAccessStreamWithContentType, Windows.Storage.Streams, ContentType=WindowsRuntime]
    $decoderType = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
    $bitmapType = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
    $engineType = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
    $resultType = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
    $engine = $engineType::TryCreateFromUserProfileLanguages()
    if (!$engine) { throw 'Missing OCR language pack' }
    $file = Wait-OfficeOcrOperation ($fileType::GetFileFromPathAsync($Source)) $fileType
    $stream = Wait-OfficeOcrOperation ($file.OpenReadAsync()) $streamType
    try {
        $decoder = Wait-OfficeOcrOperation ($decoderType::CreateAsync($stream)) $decoderType
        $bitmap = Wait-OfficeOcrOperation ($decoder.GetSoftwareBitmapAsync()) $bitmapType
        $result = Wait-OfficeOcrOperation ($engine.RecognizeAsync($bitmap)) $resultType
        return @{language=$engine.RecognizerLanguage.LanguageTag; text=($result.Lines.Text -join [Environment]::NewLine)}
    } finally {
        if ($bitmap) { $bitmap.Dispose() }
        $stream.Dispose()
    }
}

if ($Action -eq 'ocr') {
    Read-ImageWords | ConvertTo-Json -Compress
    exit 0
}

function Write-OfficeStage([string]$Stage) {
    [Console]::Error.WriteLine("stage=" + $Stage)
    [Console]::Error.Flush()
}

$application = $null
$document = $null
try {
    $application = New-Object -ComObject Excel.Application
    $application.Visible = $false
    $application.DisplayAlerts = $false
    $application.EnableEvents = $false
    $application.AutomationSecurity = 3
    $document = $application.Workbooks.Open($Source, 0, $true)
    $sheets = foreach ($sheet in $document.Worksheets) {
        $used = $sheet.UsedRange
        $examples = foreach ($rowIndex in @(1, $used.Rows.Count) | Select-Object -Unique) {
            for ($column = 1; $column -le [Math]::Min(12, [int]$used.Columns.Count); $column++) {
                $cell = $used.Cells.Item($rowIndex, $column)
                @{address=$cell.Address(); displayed=$cell.Text}
            }
        }
        @{name=$sheet.Name; range=$used.Address(); visible=[int]$sheet.Visible; displayedSamples=@($examples)}
    }
    if ($Action -eq 'legacy') {
        $document.SaveAs($Target, 51)
    }
    $evidence = @{type='excel'; workbook=[IO.Path]::GetFileName($Source); sheets=@($sheets)}
    $evidence | ConvertTo-Json -Depth 6 -Compress
} finally {
    try {
        Write-OfficeStage ($Action + '.close')
        if ($document) { $document.Close($false) }
    } finally {
        if ($application) {
            Write-OfficeStage ($Action + '.quit')
            $application.Quit()
            [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($application)
        }
    }
}
