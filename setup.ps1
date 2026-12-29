<#
  MAGPIE setup script (Windows 11, Windows PowerShell 5.1 or PowerShell 7).

  What it does, in order:
    1. Checks which tools you already have (Python 3.12, Node.js, Git, FFmpeg, Deno, winget).
    2. For anything missing, tells you what it is in one line and asks before installing it.
       Installs ONLY via winget from the official "winget" source, using exact package IDs.
       winget verifies each installer's SHA-256 against the hash in its signed manifest.
    3. Creates the project-local Python virtual environment (.venv) if needed.
    4. Installs Python packages from hash-pinned lock files (pip --require-hashes),
       so pip refuses any file whose SHA-256 doesn't match.
    5. If the frontend exists, runs `npm ci` (verifies package-lock.json integrity hashes)
       and builds it.
    6. With -Audit, runs pip-audit and npm audit and prints the results.

  It never pipes a script from the internet into a shell, and never downloads
  .exe/.zip files directly.

  Usage (from the MAGPIE folder):
      powershell -ExecutionPolicy Bypass -File .\setup.ps1
      powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Audit
      powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Yes     (don't ask before installs)
#>
param(
    [switch]$Audit,
    [switch]$Yes
)

# 'Continue' (not 'Stop'): in Windows PowerShell 5.1, a native tool writing anything to
# stderr would otherwise abort the script. We check $LASTEXITCODE explicitly instead.
$ErrorActionPreference = 'Continue'
$Root = $PSScriptRoot
Set-Location $Root

function Write-Step($msg) { Write-Host "`n== $msg" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "  [ok]      $msg" -ForegroundColor Green }
function Write-Miss($msg) { Write-Host "  [missing] $msg" -ForegroundColor Yellow }
function Write-Info($msg) { Write-Host "  $msg" }

# Re-read PATH from the registry so tools installed by winget a moment ago are found
# without opening a new terminal.
function Update-SessionPath {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user    = [Environment]::GetEnvironmentVariable('Path', 'User')
    # Registry values can contain unexpanded %VARS% (e.g. %USERPROFILE%\...\WindowsApps).
    $combined = [Environment]::ExpandEnvironmentVariables("$env:Path;$machine;$user")
    # De-duplicate while keeping order.
    $seen = @{}
    $env:Path = (($combined -split ';') | Where-Object { $_ -and -not $seen.ContainsKey($_.ToLower()) -and ($seen[$_.ToLower()] = $true) }) -join ';'
}

# Run a command and return its first output line, or $null if it isn't available.
function Get-FirstLine([string]$exe, [string[]]$arguments) {
    $cmd = Get-Command $exe -ErrorAction SilentlyContinue
    if (-not $cmd) { return $null }
    try {
        # Capture everything first: cutting the pipe early (Select -First) can make
        # the tool exit with an error code.
        $lines = @(& $cmd.Source @arguments 2>$null)
        if ($LASTEXITCODE -ne 0) { return $null }
        $first = $lines | Where-Object { "$_".Trim() } | Select-Object -First 1
        if (-not $first) { return $null }
        return "$first".Trim()
    } catch { return $null }
}

function Confirm-Install([string]$description) {
    if ($Yes) { return $true }
    $answer = Read-Host "  Install $description now? [y/N]"
    return ($answer -match '^(y|yes)$')
}

# Approved tools. Each entry: how to detect it, the exact winget ID, and a one-line description.
$Tools = @(
    @{ Name = 'Python 3.12'; Exe = 'py';     Args = @('-3.12', '--version'); WingetId = 'Python.Python.3.12';
       Desc = 'Python 3.12 (PSF license) from python.org, via winget - runs the MAGPIE backend' },
    @{ Name = 'Node.js';     Exe = 'node';   Args = @('--version');          WingetId = 'OpenJS.NodeJS.LTS';
       Desc = 'Node.js LTS (MIT) from nodejs.org, via winget - only used to build the UI' },
    @{ Name = 'Git';         Exe = 'git';    Args = @('--version');          WingetId = 'Git.Git';
       Desc = 'Git (GPL) from git-scm.com, via winget - version control' },
    @{ Name = 'FFmpeg';      Exe = 'ffmpeg'; Args = @('-hide_banner', '-version'); WingetId = 'Gyan.FFmpeg';
       Desc = 'FFmpeg + ffprobe full build (GPL) from gyan.dev (linked from ffmpeg.org), via winget - cutting and converting' },
    @{ Name = 'Deno';        Exe = 'deno';   Args = @('--version');          WingetId = 'DenoLand.Deno';
       Desc = 'Deno (MIT) from deno.com, via winget - JavaScript runtime yt-dlp needs for YouTube' }
)

# ---------------------------------------------------------------------------
Write-Step 'Checking what is already installed'
Update-SessionPath

$wingetVersion = Get-FirstLine 'winget' @('--version')
if ($wingetVersion) { Write-Ok "winget $wingetVersion" }
else {
    Write-Miss 'winget (App Installer). Install "App Installer" from the Microsoft Store, then re-run this script.'
    exit 1
}

$missing = @()
foreach ($t in $Tools) {
    $v = Get-FirstLine $t.Exe $t.Args
    if ($v) { Write-Ok "$($t.Name): $v" } else { Write-Miss $t.Name; $missing += $t }
}

if (-not (Get-Command 'python' -ErrorAction SilentlyContinue) -or
    ((Get-Command 'python').Source -like '*WindowsApps*')) {
    Write-Info 'Note: "python" points to the Microsoft Store shortcut. That is fine: this script uses "py -3.12".'
}

# ---------------------------------------------------------------------------
if ($missing.Count -gt 0) {
    Write-Step 'Installing missing tools (winget, official source only)'
    foreach ($t in $missing) {
        Write-Info "About to install: $($t.Desc)"
        Write-Info "  command: winget install --id $($t.WingetId) --exact --source winget"
        if (-not (Confirm-Install $t.Name)) { Write-Info "  skipped $($t.Name)"; continue }
        winget install --id $t.WingetId --exact --source winget `
            --accept-package-agreements --accept-source-agreements --disable-interactivity
        if ($LASTEXITCODE -ne 0) { throw "winget failed to install $($t.WingetId) (exit $LASTEXITCODE)" }
        Update-SessionPath
    }
}

# Python is required for everything below.
if (-not (Get-FirstLine 'py' @('-3.12', '--version'))) {
    throw 'Python 3.12 is required. Re-run this script and allow the Python install.'
}

# ---------------------------------------------------------------------------
Write-Step 'Python virtual environment (.venv)'
$VenvPy = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $VenvPy)) {
    Write-Info 'Creating .venv with py -3.12 (no download)'
    & py -3.12 -m venv (Join-Path $Root '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Failed to create the virtual environment.' }
}
Write-Ok (& $VenvPy --version)

Write-Step 'Python packages (hash-pinned, from PyPI)'
$pipCommon = @('-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '--require-hashes')
foreach ($lock in @('requirements-build.txt', 'requirements.txt', 'requirements-dev.txt')) {
    Write-Info "Installing packages listed in $lock from PyPI (each file checked against its SHA-256)"
    $extra = @()
    # proxy_tools is source-only on PyPI. Build it with the setuptools we just installed
    # from the hashed lock, instead of letting pip fetch an unhashed setuptools.
    if ($lock -ne 'requirements-build.txt') { $extra = @('--no-build-isolation') }
    & $VenvPy @pipCommon @extra -r (Join-Path $Root $lock)
    if ($LASTEXITCODE -ne 0) { throw "pip install -r $lock failed" }
}
& $VenvPy -m pip check
if ($LASTEXITCODE -ne 0) { throw 'pip check reported broken requirements.' }

# Make the "magpie" package (in backend\) importable from the venv, without
# needing an editable install. A .pth file is just a path; Python adds it to sys.path.
$sitePackages = & $VenvPy -c "import sysconfig; print(sysconfig.get_paths()['purelib'])"
Set-Content -Path (Join-Path $sitePackages 'magpie.pth') -Value (Join-Path $Root 'backend') -Encoding ascii
Write-Ok 'magpie package linked into .venv'

# ---------------------------------------------------------------------------
$Frontend = Join-Path $Root 'frontend'
if (Test-Path (Join-Path $Frontend 'package-lock.json')) {
    Write-Step 'Frontend (npm ci + build)'
    if (-not (Get-Command 'npm' -ErrorAction SilentlyContinue)) { throw 'npm not found. Install Node.js LTS and re-run.' }
    Push-Location $Frontend
    try {
        Write-Info 'Installing exact versions from package-lock.json from the npm registry (integrity hashes verified)'
        # --ignore-scripts: don't run package install scripts (none of our deps need them).
        npm ci --ignore-scripts --no-fund
        if ($LASTEXITCODE -ne 0) { throw 'npm ci failed' }
        npm run build
        if ($LASTEXITCODE -ne 0) { throw 'npm run build failed' }
    } finally { Pop-Location }
}

# ---------------------------------------------------------------------------
Write-Step 'MAGPIE diagnostics'
& $VenvPy -m magpie.cli diagnose

if ($Audit) {
    Write-Step 'pip-audit (checks installed Python packages against the PyPI advisory database)'
    & $VenvPy -m pip_audit --progress-spinner off
    if (Test-Path (Join-Path $Frontend 'package-lock.json')) {
        Write-Step 'npm audit'
        Push-Location $Frontend
        try { npm audit } finally { Pop-Location }
    }
}

Write-Step 'Done'
Write-Info 'Start MAGPIE by double-clicking MAGPIE.bat (no console window).'
