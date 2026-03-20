# run.ps1 - Launch jsonl_search in an isolated Python virtual environment.
# Requires: Python 3.10+  |  PowerShell 5.1+
#
# Usage:
#   .\run.ps1                      Auto-detect the first .jsonl/.txt file
#   .\run.ps1 FILE                 Use a specific data file
#   .\run.ps1 FILE --workers 4     Pass extra flags to jsonl_search
#   .\run.ps1 --help               Show this message

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$VenvDir  = ".venv"
$Script   = "jsonl_search.py"
$MinMajor = 3
$MinMinor = 10

# -- Helpers ------------------------------------------------------------------
function Write-Info  { Write-Host ">> $args" -ForegroundColor Cyan }
function Write-Ok    { Write-Host "OK $args" -ForegroundColor Green }
function Write-Warn  { Write-Host "!! $args" -ForegroundColor Yellow }
function Write-Fail  { Write-Host "ERROR: $args" -ForegroundColor Red; exit 1 }

# -- Parse arguments ----------------------------------------------------------
$DataFile    = ""
$PassThrough = @()
$ShowHelp    = $false

foreach ($arg in $args) {
    if ($arg -eq "-Help" -or $arg -eq "--help" -or $arg -eq "-h") {
        $ShowHelp = $true
    } elseif ($DataFile -eq "" -and -not $arg.StartsWith("-")) {
        $DataFile = $arg
    } else {
        $PassThrough += $arg
    }
}

# -- Help ---------------------------------------------------------------------
if ($ShowHelp) {
    Write-Host ""
    Write-Host "Usage:" -ForegroundColor White
    Write-Host "  .\run.ps1                    Auto-detect the first .jsonl/.ndjson/.txt"
    Write-Host "  .\run.ps1 FILE               Use a specific data file"
    Write-Host "  .\run.ps1 FILE [options]      Pass extra flags to jsonl_search"
    Write-Host ""
    Write-Host "Options:" -ForegroundColor White
    Write-Host "  --index PATH    Path to index DB (default: FILE.idx)"
    Write-Host "  --workers N     CPU cores for indexing (default: all)"
    Write-Host "  --verbose       Enable debug logging"
    Write-Host "  --version       Print version and exit"
    Write-Host ""
    Write-Host "Examples:" -ForegroundColor White
    Write-Host "  .\run.ps1 records.jsonl"
    Write-Host "  .\run.ps1 records.jsonl --workers 4"
    exit 0
}

# -- Script directory ---------------------------------------------------------
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $ScriptDir) { $ScriptDir = (Get-Location).Path }

# -- Locate tool --------------------------------------------------------------
$ToolPath = Join-Path $ScriptDir $Script
if (-not (Test-Path $ToolPath)) {
    Write-Fail "$Script not found in $ScriptDir"
}

# -- Find Python --------------------------------------------------------------
$PythonCmd = $null
foreach ($candidate in @("python3", "python", "py")) {
    try {
        $ver = & $candidate --version 2>&1
        if ($ver -match "Python (\d+)\.(\d+)") {
            $maj = [int]$Matches[1]
            $min = [int]$Matches[2]
            if ($maj -gt $MinMajor -or ($maj -eq $MinMajor -and $min -ge $MinMinor)) {
                $PythonCmd = $candidate
                break
            }
        }
    } catch { continue }
}
if (-not $PythonCmd) {
    Write-Fail "Python $MinMajor.$MinMinor+ not found. Install from https://python.org"
}

# -- Resolve data file --------------------------------------------------------
if ($DataFile -eq "") {
    $extensions = @(".jsonl", ".ndjson", ".txt")
    $found = Get-ChildItem -Path $ScriptDir -File |
             Where-Object { $extensions -contains $_.Extension } |
             Sort-Object Name |
             Select-Object -First 1
    if (-not $found) {
        Write-Fail "No .jsonl or .txt file found in $ScriptDir. Pass the file as first argument."
    }
    $DataFile = $found.FullName
    Write-Warn "Auto-detected: $($found.Name)"
} else {
    if (-not (Test-Path $DataFile)) {
        Write-Fail "Data file not found: $DataFile"
    }
    $DataFile = (Resolve-Path $DataFile).Path
}

# -- Virtual environment ------------------------------------------------------
$VenvPath   = Join-Path $ScriptDir $VenvDir
$VenvPython = Join-Path $VenvPath "Scripts\python.exe"
$VenvPip    = Join-Path $VenvPath "Scripts\pip.exe"
$DepsMarker = Join-Path $VenvPath ".deps_ok"

if (-not (Test-Path $VenvPath)) {
    Write-Info "Creating virtual environment..."
    & $PythonCmd -m venv $VenvPath
    if ($LASTEXITCODE -ne 0) { Write-Fail "Failed to create virtual environment." }
}

# -- Dependencies -------------------------------------------------------------
$needDeps = $true
if (Test-Path $DepsMarker) {
    try {
        & $VenvPython -c "import rich, prompt_toolkit" 2>$null
        if ($LASTEXITCODE -eq 0) { $needDeps = $false }
    } catch {}
}

if ($needDeps) {
    Write-Info "Installing dependencies..."
    & $VenvPip install --quiet --upgrade pip
    & $VenvPip install --quiet rich prompt_toolkit
    if ($LASTEXITCODE -ne 0) { Write-Fail "Failed to install dependencies." }
    New-Item -ItemType File -Path $DepsMarker -Force | Out-Null
    Write-Ok "Dependencies ready."
}

# -- Launch -------------------------------------------------------------------
if ($PassThrough.Count -gt 0) {
    & $VenvPython $ToolPath $DataFile @PassThrough
} else {
    & $VenvPython $ToolPath $DataFile
}
exit $LASTEXITCODE