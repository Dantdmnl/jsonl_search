# run.ps1 - Launch jsonl_search in an isolated Python virtual environment.
# Requires: Python 3.10+  |  PowerShell 5.1+
#
# Usage:
#   .\run.ps1                      Auto-detect the first .jsonl/.txt file in the current directory
#   .\run.ps1 FILE                 Use a specific data file
#   .\run.ps1 FILE --workers 4     Pass extra flags to jsonl_search
#   .\run.ps1 --help               Show this message
#   .\run.ps1 --no-pause           Do not wait before closing after errors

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
function Wait-BeforeExit {
    if (-not $NoPause) {
        Write-Host ""
        Read-Host "Press Enter to close" | Out-Null
    }
}
function Write-Fail  {
    Write-Host "ERROR: $args" -ForegroundColor Red
    Wait-BeforeExit
    exit 1
}

# -- Parse arguments ----------------------------------------------------------
$DataFile    = ""
$PassThrough = @()
$ShowHelp    = $false
$ShowVersion = $false
$NoPause     = $false

foreach ($arg in $args) {
    if ($arg -eq "-Help" -or $arg -eq "--help" -or $arg -eq "-h") {
        $ShowHelp = $true
    } elseif ($arg -eq "--version" -or $arg -eq "-V") {
        $ShowVersion = $true
        $PassThrough += $arg
    } elseif ($arg -eq "--no-pause") {
        $NoPause = $true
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
    Write-Host "  .\run.ps1                    Auto-detect the first .jsonl/.ndjson/.txt in the current directory"
    Write-Host "  .\run.ps1 FILE               Use a specific data file"
    Write-Host "  .\run.ps1 FILE [options]      Pass extra flags to jsonl_search"
    Write-Host ""
    Write-Host "Options:" -ForegroundColor White
    Write-Host "  --index PATH    Path to index DB (default: FILE.idx)"
    Write-Host "  --workers N     CPU cores for indexing (default: all)"
    Write-Host "  --verbose       Enable debug logging"
    Write-Host "  --version       Print version and exit"
    Write-Host "  --no-pause      Do not wait before closing after errors"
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

if ($ShowVersion -and $DataFile -eq "") {
    $source = Get-Content -Raw -Path $ToolPath
    if ($source -match '__version__\s*=\s*"([^"]+)"') {
        Write-Host "jsonl_search $($Matches[1])"
        exit 0
    }
    Write-Fail "Could not read version from $ToolPath"
}

# -- Resolve data file --------------------------------------------------------
if ($DataFile -eq "") {
    $extensions = @(".jsonl", ".ndjson", ".txt")
    $SearchDir = (Get-Location).Path
    $found = Get-ChildItem -Path $SearchDir -File |
             Where-Object { $extensions -contains $_.Extension } |
             Sort-Object Name |
             Select-Object -First 1
    if (-not $found) {
        if ($NoPause) {
            Write-Fail "No .jsonl/.ndjson/.txt file found in $SearchDir. Pass the file as first argument."
        }
        Write-Warn "No .jsonl/.ndjson/.txt file found in $SearchDir."
        Write-Host "Tip: drag a JSONL file into this window, or run:" -ForegroundColor White
        Write-Host "  .\run.ps1 C:\path\to\data.jsonl" -ForegroundColor Cyan
        Write-Host ""
        $entered = Read-Host "Data file path (blank to quit)"
        if ([string]::IsNullOrWhiteSpace($entered)) {
            Write-Fail "No data file selected."
        }
        $DataFile = $entered.Trim().Trim('"')
        if (-not (Test-Path $DataFile)) {
            Write-Fail "Data file not found: $DataFile"
        }
        $DataFile = (Resolve-Path $DataFile).Path
    } else {
        $DataFile = $found.FullName
        Write-Warn "Auto-detected: $($found.Name)"
    }
} else {
    $DataFile = $DataFile.Trim().Trim('"')
    if (-not (Test-Path $DataFile)) {
        Write-Fail "Data file not found: $DataFile"
    }
    $DataFile = (Resolve-Path $DataFile).Path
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

# -- Virtual environment ------------------------------------------------------
$VenvPath   = Join-Path $ScriptDir $VenvDir
$VenvPython = Join-Path $VenvPath "Scripts\python.exe"
$DepsMarker = Join-Path $VenvPath ".deps_ok"

if (-not (Test-Path $VenvPath)) {
    Write-Info "Creating virtual environment..."
    & $PythonCmd -m venv $VenvPath
    if ($LASTEXITCODE -ne 0) { Write-Fail "Failed to create virtual environment." }
}
if (-not (Test-Path $VenvPython)) {
    Write-Fail "Virtual environment is incomplete: $VenvPython was not created. Delete $VenvPath and try again."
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
    & $VenvPython -m ensurepip --upgrade
    if ($LASTEXITCODE -ne 0) { Write-Fail "Failed to bootstrap pip inside the virtual environment." }
    & $VenvPython -m pip install --quiet --upgrade pip
    if ($LASTEXITCODE -ne 0) { Write-Fail "Failed to upgrade pip. Check your Python installation or network connection." }
    & $VenvPython -m pip install --quiet rich prompt_toolkit
    if ($LASTEXITCODE -ne 0) { Write-Fail "Failed to install dependencies. Check your network connection and try again." }
    New-Item -ItemType File -Path $DepsMarker -Force | Out-Null
    Write-Ok "Dependencies ready."
}

# -- Launch -------------------------------------------------------------------
if ($PassThrough.Count -gt 0) {
    & $VenvPython $ToolPath $DataFile @PassThrough
} else {
    & $VenvPython $ToolPath $DataFile
}
$ExitCode = $LASTEXITCODE
if ($ExitCode -ne 0) {
    Write-Warn "jsonl_search exited with code $ExitCode."
    Wait-BeforeExit
}
exit $ExitCode
