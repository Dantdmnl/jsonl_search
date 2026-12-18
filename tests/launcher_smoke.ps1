# Starts run.ps1 end to end: Python discovery, venv creation, dependency install,
# a piped session, and recovery from a venv whose base Python is gone.
# Works on a copy in a temporary folder, so the repository's own .venv is untouched.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$work = Join-Path ([System.IO.Path]::GetTempPath()) ("jls_smoke_" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $work | Out-Null
try {
    Copy-Item (Join-Path $root "run.ps1"), (Join-Path $root "jsonl_search.py") $work
    $launcher = Join-Path $work "run.ps1"
    $tokens = $null; $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($launcher, [ref]$tokens, [ref]$errors)
    if ($errors) { throw "run.ps1 does not parse: $errors" }

    Set-Content -Path (Join-Path $work "data.jsonl") -Value '{"id":"a1","name":"Smoke"}' -Encoding ASCII
    Push-Location $work
    try {
        $out = "index`ncount name:smoke`nquit`n" | & $launcher --no-pause *>&1 | Out-String
        Write-Host $out
        if ($LASTEXITCODE -ne 0 -or $out -notmatch "1 match\(es\)") { throw "first run failed" }

        # Simulate a removed or upgraded base Python: the launcher must rebuild .venv.
        Remove-Item (Join-Path $work ".venv\Scripts\python.exe") -Force
        $out = "count name:smoke`nquit`n" | & $launcher data.jsonl --no-pause *>&1 | Out-String
        Write-Host $out
        if ($LASTEXITCODE -ne 0 -or $out -notmatch "Rebuilding" -or $out -notmatch "1 match\(es\)") {
            throw "venv recovery failed"
        }
    } finally {
        Pop-Location
    }
    Write-Host "run.ps1 smoke test passed ($($PSVersionTable.PSVersion))"
} finally {
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
