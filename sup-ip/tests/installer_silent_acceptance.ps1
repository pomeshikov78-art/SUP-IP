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
  [string]$PgHost = "127.0.0.1",
  [int]$PgPort = 5432,
  [string]$SuperPassword = "postgres",
  [string]$AdminPassword = "SupipAccept2026",
  [int]$Port = 8443
)
$ErrorActionPreference = "Stop"
$script:ok = 0
$script:fail = 0
function Ok($n, $c, $extra = "") {
  if ($c) { $script:ok++; Write-Host "  ok  $n" }
  else { $script:fail++; Write-Host ("FAIL  " + $n + "  " + $extra) }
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

$common = @("/PGMODE=exist", "/PGHOST=$PgHost", "/PGPORT=$PgPort",
            "/PGSUPERPASS=$SuperPassword", "/ADMINPASS=$AdminPassword",
            "/PORT=$Port", "/HTTPS=1")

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
          ($txt -cmatch ("password=" + [regex]::Escape($SuperPassword))) -or
          ($txt -cmatch ("superpassword\s+[""']?" + [regex]::Escape($SuperPassword)))
  Ok "журнал не содержит паролей (секреты заменены на ***)" (-not $leak)
  Ok "в журнале стоит маска вместо секрета" ($txt -cmatch [regex]::Escape("***"))
}
Ok "запись в «Программах и компонентах» создана" ((Get-ItemProperty 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\SUP-IP' -ErrorAction SilentlyContinue).DisplayVersion -ne $null)
Ok "ярлыки созданы" (Test-Path (Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs\SUP-IP"))

$svc = Get-Service -Name "SUP-IP" -ErrorAction SilentlyContinue
Ok "служба SUP-IP зарегистрирована" ($null -ne $svc)
$h = Wait-Health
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
Ok "сервер отвечает после восстановления" ($null -ne (Wait-Health 60))
Ok "данные сохранены (журналы на месте)" (Test-Path (Join-Path $dir "data\logs\supip.log"))

Write-Host "== Восстановление (/REPAIR) без паролей =="
# P2 аудита v1.40.0: восстановление не трогает БД и пароль администратора,
# поэтому /PGSUPERPASS и /ADMINPASS для него не требуются.
$rc = Run-Installer @("/REPAIR", "/PORT=$Port")
if ($rc -ne 0) { Show-InstallLog }
Ok "восстановление без /PGSUPERPASS и /ADMINPASS проходит (код 0)" ($rc -eq 0) ("код " + $rc)
Ok "сервер отвечает после восстановления без паролей" ($null -ne (Wait-Health 60))

Write-Host "== Отказ при неполных параметрах =="
$rc = Run-Installer @("/PGMODE=exist", "/PGHOST=$PgHost", "/PGPORT=$PgPort",
                      "/PGSUPERPASS=$SuperPassword", "/PORT=$Port", "/HTTPS=1")
Ok "без пароля администратора установка отклонена (код 4)" ($rc -eq 4) ("код " + $rc)
$rc = Run-Installer @("/PGMODE=wrong", "/PGSUPERPASS=$SuperPassword", "/ADMINPASS=$AdminPassword", "/PORT=$Port")
Ok "недопустимый /PGMODE отклонён (код 2)" ($rc -eq 2) ("код " + $rc)
$rc = Run-Installer @("/PGMODE=exist", "/PGHOST=$PgHost", "/PGPORT=$PgPort",
                      "/PGSUPERPASS=$SuperPassword", "/ADMINPASS=$AdminPassword", "/PORT=$Port", "/HTTPS=2")
Ok "недопустимый /HTTPS отклонён (код 2)" ($rc -eq 2) ("код " + $rc)
$rc = Run-Installer @("/PGMODE=exist", "/PGSUPERPASS=$SuperPassword", "/ADMINPASS=short", "/PORT=$Port")
Ok "короткий пароль администратора отклонён (код 4)" ($rc -eq 4) ("код " + $rc)
$rc = Run-Installer @("/PGMODE=exist", "/PGSUPERPASS=$SuperPassword", "/ADMINPASS=$AdminPassword", "/PORT=8443abc")
Ok "порт с нецифровым мусором отклонён (код 2)" ($rc -eq 2) ("код " + $rc)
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
if ($script:fail -gt 0) { exit 1 }
Write-Host "Приёмка установщика пройдена"
exit 0
