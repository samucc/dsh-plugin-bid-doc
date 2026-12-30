$ErrorActionPreference = 'Stop'
$src = $env:BIDDOC_DOCX
$dst = $env:BIDDOC_PDF
$word = $null
try {
  $word = New-Object -ComObject Word.Application
  $word.Visible = $false
  $word.DisplayAlerts = 0
  # ReadOnly and no macro execution: this is a rendering/readback step only.
  # Keep the COM signature minimal; optional positional arguments differ
  # between Office builds and a wrong placeholder can raise DISP_E_EXCEPTION.
  $doc = $word.Documents.Open($src, $false, $true)
  try {
    $doc.ExportAsFixedFormat($dst, 17)
    $pages = [int]$doc.ComputeStatistics(2)
    $version = [string]$word.Version
    @{ ok = $true; pages = $pages; version = $version } | ConvertTo-Json -Compress
  } finally {
    $doc.Close($false)
  }
} catch {
  @{ ok = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress
} finally {
  if ($word) {
    try { $word.Quit() } catch {}
    try { [void][System.Runtime.InteropServices.Marshal]::FinalReleaseComObject($word) } catch {}
  }
}
