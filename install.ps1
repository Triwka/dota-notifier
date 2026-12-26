# Dota 2 Match Found Notifier - one-click setup for Windows (PowerShell 5+)
# Double-click install.bat, or run:
#   powershell -ExecutionPolicy Bypass -File install.ps1 [-Topic my_topic] [-NoAutostart] [-NoStart] [-SkipPip]
param(
    [string]$Topic = "",
    [switch]$NoAutostart,
    [switch]$NoStart,
    [switch]$SkipPip
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $here "dota_notifier.py"
$ru = (Get-Culture).TwoLetterISOLanguageName -eq "ru"

function T($en, $rus) { if ($ru) { return $rus } else { return $en } }
function Step($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Warn($text) { Write-Host $text -ForegroundColor Yellow }

function Test-Python($exe) {
    if (-not $exe -or -not (Test-Path -LiteralPath $exe)) { return $false }
    try {
        $ok = & $exe -c "import sys; print(sys.version_info >= (3, 9))" 2>$null
        return ($ok -and ($ok | Select-Object -First 1).Trim() -eq "True")
    } catch { return $false }
}

function Find-Python {
    $candidates = @()
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($launcher) {
        try {
            $p = & py -3 -c "import sys; print(sys.executable)" 2>$null
            if ($p) { $candidates += ($p | Select-Object -First 1).Trim() }
        } catch {}
    }
    foreach ($name in @("python", "python3")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd -and $cmd.Source -notlike "*\WindowsApps\*") { $candidates += $cmd.Source }
    }
    $roots = @("$env:LOCALAPPDATA\Programs\Python", "$env:ProgramFiles", "${env:ProgramFiles(x86)}")
    foreach ($root in $roots) {
        if (Test-Path -LiteralPath $root) {
            Get-ChildItem -LiteralPath $root -Directory -Filter "Python3*" -ErrorAction SilentlyContinue |
                Sort-Object Name -Descending |
                ForEach-Object { $candidates += (Join-Path $_.FullName "python.exe") }
        }
    }
    foreach ($c in $candidates) { if (Test-Python $c) { return $c } }
    return $null
}

function New-Topic {
    $bytes = New-Object byte[] 8
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    return "dota_" + (($bytes | ForEach-Object { $_.ToString("x2") }) -join "")
}

Write-Host ""
Write-Host "  Dota 2 Match Found Notifier" -ForegroundColor White
Write-Host ("  " + (T "One-click setup" "Установка в один клик"))

Step (T "1/5  Looking for Python 3.9+" "1/5  Ищу Python 3.9+")
$python = Find-Python
if (-not $python) {
    Warn (T "Python was not found. Trying to install it with winget..." "Python не найден. Пробую поставить через winget...")
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        & winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
        $python = Find-Python
    }
}
if (-not $python) {
    Write-Host (T "Could not set up Python automatically." "Не получилось поставить Python автоматически.") -ForegroundColor Red
    Write-Host (T "Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH') and run install.bat again." `
                  "Скачайте с https://www.python.org/downloads/ (поставьте галочку 'Add python.exe to PATH') и запустите install.bat ещё раз.")
    exit 1
}
Write-Host "Python: $python"

Step (T "2/5  Installing Pillow (for screenshots)" "2/5  Ставлю Pillow (для скриншотов)")
if ($SkipPip) {
    Write-Host (T "skipped" "пропущено")
} else {
    & $python -m pip install --disable-pip-version-check -q -r (Join-Path $here "requirements.txt")
    if ($LASTEXITCODE -ne 0) {
        Warn (T "pip failed. Screenshots will be disabled, everything else still works." `
                "pip не сработал. Скриншотов не будет, остальное работает.")
    } else {
        Write-Host "OK"
    }
}

Step (T "3/5  Phone notifications (ntfy topic)" "3/5  Уведомления на телефон (тема ntfy)")
if (-not $Topic) {
    $cfgPath = Join-Path $here "config.json"
    if (Test-Path -LiteralPath $cfgPath) {
        try {
            $cfg = Get-Content -LiteralPath $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($cfg.ntfy_topic) { $Topic = [string]$cfg.ntfy_topic }
        } catch {}
    }
}
if (-not $Topic) { $Topic = New-Topic }
Write-Host ((T "Topic: " "Тема: ") + $Topic)
& $python -X utf8 $script --ntfy-setup $Topic
if ($LASTEXITCODE -ne 0) {
    Warn (T "Could not send the test push - check your internet connection." "Не удалось отправить тестовое уведомление - проверьте интернет.")
}

Step (T "4/5  Autostart" "4/5  Автозапуск")
if ($NoAutostart) {
    Write-Host (T "skipped" "пропущено")
} else {
    & $python -X utf8 $script --install-autostart
}

Step (T "5/5  Starting in the background" "5/5  Запускаю в фоне")
if ($NoStart) {
    Write-Host (T "skipped" "пропущено")
} else {
    $pyw = Join-Path (Split-Path -Parent $python) "pythonw.exe"
    if (-not (Test-Path -LiteralPath $pyw)) { $pyw = $python }
    $old = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match "^pythonw?\.exe$" -and $_.CommandLine -like "*dota_notifier.py*" -and $_.CommandLine -notlike "*--*setup*" }
    foreach ($o in $old) { Stop-Process -Id $o.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Process -FilePath $pyw -ArgumentList @("-X", "utf8", "`"$script`"") -WorkingDirectory $here -WindowStyle Hidden
    Write-Host (T "Running." "Работает.")
}

try { Set-Clipboard -Value $Topic } catch {}

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Green
Write-Host (T "  DONE. What to do next:" "  ГОТОВО. Что дальше:") -ForegroundColor Green
Write-Host "==========================================================" -ForegroundColor Green
Write-Host ""
Write-Host (T "  1) On your phone install the free 'ntfy' app (Android / iOS)," "  1) На телефоне установите бесплатное приложение 'ntfy' (Android / iOS),")
Write-Host (T "     tap '+' and subscribe to this topic:" "     нажмите '+' и подпишитесь на тему:")
Write-Host ""
Write-Host "       $Topic" -ForegroundColor White
Write-Host (T "     (copied to the clipboard; keep it secret)" "     (скопирована в буфер обмена; не показывайте её другим)")
Write-Host ""
Write-Host (T "  2) You should already have a test push on the phone." "  2) На телефон уже должно прийти тестовое уведомление.")
Write-Host (T "  3) Play as usual - when a match is found you get a screenshot" "  3) Играйте как обычно: когда найдётся матч, придёт скриншот")
Write-Host (T "     with [Accept] and [Requeue] buttons." "     с кнопками [Принять] и [Искать заново].")
Write-Host ""
Write-Host (T "  Buttons click by screen position. If a click misses, calibrate:" "  Кнопки нажимаются по координатам на экране. Если клик мимо - откалибруйте:")
Write-Host "     `"$python`" -X utf8 `"$script`" --calibrate requeue"
Write-Host ""
Write-Host (T "  Remove autostart: " "  Убрать автозапуск: ") -NoNewline
Write-Host "`"$python`" -X utf8 `"$script`" --uninstall-autostart"
Write-Host ""
