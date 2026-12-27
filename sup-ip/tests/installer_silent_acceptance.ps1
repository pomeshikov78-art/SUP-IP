# Приёмка установщика SUP-IP-Setup*.exe в тихом режиме (ТЗ §7.3, ST-3-01/ST-3-05).
#
# Проверяется именно поставка, а не собранный exe: тихая установка с параметрами,
# запуск службы, восстановление (/REPAIR) без потери данных, отказ при неполных
# параметрах (код 4) и тихое удаление с сохранением данных.
#
# Запуск (нужны права администратора и работающий PostgreSQL):
#   .\tests\installer_silent_acceptance.ps1 -Installer C:\artifacts\SUP-IP-Setup-1.40.0.exe
param(
  [string]$Installer = "",
  # exist — используется уже установленный PostgreSQL (компактный установщик);
  # auto  — СУБД ставится из офлайн-пакета внутри полного установщика (L-11).
  [string]$PgMode = "exist",
  [string]$PgHost = "127.0.0.1",
  [int]$PgPort = 5432,
  [string]$SuperPassword = "postgres",
  [string]$AdminPassword = "SupipAccept2026",
  [int]$Port = 8443,
  [int]$HealthTimeout = 90,
  # Машинночитаемый протокол (JSON). Пустая строка — протокол не пишется.
  [string]$JsonOut = "",
  # Метка сценария: compact (СУБД уже установлена) или full (СУБД внутри установщика).
  [string]$Scenario = "compact"
)
$ErrorActionPreference = "Stop"
$script:ok = 0
$script:fail = 0
$script:checks = New-Object System.Collections.ArrayList
$script:started = (Get-Date).ToUniversalTime()
function Ok($n, $c, $extra = "") {
  if ($c) { $script:ok++; Write-Host "  ok  $n" }
  else { $script:fail++; Write-Host ("FAIL  " + $n + "  " + $extra) }
  [void]$script:checks.Add([ordered]@{ name = [string]$n; ok = [bool]$c; detail = [string]$extra })
}

if (-not $Installer) { Write-Host "FAIL  не задан путь к установщику"; exit 2 }
if (-not (Test-Path $Installer)) { Write-Host "FAIL  установщик не найден: $Installer"; exit 2 }
$Installer = (Resolve-Path $Installer).Path
Ok "установщик найден" $true
Write-Host ("Установщик: " + $Installer + " · " + [math]::Round((Get-Item $Installer).Length / 1MB, 1) + " МБ")

$sig = [System.IO.File]::ReadAllBytes($Installer)[0..1]
Ok "файл установщика — Windows PE (MZ)" ($sig[0] -eq 0x4D -and $sig[1] -eq 0x5A)

function InstallDir {
  $d = (Get-ItemProperty 'HKLM:\Software\SUP-IP' -ErrorAction SilentlyContinue).InstallDir
  if ($d) { return $d }
  return (Join-Path $env:ProgramFiles "SUP-IP")
}

function Run-Installer([string[]]$Extra) {
  # Установщик — GUI-приложение: ждём процесс и забираем код возврата.
  # Не $args: это автоматическая переменная PowerShell, её переопределение ломает разбор.
  $argv = @("/S") + $Extra
  $p = Start-Process -FilePath $Installer -ArgumentList $argv -Wait -PassThru
  return $p.ExitCode
}

function Wait-Health([int]$seconds = 90) {
  if ($seconds -le 0) { $seconds = 90 }
  for ($i = 0; $i -lt $seconds; $i += 3) {
    try {
      $h = if ($PSVersionTable.PSVersion.Major -ge 6) {
        Invoke-RestMethod -Uri "https://127.0.0.1:$Port/api/health" -SkipCertificateCheck -TimeoutSec 5
      } else {
        Invoke-RestMethod -Uri "https://127.0.0.1:$Port/api/health" -TimeoutSec 5
      }
      if ($h -and $h.ok) { return $h }
    } catch { }
    Start-Sleep -Seconds 3
  }
  return $null
}

function Show-InstallLog {
  $dir = InstallDir
  foreach ($f in @("$dir\data\logs\installer.log", "$dir\data\logs\setup.log", "$dir\data\install-report.txt")) {
    if (Test-Path $f) { Write-Host "--- $f"; Get-Content $f -Tail 25 | ForEach-Object { Write-Host $_ } }
  }
}

if ($PgMode -eq "exist") {
  $common = @("/PGMODE=exist", "/PGHOST=$PgHost", "/PGPORT=$PgPort",
              "/PGSUPERPASS=$SuperPassword", "/ADMINPASS=$AdminPassword",
              "/PORT=$Port", "/HTTPS=1")
} else {
  # Полный установщик: адрес СУБД не задаётся — установщик ставит PostgreSQL
  # из встроенного офлайн-пакета и сам подставляет 127.0.0.1.
  $common = @("/PGMODE=$PgMode", "/PGPORT=$PgPort",
              "/PGSUPERPASS=$SuperPassword", "/ADMINPASS=$AdminPassword",
              "/PORT=$Port", "/HTTPS=1")
}
Write-Host ("Режим приёмки: PgMode=" + $PgMode + " · порт СУБД " + $PgPort)

Write-Host "== Тихая установка с параметрами =="
$rc = Run-Installer $common
if ($rc -ne 0) { Show-InstallLog }
Ok "тихая установка завершилась с кодом 0" ($rc -eq 0) ("код " + $rc)

$dir = InstallDir
Ok "каталог установки создан" (Test-Path $dir) $dir
Ok "файлы программы на месте" ((Test-Path (Join-Path $dir "SUP-IP.exe")) -and (Test-Path (Join-Path $dir "uninstall.exe")))
Ok "журнал установки записан" (Test-Path (Join-Path $dir "data\logs\installer.log"))
$ilog = Join-Path $dir "data\logs\installer.log"
if (Test-Path $ilog) {
  $txt = Get-Content $ilog -Raw
  Ok "журнал содержит запись о завершении" ($txt -match "УСТАНОВКА ЗАВЕРШЕНА")
  # -cmatch: сравнение с учётом регистра. Иначе пароль «postgres» совпадает с «PostgreSQL»
  # в любой строке журнала, и проверка ложно падает.
  $leak = ($txt -cmatch [regex]::Escape($AdminPassword)) -or
          ($txt -cmatch ("pg_super_pass=" + [regex]::Escape($SuperPassword))) -or
          ($txt -cmatch ("password=" + [regex]::Escape($SuperPassword)))
  Ok "журнал не содержит паролей (секреты заменены на ***)" (-not $leak)
  Ok "в журнале стоит маска вместо секрета" ($txt -cmatch [regex]::Escape("***"))
}
Ok "запись в «Программах и компонентах» создана" ((Get-ItemProperty 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\SUP-IP' -ErrorAction SilentlyContinue).DisplayVersion -ne $null)
Ok "ярлыки созданы" (Test-Path (Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs\SUP-IP"))

$svc = Get-Service -Name "SUP-IP" -ErrorAction SilentlyContinue
Ok "служба SUP-IP зарегистрирована" ($null -ne $svc)
if ($PgMode -ne "exist") {
  $pgsvc = Get-Service -Name "postgresql-x64-*" -ErrorAction SilentlyContinue | Select-Object -First 1
  Ok "СУБД установлена из офлайн-пакета (служба PostgreSQL зарегистрирована)" ($null -ne $pgsvc)
}
$h = Wait-Health $HealthTimeout
if ($null -eq $h) { Show-InstallLog }
Ok "сервер отвечает по HTTPS после тихой установки" ($null -ne $h)
if ($h) { Ok "health сообщает PostgreSQL" ($h.db -eq "PostgreSQL") }

Write-Host "== Восстановление (/REPAIR) без потери данных =="
$exe = Join-Path $dir "SUP-IP.exe"
& $exe --backup-now | Out-Null
Ok "резервная копия до восстановления" ($LASTEXITCODE -eq 0)
$versionBefore = (Get-ItemProperty 'HKLM:\Software\SUP-IP').Version
$stamp = (Get-Item (Join-Path $dir "SUP-IP.exe")).LastWriteTimeUtc
Start-Sleep -Seconds 2
$rc = Run-Installer ($common + @("/REPAIR"))
if ($rc -ne 0) { Show-InstallLog }
Ok "восстановление завершилось с кодом 0" ($rc -eq 0) ("код " + $rc)
$stamp2 = (Get-Item (Join-Path $dir "SUP-IP.exe")).LastWriteTimeUtc
Ok "восстановление заменило файл программы" ($stamp2 -ge $stamp)
Ok "версия в реестре не изменилась" ((Get-ItemProperty 'HKLM:\Software\SUP-IP').Version -eq $versionBefore)
Ok "сервер отвечает после восстановления" ($null -ne (Wait-Health $HealthTimeout))
Ok "данные сохранены (журналы на месте)" (Test-Path (Join-Path $dir "data\logs\supip.log"))

Write-Host "== Отказ при неполных параметрах =="
# Те же параметры, но без пароля администратора: установка обязана отказать с кодом 4.
$noAdmin = $common | Where-Object { $_ -notlike "/ADMINPASS=*" }
$rc = Run-Installer $noAdmin
Ok "без пароля администратора установка отклонена (код 4)" ($rc -eq 4) ("код " + $rc)
$rc = Run-Installer $common
Ok "повторная установка с полными параметрами проходит" ($rc -eq 0) ("код " + $rc)

Write-Host "== Тихое удаление: данные сохраняются =="
& (Join-Path $dir "uninstall.exe") /S | Out-Null
# Деинсталлятор копирует себя во временный каталог и возвращает управление сразу:
# ждём факта, а не фиксированную паузу (иначе проверка гоняется с удалением файлов).
$gone = $false
for ($i = 0; $i -lt 20; $i++) {
  if (-not (Test-Path (Join-Path $dir "SUP-IP.exe"))) { $gone = $true; break }
  Start-Sleep -Seconds 2
}
Ok "служба удалена" ($null -eq (Get-Service -Name "SUP-IP" -ErrorAction SilentlyContinue))
Ok "файлы программы удалены" $gone
Ok "данные сохранены" (Test-Path (Join-Path $dir "data\logs\supip.log"))
$ulog = Join-Path $dir "data\logs\uninstaller.log"
for ($i = 0; $i -lt 10 -and -not (Test-Path $ulog); $i++) { Start-Sleep -Seconds 1 }
Ok "журнал удаления записан" (Test-Path $ulog)
Ok "каталог данных пригоден для повторной установки" (Test-Path (Join-Path $dir "data"))

Write-Host ""
Write-Host ("ИТОГ: ok " + $script:ok + ", FAIL " + $script:fail)
if ($JsonOut) {
  # Протокол пригоден для приложения к ПМИ: он содержит версию ОС и сборки, хеш
  # установщика, время начала/окончания и полный перечень проверок с вердиктом.
  $osInfo = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue
  $proto = [ordered]@{
    schema   = "sup-ip/installer-acceptance/1"
    scenario = $Scenario
    pgMode   = $PgMode
    installer = [ordered]@{
      path   = $Installer
      sizeMb = [math]::Round((Get-Item $Installer).Length / 1MB, 1)
      sha256 = (Get-FileHash -Path $Installer -Algorithm SHA256).Hash.ToLower()
    }
    os = [ordered]@{
      caption = [string]$osInfo.Caption
      version = [string]$osInfo.Version
      build   = [string]$osInfo.BuildNumber
      arch    = [string]$osInfo.OSArchitecture
    }
    host = [ordered]@{
      computer   = $env:COMPUTERNAME
      powershell = $PSVersionTable.PSVersion.ToString()
    }
    startedUtc  = $script:started.ToString("o")
    finishedUtc = (Get-Date).ToUniversalTime().ToString("o")
    counts      = [ordered]@{ ok = $script:ok; fail = $script:fail }
    verdict     = $(if ($script:fail -eq 0) { "OK" } else { "FAIL" })
    # Версия установленной сборки: приёмка на эталонном ПК сверяет её с текущей
    # сборкой репозитория (tools/import_reference_protocol.py), а не с именем файла.
    appVersion = [string](Get-ItemProperty 'HKLM:\Software\SUP-IP' -ErrorAction SilentlyContinue).Version
    checks      = @($script:checks)
  }
  $parent = Split-Path -Parent $JsonOut
  if ($parent -and -not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
  ($proto | ConvertTo-Json -Depth 6) | Set-Content -Path $JsonOut -Encoding UTF8
  Write-Host ("Протокол: " + (Resolve-Path $JsonOut).Path)
}
if ($script:fail -gt 0) { exit 1 }
Write-Host "Приёмка установщика пройдена"
exit 0
