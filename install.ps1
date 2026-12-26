# Dota 2 Match Found Notifier - one-shot setup for Windows (PowerShell 5+)
# Usage:
#   powershell -ExecutionPolicy Bypass -File install.ps1 -Topic my_secret_topic
param(
    [string]$Topic = "",
    [switch]$Autostart,
    [switch]$SkipPip
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $here "dota_notifier.py"

function Find-Python {
    $candidates = @()
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($launcher) {
        $p = & py -3 -c "import sys; print(sys.executable)" 2>$null
        if ($p) { $candidates += $p.Trim() }
    }
    foreach ($name in @("python", "python3")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { $candidates += $cmd.Source }
    }
    foreach ($c in $candidates) {
        $ok = & $c -c "import sys; print(sys.version_info >= (3, 9))" 2>$null
        if ($ok -and $ok.Trim() -eq "True") { return $c }
    }
    if ($candidates.Count -gt 0) { return $candidates[0] }
    return $null
}

$python = Find-Python
if (-not $python) {
    Write-Host "Python 3.9+ was not found." -ForegroundColor Red
    Write-Host "Install it from https://www.python.org/downloads/ and tick 'Add python.exe to PATH'."
    exit 1
}
Write-Host "Python: $python"

if (-not $SkipPip) {
    Write-Host "Installing Pillow (needed for screenshots)..."
    & $python -m pip install --disable-pip-version-check -q -r (Join-Path $here "requirements.txt")
    if ($LASTEXITCODE -ne 0) {
        Write-Host "pip install failed. Screenshots will be disabled, the rest will still work." -ForegroundColor Yellow
    }
}

if (-not $Topic) {
    $Topic = Read-Host "Enter a secret ntfy topic (letters/numbers/underscore/dash, e.g. dota_7f3a9c2e)"
}
if (-not $Topic) {
    Write-Host "No topic given - skipping the phone push setup." -ForegroundColor Yellow
} else {
    Write-Host "Saving the topic and sending a test push..."
    & $python -X utf8 $script --ntfy-setup $Topic
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Could not send the test push - check the internet connection and your ntfy app." -ForegroundColor Yellow
    }
}

Write-Host ""
Write-Host "Next steps:" -ForegroundColor Cyan
Write-Host "  1. Install the ntfy app on your phone and subscribe to topic: $Topic"
Write-Host "  2. Start Dota 2, then calibrate the two buttons while Dota is open:"
Write-Host "       `"$python`" -X utf8 `"$script`" --calibrate accept"
Write-Host "       `"$python`" -X utf8 `"$script`" --calibrate requeue"
Write-Host "  3. Check with: `"$python`" -X utf8 `"$script`" --test"

if ($Autostart) {
    Write-Host "Installing autostart..."
    & $python -X utf8 $script --install-autostart
} else {
    Write-Host "Autostart not installed. Run with -Autostart or later:"
    Write-Host "       `"$python`" -X utf8 `"$script`" --install-autostart"
}
Write-Host "Done."
