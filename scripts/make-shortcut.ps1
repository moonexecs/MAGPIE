# Creates a "MAGPIE" shortcut on your desktop (or in the folder given with -Path).
# It points at the project's own .venv\Scripts\pythonw.exe -m magpie, starts in the
# MAGPIE folder and uses MAGPIE's icon. Nothing is downloaded or installed.
#
#   powershell -ExecutionPolicy Bypass -File scripts\make-shortcut.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\make-shortcut.ps1 -Path D:\Somewhere
#
# ASCII only (Windows PowerShell 5.1 reads scripts in the ANSI code page).
param(
    [string]$Path = [Environment]::GetFolderPath('Desktop'),
    [string]$Name = 'MAGPIE'
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $root '.venv\Scripts\pythonw.exe'
$icon = Join-Path $root 'backend\magpie\assets\magpie.ico'

if (-not (Test-Path -LiteralPath $pythonw)) {
    Write-Host 'MAGPIE is not set up yet. Run setup.ps1 first.'
    exit 1
}
if (-not (Test-Path -LiteralPath (Join-Path $root 'frontend\dist\index.html'))) {
    Write-Host 'The MAGPIE window is not built yet. Run setup.ps1 first.'
    exit 1
}
if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
    Write-Host "Folder not found: $Path"
    exit 1
}

$lnk = Join-Path $Path ($Name + '.lnk')
$shell = New-Object -ComObject WScript.Shell
try {
    $sc = $shell.CreateShortcut($lnk)
    $sc.TargetPath = $pythonw
    $sc.Arguments = '-m magpie'
    $sc.WorkingDirectory = $root
    $sc.Description = 'MAGPIE - download and trim clips for video editing'
    if (Test-Path -LiteralPath $icon) { $sc.IconLocation = "$icon,0" }
    $sc.WindowStyle = 1
    $sc.Save()
} finally {
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($shell)
}
Write-Host "Shortcut created: $lnk"
