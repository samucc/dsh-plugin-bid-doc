param([Parameter(Mandatory = $true)][string]$Path)

$ErrorActionPreference = 'Stop'
$word = $null
$doc = $null
$saved = $false
try {
    if (-not (Test-Path -LiteralPath $Path)) {
        throw "Document not found"
    }
    $word = New-Object -ComObject Word.Application
    $word.Visible = $false
    $word.DisplayAlerts = 0
    try { $word.AutomationSecurity = 3 } catch {}
    # Open an existing copy, refresh every cached TOC against the real headings,
    # and save in place. Word keeps the template's page setup/styles intact.
    $doc = $word.Documents.Open($Path, $false, $false)
    for ($i = 1; $i -le $doc.TablesOfContents.Count; $i++) {
        $doc.TablesOfContents.Item($i).Update()
    }
    $doc.Save()
    $saved = $true
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
} finally {
    if ($doc) { try { $doc.Close(0) } catch {} }
    if ($word) { try { [void]$word.Quit() } catch {} }
}
if ($saved) { exit 0 }
exit 1
