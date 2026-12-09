# СУП-ИП · настройка после распаковки единого установщика (v1.40.0)
#
# Сценарий вызывается из SUP-IP-Setup-full-Arena.exe после распаковки поставки:
#   powershell -NoProfile -ExecutionPolicy Bypass -File installer\setup_full.ps1 -Root "<каталог>" [-Silent] [-Demo]
#
# Порядок:
#   1) выбирает интерпретатор Python (runtime\python → py -3 → python), требует 3.10+;
#   2) ставит зависимости из installer\wheels (офлайн) или из сети;
#   3) при наличии installer\postgresql-setup.exe ставит PostgreSQL тихо;
#   4) рабочий режим  — server.py --install-auto (создание БД/роли, схема, HTTPS, служба Windows);
#      демо-режим    — supip.ini с profile=demo + миграции (учётные записи демо-стенда);
#   5) создаёт ярлыки «СУП-ИП» и запись в «Программах и компонентах»;
#   6) открывает браузер.
#
# Журналы: <Root>\data\logs\setup.log (мастер установки) и <Root>\data\logs\install-report.txt.
param(
  [Parameter(Mandatory = $true)][string]$Root,
  [switch]$Silent,
  [switch]$Demo,
  [string]$Port = "",
  [string]$PgHost = "127.0.0.1",
  [string]$PgPort = "5432",
  [string]$PgSuper = "postgres",
  [string]$PgSuperPass = "",
  [string]$AppDb = "supip",
  [string]$AppUser = "supip",
  [string]$ServerName = ""
)

$ErrorActionPreference = "Stop"
$logDir = Join-Path $Root "data\logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir "setup.log"

function Log([string]$text) {
  $line = "{0}  {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $text
  Write-Host $line
  try { Add-Content -Path $logFile -Value $line -Encoding UTF8 } catch { }
}
function Step([string]$text) { Log ("ШАГ: " + $text) }
function Fail([string]$text) { Log ("ОШИБКА: " + $text); exit 3 }

Log "=== СУП-ИП: настройка установки в $Root (режим: $(if ($Demo) { 'демо' } else { 'рабочий' })) ==="
if ($ServerName -eq "") { $ServerName = $env:COMPUTERNAME }
if ($Port -eq "") { $Port = $(if ($Demo) { "8000" } else { "8443" }) }

# ------------------------------------------------------------------ 1. Python
Step "Поиск интерпретатора Python 3.10+"
$py = $null
foreach ($c in @(
    @{ exe = (Join-Path $Root "runtime\python\python.exe"); prefix = @() },
    @{ exe = "py"; prefix = @("-3") },
    @{ exe = "python"; prefix = @() })) {
  try {
    $cmd = Get-Command $c.exe -ErrorAction Stop
    $ver = (& $cmd.Source @($c.prefix + @("-c", "import sys;print('%d.%d' % sys.version_info[:2])")) 2>$null)
    if ($LASTEXITCODE -eq 0 -and $ver) {
      $parts = $ver.Trim().Split(".")
      if ([int]$parts[0] -eq 3 -and [int]$parts[1] -ge 10) {
        $py = @{ exe = $cmd.Source; prefix = $c.prefix; version = $ver.Trim() }
        Log ("Python найден: " + $cmd.Source + " · " + $ver.Trim())
        break
      }
      Log ("Не подходит версия " + $ver.Trim() + ": " + $c.exe)
    }
  } catch { }
}
if (-not $py) {
  Fail ("Python 3.10+ не найден. Установите Python с python.org или положите встроенную среду в " +
        (Join-Path $Root "runtime\python") + " и повторите установку.")
}
function Py([string[]]$pyArgs) { & $py.exe @($py.prefix + $pyArgs); return $LASTEXITCODE }

# ------------------------------------------------------------------ 2. Зависимости
Step "Проверка зависимостей Python"
if ((Py @("-c", "import psycopg2")) -ne 0) {
  $wheels = Join-Path $Root "installer\wheels"
  $req = Join-Path $Root "requirements.txt"
  if (Test-Path $wheels) {
    Log ("Установка из локального набора пакетов: " + $wheels)
    if ((Py @("-m", "pip", "install", "--no-index", "--find-links", $wheels, "-r", $req)) -ne 0) {
      Fail "Не удалось установить зависимости из installer\wheels."
    }
  } else {
    Log "Локальный набор пакетов отсутствует — установка из сети"
    if ((Py @("-m", "pip", "install", "-r", $req)) -ne 0) {
      Fail "Не удалось установить psycopg2: нет сети и нет installer\wheels."
    }
  }
  if ((Py @("-c", "import psycopg2")) -ne 0) { Fail "Зависимость psycopg2 недоступна после установки." }
}
Log "Зависимости в порядке"

# ------------------------------------------------------------------ 2б. Проверки площадки (ТЗ §7.2)
# Полный набор правил — installer\preflight.py: версия и редакция Windows, разрядность,
# права администратора, возможность создания служб, компоненты, свободное место, порт,
# состав поставки. Блокирующие расхождения останавливают установку до изменений в БД.
Step "Проверки совместимости площадки установки (ТЗ §7.2)"
# СУБД на этом шаге ещё не установлена, поэтому доступность базы не проверяется —
# она проверяется при настройке приложения (шаг 4) и командой --health (шаг 14).
$pfArgs = @((Join-Path $Root "installer\preflight.py"), "--root", $Root, "--target", $Root, "--port", $Port)
$pfText = & $py.exe @($py.prefix + $pfArgs) 2>&1 | Out-String
$pfRc = $LASTEXITCODE
foreach ($line in ($pfText -split "`r?`n")) { if ($line.Trim()) { Log ("  " + $line) } }
Log ("Проверки площадки: код " + $pfRc)
if ($pfRc -eq 2) {
  Fail ("Площадка не готова к установке (код 2). Отчёт: " + (Join-Path $Root "data\preflight.txt") +
        "; журнал: " + $logFile)
}


# ------------------------------------------------------------------ 3. PostgreSQL
$pgInstaller = Join-Path $Root "installer\postgresql-setup.exe"
if (Test-Path $pgInstaller) {
  Step "Тихая установка PostgreSQL из встроенного установщика"
  if ($PgSuperPass -eq "") { Fail "Не задан пароль суперпользователя PostgreSQL (-PgSuperPass). Дефолтный пароль запрещён политикой." }
  $proc = Start-Process -FilePath $pgInstaller -Wait -PassThru -ArgumentList @(
    "--mode", "unattended", "--unattendedmodeui", "minimal",
    "--superpassword", $PgSuperPass, "--serverport", "5432")
  Log ("PostgreSQL: код установки " + $proc.ExitCode)
} else {
  Step "Проверка доступного сервера PostgreSQL"
  $svc = Get-Service -Name "postgresql*" -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($svc) { Log ("Служба СУБД: " + $svc.Name + " (" + $svc.Status + ")") }
  else { Log "Локальная служба PostgreSQL не найдена — нужен доступный сервер СУБД" }
}

# ------------------------------------------------------------------ 4. Настройка приложения
if ($Demo) {
  Step "Демо-режим: supip.ini и миграции"
  $dsn = "host=$PgHost port=$PgPort dbname=$AppDb user=$PgSuper password=$PgSuperPass"
  $iniPath = Join-Path $Root "supip.ini"
  $ini = @"
# СУП-ИП — демо-стенд (создано единым установщиком $(Get-Date -Format 'dd.MM.yyyy HH:mm'))
[server]
host = 0.0.0.0
port = $Port
dsn = $dsn
cert =
key =
seed = 1
profile = demo

[logs]
level = INFO
dir =
max_mb = 10
keep = 5
"@
  Set-Content -Path $iniPath -Value $ini -Encoding UTF8
  Log ("Конфигурация демо-стенда: " + $iniPath)
  if ((Py @((Join-Path $Root "server.py"), "--config", $iniPath, "--migrate")) -ne 0) {
    Fail "Миграции не применены: проверьте доступность PostgreSQL и dsn в supip.ini"
  }
  Log "Схема БД актуальна; демо-вход: admin / demo"
} else {
  Step "Рабочий режим: мастер установки (--install-auto)"
  $adminPass = $env:SUPIP_ADMIN_PASSWORD
  if (-not $adminPass -and -not $Silent) {
    $secure = Read-Host -AsSecureString "Пароль администратора (логин admin, не менее 10 символов)"
    $adminPass = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
      [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
  }
  if (-not $adminPass) {
    Add-Type -AssemblyName System.Web
    $adminPass = "Sp-" + [System.Web.Security.Membership]::GeneratePassword(14, 3)
    Log "Пароль администратора сгенерирован автоматически и записан в data\admin-password.txt"
    Set-Content -Path (Join-Path $Root "data\admin-password.txt") -Encoding UTF8 -Value @(
      "СУП-ИП · учётная запись администратора",
      "Логин: admin",
      "Пароль: $adminPass",
      "Смените пароль при первом входе: Администрирование → Пользователи.",
      "")
  }
  if (-not $PgSuperPass) { Fail "Не задан пароль суперпользователя PostgreSQL (-PgSuperPass). Дефолтный пароль запрещён политикой." }
  if ((Py @("-c", "import secrets")) -ne 0) { Fail "Модуль secrets недоступен — проверьте установку Python." }
  $appPass = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 20 | ForEach-Object { [char]$_ })
  $autoIni = Join-Path $logDir "install-auto.ini"
  $auto = @"
[install]
pg_host = $PgHost
pg_port = $PgPort
pg_super = $PgSuper
pg_super_pass = $PgSuperPass
app_db = $AppDb
app_user = $AppUser
app_pass = $appPass
port = $Port
host = 0.0.0.0
admin_pass = $adminPass
cn = $ServerName
service = $(if ($Silent) { "1" } else { "1" })
"@
  Set-Content -Path $autoIni -Value $auto -Encoding UTF8
  Set-ItemProperty -Path $autoIni -Name IsReadOnly -Value $false -ErrorAction SilentlyContinue
  $rc = Py @((Join-Path $Root "server.py"), "--install-auto", $autoIni)
  Remove-Item $autoIni -Force -ErrorAction SilentlyContinue   # пароли не остаются на диске
  if ($rc -ne 0) { Fail ("Мастер установки завершился с кодом " + $rc + ". Разбор: " + $logFile) }
  Log "Мастер установки отработал: конфигурация, схема, HTTPS, служба Windows"
}

# ------------------------------------------------------------------ 5. Ярлыки и запись об установке
Step "Ярлыки и запись «Программы и компоненты»"
$target = Join-Path $Root "run.bat"
$shell = New-Object -ComObject WScript.Shell
$dirs = @((Join-Path ([Environment]::GetFolderPath("Programs")) "СУП-ИП"))
if (-not $Silent) { $dirs += [Environment]::GetFolderPath("Desktop") }
foreach ($dir in $dirs) {
  try {
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $lnkPath = Join-Path $dir "СУП-ИП.lnk"
    $lnk = $shell.CreateShortcut($lnkPath)
    $lnk.TargetPath = $target
    $lnk.WorkingDirectory = $Root
    $lnk.Description = "СУП-ИП — управление проектами и инженерными расчётами"
    $lnk.Save()
    Log ("Ярлык: " + $lnkPath)
  } catch { Log ("Ярлык не создан в " + $dir + ": " + $_.Exception.Message) }
}
try {
  $verLine = Select-String -Path (Join-Path $Root "server.py") -Pattern '^VERSION\s*=\s*"([^"]+)"' | Select-Object -First 1
  $ver = if ($verLine) { $verLine.Matches[0].Groups[1].Value } else { "1.40.0" }
  $key = "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\SUP-IP"
  New-Item -Path $key -Force | Out-Null
  Set-ItemProperty -Path $key -Name DisplayName -Value ("СУП-ИП — управление проектами " + $ver)
  Set-ItemProperty -Path $key -Name DisplayVersion -Value $ver
  Set-ItemProperty -Path $key -Name Publisher -Value "СУП-ИП"
  Set-ItemProperty -Path $key -Name InstallLocation -Value $Root
  Set-ItemProperty -Path $key -Name DisplayIcon -Value $target
  Set-ItemProperty -Path $key -Name UninstallString -Value (
    "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$Root\installer\uninstall.ps1`" -Root `"$Root`"")
  Log ("Запись об установке: " + $key + " · версия " + $ver)
} catch { Log ("Запись об установке не создана: " + $_.Exception.Message) }

# ------------------------------------------------------------------ 6. Завершение
if (-not $Silent) {
  Step "Открытие веб-клиента"
  $scheme = $(if ($Demo) { "http" } else { "https" })
  try {
    Start-Process ("$scheme" + "://127.0.0.1:" + $Port + "/")
    Log ("Открыт адрес: " + $scheme + "://127.0.0.1:" + $Port + "/")
  } catch { Log "Браузер не открыт автоматически" }
}
Log ("=== Настройка завершена: " + $Root + " ===")
Write-Host ""
Write-Host ("СУП-ИП установлен в " + $Root) -ForegroundColor Green
Write-Host ("Клиент: " + $(if ($Demo) { "http" } else { "https" }) + "://127.0.0.1:" + $Port + "/")
Write-Host "Отчёт о проверках площадки: data\preflight.txt"
Write-Host "Журналы: data\logs\setup.log и data\logs\install-report.txt"
exit 0
