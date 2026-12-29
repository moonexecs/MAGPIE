# Measure how many bytes a MAGPIE download pulls over the network.
#
# Reads the received-bytes counters of all network adapters before and after
# running "python -m magpie.cli download ...", and prints the difference.
# Other programs' traffic during the run is counted too, so close big
# downloads/streams first. Usage (from the project folder):
#
#   powershell -ExecutionPolicy Bypass -File scripts\measure-download.ps1 <url> --in 1:00 --out-point 1:30 --preset resolve --dest D:\MAGPIE\test-output\phase2
#
# ASCII only (Windows PowerShell 5.1 misreads BOM-less UTF-8).

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'

function Get-ReceivedBytes {
    $total = [int64]0
    foreach ($a in Get-NetAdapterStatistics) { $total += [int64]$a.ReceivedBytes }
    return $total
}

$before = Get-ReceivedBytes
$sw = [System.Diagnostics.Stopwatch]::StartNew()
& $python -m magpie.cli download @args
$code = $LASTEXITCODE
$sw.Stop()
$after = Get-ReceivedBytes

$mb = ($after - $before) / 1MB
Write-Output ('NETWORK: received {0:N1} MB in {1:N1} s (all adapters, exit code {2})' -f $mb, $sw.Elapsed.TotalSeconds, $code)
exit $code
