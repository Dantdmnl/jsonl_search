# run.ps1 — Launch jsonl_search in an isolated Python virtual environment.
#
# Usage:
#   .\run.ps1                        Auto-detect the first .jsonl / .txt file
#   .\run.ps1 data.jsonl             Use a specific data file
#   .\run.ps1 data.jsonl --workers 8 Pass extra flags to jsonl_search
#   .\run.ps1 -Help                  Show this message
#
# Requires: Python 3.10+

[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$DataFile = "",

    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PassThrough = @(),

    [switch]$Help
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$VenvDir   = ".venv"
$Script    = "jsonl_search.py"
$MinMajor  = 3
$MinMinor  = 10

# ── Helpers ───────────────────────────────────────────────────────────────────
function Write-Info    { param($msg) Write-Host "→ $msg" -ForegroundColor Cyan }
function Write-Success { param($msg) Write-Host "✓ $msg" -ForegroundColor Green }
function Write-Warn    { param($msg) Write-Host "⚠ $msg" -ForegroundColor Yellow }
function Write-Fail    { param($msg) Write-Host "✗ $msg" -ForegroundColor Red; exit 1 }

# ── Help ──────────────────────────────────────────────────────────────────────
if ($Help) {
    @"
Usage:
  .\run.ps1                     Auto-detect the first .jsonl/.ndjson/.txt here
  .\run.ps1 <file>              Use a specific data file
  .\run.ps1 <file> [options]    Pass extra flags to jsonl_search

jsonl_search options:
  --index <path>    Path to index DB  (default: <file>.idx)
  --workers <n>     Worker processes for indexing  (default: cpu count)
  --verbose         Enable debug logging
  --version         Print version and exit

Examples:
  .\run.ps1 records.jsonl
  .\run.ps1 records.jsonl --workers 4
  .\run.ps1 records.jsonl --index D:\index\records.idx
"@
    exit 0
}

# ── Script directory ──────────────────────────────────────────────────────────
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

# ── Locate tool ───────────────────────────────────────────────────────────────
$ToolPath = Join-Path $ScriptDir $Script
if (-not (Test-Path $ToolPath)) {
    Write-Fail "$Script not found in $ScriptDir"
}

# ── Find Python ───────────────────────────────────────────────────────────────
$PythonCmd = $null
foreach ($candidate in @("python3", "python", "py")) {
    try {
        $ver = & $candidate --version 2>&1
        if ($ver -match "Python (\d+)\.(\d+)") {
            $maj = [int]$Matches[1]; $min = [int]$Matches[2]
            if ($maj -gt $MinMajor -or ($maj -eq $MinMajor -and $min -ge $MinMinor)) {
                $PythonCmd = $candidate; break
            }
        }
    } catch { continue }
}
if (-not $PythonCmd) {
    Write-Fail "Python ${MinMajor}.${MinMinor}+ not found. Install from https://python.org"
}

# ── Resolve data file ─────────────────────────────────────────────────────────
if ($DataFile -eq "") {
    $found = Get-ChildItem $ScriptDir -MaxDepth 0 -File |
             Where-Object { $_.Extension -in ".jsonl", ".ndjson", ".txt" } |
             Sort-Object Name | Select-Object -First 1
    if (-not $found) {
        Write-Fail "No .jsonl or .txt file found in $ScriptDir. Pass the file as first argument."
    }
    $DataFile = $found.FullName
    Write-Warn "Auto-detected: $($found.Name)"
} else {
    if (-not (Test-Path $DataFile)) {
        Write-Fail "Data file not found: $DataFile"
    }
    $DataFile = Resolve-Path $DataFile
}

# ── Virtual environment ───────────────────────────────────────────────────────
$VenvPath   = Join-Path $ScriptDir $VenvDir
$VenvPython = Join-Path $VenvPath "Scripts\python.exe"
$VenvPip    = Join-Path $VenvPath "Scripts\pip.exe"
$DepsMarker = Join-Path $VenvPath ".deps_ok"

if (-not (Test-Path $VenvPath)) {
    Write-Info "Creating virtual environment …"
    & $PythonCmd -m venv $VenvPath
    if ($LASTEXITCODE -ne 0) { Write-Fail "Failed to create virtual environment." }
}

# ── Dependencies ──────────────────────────────────────────────────────────────
$needDeps = $true
if (Test-Path $DepsMarker) {
    try {
        & $VenvPython -c "import rich, prompt_toolkit" 2>$null
        if ($LASTEXITCODE -eq 0) { $needDeps = $false }
    } catch {}
}

if ($needDeps) {
    Write-Info "Installing dependencies …"
    & $VenvPip install --quiet --upgrade pip
    & $VenvPip install --quiet rich prompt_toolkit
    if ($LASTEXITCODE -ne 0) { Write-Fail "Failed to install dependencies." }
    New-Item -ItemType File -Path $DepsMarker -Force | Out-Null
    Write-Success "Dependencies ready."
}

# ── Launch ────────────────────────────────────────────────────────────────────
& $VenvPython $ToolPath $DataFile @PassThrough
exit $LASTEXITCODE