# run.ps1 - Launch jsonl_search in an isolated Python virtual environment.
# Requires: Python 3.10+  |  Windows PowerShell 5.1 or PowerShell 7+
# Keep this file ASCII-only: Windows PowerShell 5.1 reads BOM-less files as ANSI.
#
# Usage:
#   .\run.ps1                      Auto-detect a .jsonl/.ndjson/.txt file in the current directory
#   .\run.ps1 FILE                 Use a specific data file
#   .\run.ps1 FILE --workers 4     Pass extra flags to jsonl_search
#   .\run.ps1 --help               Show this message
#   .\run.ps1 --no-pause           Do not wait before closing after errors
#   .\run.ps1 --recreate-venv      Delete and rebuild the virtual environment first

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$VenvDir      = ".venv"
$Script       = "jsonl_search.py"
$MinVersion   = [version]"3.10"
# Keep in sync with [project].dependencies in pyproject.toml (checked by tests).
$Dependencies = @("rich>=13.7,<16", "prompt_toolkit>=3.0.43,<4")

# -- Helpers ------------------------------------------------------------------
function Write-Info  { param([string]$Message) Write-Host ">> $Message" -ForegroundColor Cyan }
function Write-Ok    { param([string]$Message) Write-Host "OK $Message" -ForegroundColor Green }
function Write-Warn  { param([string]$Message) Write-Host "!! $Message" -ForegroundColor Yellow }
function Write-Detail { param([string]$Message) Write-Host "   $Message" -ForegroundColor DarkGray }

function Wait-BeforeExit {
    if ($NoPause) { return }
    Write-Host ""
    try { [void](Read-Host "Press Enter to close") } catch { }
}

function Stop-Launcher {
    param([string]$Message, [string[]]$Hints = @())
    Write-Host "ERROR: $Message" -ForegroundColor Red
    foreach ($hint in $Hints) { Write-Host "  $hint" -ForegroundColor Yellow }
    Wait-BeforeExit
    exit 1
}

# Runs a Python candidate and returns its version, or $null when it is not a
# usable Python 3.10+. Native stderr must never stop the launcher here: the
# Microsoft Store "python3" alias writes an error and exits 9009.
function Get-PythonVersion {
    param([string]$Exe, [string[]]$Prefix = @())
    $ErrorActionPreference = "Continue"
    $probe = "import sys; print('%d.%d.%d' % sys.version_info[:3])"
    try {
        $out = & $Exe @Prefix -c $probe 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
        $text = ([string]($out | Select-Object -Last 1)).Trim()
        $parsed = $null
        if (-not [version]::TryParse($text, [ref]$parsed)) { return $null }
        if ($parsed -lt $MinVersion) { return $null }
        return $parsed
    } catch {
        return $null
    }
}

# Yields @{ Exe; Prefix; Label } candidates in order of preference.
function Get-PythonCandidates {
    $list = New-Object System.Collections.Generic.List[object]
    $add = {
        param($exe, $prefix, $label)
        if ($exe) { $list.Add(@{ Exe = $exe; Prefix = $prefix; Label = $label }) }
    }

    # 1. The Python launcher (py.exe) knows every registered installation.
    $py = Get-Command py -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($py) { & $add $py.Source @("-3") "py -3" }

    # 2. python / python3 on PATH (the Store alias fails the probe and is skipped).
    foreach ($name in @("python", "python3")) {
        foreach ($cmd in @(Get-Command $name -CommandType Application -ErrorAction SilentlyContinue)) {
            & $add $cmd.Source @() $cmd.Source
        }
    }

    # 3. PEP 514 registry entries (python.org installers register here).
    foreach ($root in @("HKCU:\Software\Python\PythonCore", "HKLM:\Software\Python\PythonCore",
                        "HKLM:\Software\WOW6432Node\Python\PythonCore")) {
        if (-not (Test-Path $root)) { continue }
        foreach ($key in @(Get-ChildItem $root -ErrorAction SilentlyContinue)) {
            $installKey = Join-Path $key.PSPath "InstallPath"
            if (-not (Test-Path $installKey)) { continue }
            $props = Get-ItemProperty $installKey -ErrorAction SilentlyContinue
            $exe = $null
            if ($props -and $props.PSObject.Properties["ExecutablePath"]) { $exe = $props.ExecutablePath }
            elseif ($props -and $props.PSObject.Properties["(default)"]) { $exe = Join-Path $props."(default)" "python.exe" }
            if ($exe -and (Test-Path $exe)) { & $add $exe @() $exe }
        }
    }

    # 4. Default per-user and all-users install folders, newest first.
    $folders = @()
    if ($env:LOCALAPPDATA) { $folders += Join-Path $env:LOCALAPPDATA "Programs\Python" }
    if ($env:ProgramFiles) { $folders += $env:ProgramFiles }
    foreach ($folder in $folders) {
        if (-not (Test-Path $folder)) { continue }
        Get-ChildItem -Path $folder -Directory -Filter "Python3*" -ErrorAction SilentlyContinue |
            Sort-Object { [int](($_.Name -replace '\D', '') + '0') } -Descending |
            ForEach-Object {
                $exe = Join-Path $_.FullName "python.exe"
                if (Test-Path $exe) { & $add $exe @() $exe }
            }
    }
    return $list
}

function Find-BasePython {
    $tried = New-Object System.Collections.Generic.List[string]
    $seen = @{}
    foreach ($candidate in Get-PythonCandidates) {
        $key = "$($candidate.Exe)|$($candidate.Prefix -join ' ')"
        if ($seen.ContainsKey($key)) { continue }
        $seen[$key] = $true
        $version = Get-PythonVersion $candidate.Exe $candidate.Prefix
        if ($version) {
            return @{ Exe = $candidate.Exe; Prefix = $candidate.Prefix; Label = $candidate.Label; Version = $version }
        }
        $tried.Add($candidate.Label)
    }
    return @{ Exe = $null; Tried = $tried }
}

# A venv is healthy when its interpreter runs and is new enough. A venv whose
# base installation was removed or upgraded fails this check.
function Test-VenvHealthy {
    param([string]$VenvPython)
    if (-not (Test-Path $VenvPython)) { return $null }
    return Get-PythonVersion $VenvPython
}

function Get-DependencyStamp {
    param([version]$PythonVersion)
    $text = "$PythonVersion|" + ($Dependencies -join ";")
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = $sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($text))
    } finally {
        $sha.Dispose()
    }
    return ([System.BitConverter]::ToString($bytes) -replace '-', '').ToLowerInvariant()
}

# -- Parse arguments ----------------------------------------------------------
$DataFile     = ""
$PassThrough  = @()
$ShowHelp     = $false
$ShowVersion  = $false
$NoPause      = $false
$RecreateVenv = $false

foreach ($arg in $args) {
    $text = [string]$arg
    if ($text -in @("-Help", "--help", "-h", "/?")) {
        $ShowHelp = $true
    } elseif ($text -in @("--version", "-V")) {
        $ShowVersion = $true
        $PassThrough += $text
    } elseif ($text -eq "--no-pause") {
        $NoPause = $true
    } elseif ($text -eq "--recreate-venv") {
        $RecreateVenv = $true
    } elseif ($DataFile -eq "" -and -not $text.StartsWith("-")) {
        $DataFile = $text
    } else {
        $PassThrough += $text
    }
}

# -- Help ---------------------------------------------------------------------
if ($ShowHelp) {
    Write-Host ""
    Write-Host "Usage:" -ForegroundColor White
    Write-Host "  .\run.ps1                    Auto-detect a .jsonl/.ndjson/.txt in the current directory"
    Write-Host "  .\run.ps1 FILE               Use a specific data file"
    Write-Host "  .\run.ps1 FILE [options]     Pass extra flags to jsonl_search"
    Write-Host ""
    Write-Host "Options:" -ForegroundColor White
    Write-Host "  --index PATH      Path to index DB (default: FILE.idx)"
    Write-Host "  --workers N       Worker processes for indexing"
    Write-Host "  --history         Keep command history between sessions"
    Write-Host "  --verbose         Enable debug logging"
    Write-Host "  --version         Print version and exit"
    Write-Host "  --no-pause        Do not wait before closing after errors"
    Write-Host "  --recreate-venv   Delete and rebuild the .venv folder first"
    Write-Host ""
    Write-Host "Examples:" -ForegroundColor White
    Write-Host "  .\run.ps1 records.jsonl"
    Write-Host "  .\run.ps1 records.jsonl --workers 4"
    exit 0
}

# -- Script directory ---------------------------------------------------------
$ScriptDir = $PSScriptRoot
if (-not $ScriptDir) { $ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
if (-not $ScriptDir) { $ScriptDir = (Get-Location).Path }

$ToolPath = Join-Path $ScriptDir $Script
if (-not (Test-Path $ToolPath)) {
    Stop-Launcher "$Script not found in $ScriptDir"
}

if ($ShowVersion -and $DataFile -eq "") {
    $source = Get-Content -Raw -Path $ToolPath
    if ($source -match '__version__\s*=\s*"([^"]+)"') {
        Write-Host "jsonl_search $($Matches[1])"
        exit 0
    }
    Stop-Launcher "Could not read version from $ToolPath"
}

# -- Resolve data file --------------------------------------------------------
function Read-DataFilePath {
    Write-Host "Tip: drag a JSONL file into this window, or run:" -ForegroundColor White
    Write-Host "  .\run.ps1 C:\path\to\data.jsonl" -ForegroundColor Cyan
    Write-Host ""
    $entered = Read-Host "Data file path (blank to quit)"
    if ([string]::IsNullOrWhiteSpace($entered)) { Stop-Launcher "No data file selected." }
    return $entered.Trim().Trim('"')
}

if ($DataFile -eq "") {
    $SearchDir = (Get-Location).Path
    $rank = @{ ".jsonl" = 0; ".ndjson" = 1; ".txt" = 2 }
    $found = @(Get-ChildItem -Path $SearchDir -File |
               Where-Object { $rank.ContainsKey($_.Extension.ToLowerInvariant()) -and $_.Length -gt 0 } |
               Sort-Object @{ Expression = { $rank[$_.Extension.ToLowerInvariant()] } }, Name)
    if ($found.Count -eq 1) {
        $DataFile = $found[0].FullName
        Write-Warn "Auto-detected: $($found[0].Name)"
    } elseif ($found.Count -gt 1) {
        if ($NoPause) {
            $names = ($found | ForEach-Object { $_.Name }) -join ", "
            Stop-Launcher "Several data files found in ${SearchDir}: $names. Pass the file as first argument."
        }
        Write-Warn "Several data files found in ${SearchDir}:"
        for ($i = 0; $i -lt $found.Count; $i++) {
            $sizeMb = [math]::Round($found[$i].Length / 1MB, 1)
            Write-Host ("  [{0}] {1}  ({2} MB)" -f ($i + 1), $found[$i].Name, $sizeMb)
        }
        $choice = Read-Host "Number to open (blank to quit)"
        $index = 0
        if (-not [int]::TryParse($choice, [ref]$index) -or $index -lt 1 -or $index -gt $found.Count) {
            Stop-Launcher "No data file selected."
        }
        $DataFile = $found[$index - 1].FullName
    } else {
        if ($NoPause) {
            Stop-Launcher "No .jsonl/.ndjson/.txt file found in $SearchDir. Pass the file as first argument."
        }
        Write-Warn "No .jsonl/.ndjson/.txt file found in $SearchDir."
        $DataFile = Read-DataFilePath
    }
}

$DataFile = $DataFile.Trim().Trim('"')
if (-not (Test-Path -LiteralPath $DataFile -PathType Leaf)) {
    Stop-Launcher "Data file not found: $DataFile"
}
$DataFile = (Resolve-Path -LiteralPath $DataFile).Path

# -- Virtual environment ------------------------------------------------------
$VenvPath   = Join-Path $ScriptDir $VenvDir
$VenvPython = Join-Path $VenvPath "Scripts\python.exe"
$DepsStamp  = Join-Path $VenvPath ".jsonl_search-deps"

if ($RecreateVenv -and (Test-Path $VenvPath)) {
    Write-Info "Removing virtual environment as requested..."
    Remove-Item -LiteralPath $VenvPath -Recurse -Force
}

$venvVersion = Test-VenvHealthy $VenvPython
if (-not $venvVersion) {
    if (Test-Path $VenvPath) {
        if (-not (Test-Path (Join-Path $VenvPath "pyvenv.cfg"))) {
            Stop-Launcher "$VenvPath exists but is not a virtual environment." @("Move or delete that folder and run the launcher again.")
        }
        Write-Warn "The virtual environment in $VenvPath no longer works (its Python was removed or upgraded). Rebuilding it."
        Remove-Item -LiteralPath $VenvPath -Recurse -Force
    }

    $base = Find-BasePython
    if (-not $base.Exe) {
        $hints = @(
            "Install Python $MinVersion or newer from https://www.python.org/downloads/",
            "  or run:  winget install Python.Python.3.12",
            "If Windows opens the Microsoft Store instead, turn off the python.exe and python3.exe",
            "  aliases under Settings > Apps > Advanced app settings > App execution aliases."
        )
        if ($base.Tried.Count -gt 0) { $hints += "Tried (none was usable): $($base.Tried -join ', ')" }
        Stop-Launcher "Python $MinVersion+ not found." $hints
    }
    Write-Info "Creating virtual environment with Python $($base.Version) ($($base.Label))..."
    $prefix = $base.Prefix
    & $base.Exe @prefix -m venv $VenvPath
    if ($LASTEXITCODE -ne 0) { Stop-Launcher "Failed to create the virtual environment in $VenvPath." }
    $venvVersion = Test-VenvHealthy $VenvPython
    if (-not $venvVersion) {
        Stop-Launcher "The new virtual environment does not work: $VenvPython" @("Run .\run.ps1 --recreate-venv to try again.")
    }
}

# -- Dependencies -------------------------------------------------------------
$wantedStamp = Get-DependencyStamp $venvVersion
$haveStamp = ""
if (Test-Path $DepsStamp) { $haveStamp = (Get-Content -Raw -LiteralPath $DepsStamp).Trim() }

$depsOk = $false
if ($haveStamp -eq $wantedStamp) {
    $ErrorActionPreference = "Continue"
    & $VenvPython -c "import rich, prompt_toolkit" 2>$null
    $depsOk = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = "Stop"
}

if (-not $depsOk) {
    Write-Info "Installing dependencies..."
    $ErrorActionPreference = "Continue"
    & $VenvPython -m pip --version *> $null
    if ($LASTEXITCODE -ne 0) {
        & $VenvPython -m ensurepip --upgrade *> $null
        if ($LASTEXITCODE -ne 0) { Stop-Launcher "Failed to bootstrap pip inside the virtual environment." }
    }
    & $VenvPython -m pip install --disable-pip-version-check --quiet @Dependencies
    $pipExit = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($pipExit -ne 0) {
        Stop-Launcher "Failed to install dependencies." @("Check your network connection or proxy and try again.")
    }
    Set-Content -LiteralPath $DepsStamp -Value $wantedStamp -Encoding ASCII
    Write-Ok "Dependencies ready."
}

# -- Launch -------------------------------------------------------------------
if ($MyInvocation.ExpectingInput) {
    # Commands piped into this script: hand them to Python as UTF-8 lines.
    $OutputEncoding = New-Object System.Text.UTF8Encoding $false
    $input | & $VenvPython $ToolPath $DataFile @PassThrough
} else {
    & $VenvPython $ToolPath $DataFile @PassThrough
}
$ExitCode = $LASTEXITCODE
if ($ExitCode -ne 0) {
    Write-Warn "jsonl_search exited with code $ExitCode."
    Wait-BeforeExit
}
exit $ExitCode
