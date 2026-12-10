# Kai one-command setup (Windows). Usage: scripts\setup.ps1 [--dry-run] [--yes] [--dev] [--models big]
# Finds Python (or uv) to run scripts\setup_kai.py, which does the detecting, asking and installing.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$script = Join-Path $PSScriptRoot 'setup_kai.py'
Set-Location $root

function Test-Python311 {
    param([string]$Exe, [string[]]$Pre = @())
    try { & $Exe @Pre -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>$null; return ($LASTEXITCODE -eq 0) } catch { return $false }
}

if (Get-Command uv -ErrorAction SilentlyContinue) {
    Write-Host "Using uv to run the setup helper"
    & uv run --no-project --python 3.11 python $script @args
} elseif ((Get-Command py -ErrorAction SilentlyContinue) -and (Test-Python311 'py' @('-3'))) {
    & py -3 $script @args
} elseif ((Get-Command python -ErrorAction SilentlyContinue) -and (Test-Python311 'python')) {
    & python $script @args
} else {
    Write-Host "Neither uv nor Python 3.11+ was found. uv can be installed with:"
    Write-Host "    winget install -e --id astral-sh.uv"
    $a = Read-Host "Run that now? [y/N]"
    if ($a -notmatch '^[yY]') { Write-Host "Install uv or Python 3.11+, then re-run scripts\setup.ps1"; exit 1 }
    & winget install -e --id astral-sh.uv --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { Write-Host "winget failed (admin rights needed?). Install uv manually and re-run."; exit 1 }
    $env:PATH = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User') + ';' + $env:PATH
    & uv run --no-project --python 3.11 python $script @args
}
exit $LASTEXITCODE
