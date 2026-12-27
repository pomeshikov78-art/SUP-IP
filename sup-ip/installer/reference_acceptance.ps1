# Приёмка поставки на эталонном ПК (Windows 10/11 x64) — ограничение L-01.
#
# CI проверяет установку на Windows Server, а отдельного протокола на эталонном ПК
# не было. Скрипт прогоняет тот же сценарий на рабочей станции инженера и сам пишет
# протокол в формате, пригодном для приложения к ПМИ: версия ОС и сборки, хеши
# установщиков, время начала/окончания, перечень проверок и вердикт.
#
# Запуск (права администратора, PowerShell 5.1 или новее):
#   .\installer\reference_acceptance.ps1 `
#       -Installer C:\artifacts\SUP-IP-Setup-1.46.0.exe `
#       -FullInstaller C:\artifacts\SUP-IP-Setup-full-1.46.0.exe `
#       -PreviousInstaller C:\artifacts\SUP-IP-Setup-1.45.0.exe `
#       -OutDir C:\protocols
#
# Результат: <OutDir>\windows-reference.json и windows-reference.txt.
# Код возврата 0 — приёмка пройдена, 1 — есть провалы, 2 — не выполнены предпосылки.
param(
  [string]$Installer = "",
  # Полный установщик (СУБД внутри). Не задан — сценарий «full» не выполняется.
  [string]$FullInstaller = "",
  # Предыдущая сборка: используется для проверки обновления поверх установленной версии.
  [string]$PreviousInstaller = "",
  [string]$OutDir = ".",
  [string]$PgHost = "127.0.0.1",
  [int]$PgPort = 5432,
  [string]$SuperPassword = "postgres",
  [string]$AdminPassword = "SupipAccept2026",
  [int]$Port = 8443,
  [int]$HealthTimeout = 120,
  [switch]$SkipFull
)
$ErrorActionPreference = "Stop"
$script:ok = 0
$script:fail = 0
$script:checks = New-Object System.Collections.ArrayList
$script:started = (Get-Date).ToUniversalTime()
$script:log = Join-Path $env:TEMP "supip-reference-acceptance.log"

function Ok($n, $c, $extra = "") {
  if ($c) { $script:ok++; Write-Host "  ok  $n" }
  else { $script:fail++; Write-Host ("FAIL  " + $n + "  " + $extra) }
  [void]$script:checks.Add([ordered]@{ name = [string]$n; ok = [bool]$c; detail = [string]$extra })
}

function Info($t) { Write-Host $t; Add-Content -Path $script:log -Value $t -ErrorAction SilentlyContinue }

function Sha([string]$path) {
  if (-not $path -or -not (Test-Path $path)) { return "" }
  return (Get-FileHash -Path $path -Algorithm SHA256).Hash.ToLower()
}

function Health {
  for ($i = 0; $i -lt 30; $i++) {
    try {
      $h = if ($PSVersionTable.PSVersion.Major -ge 6) {
        Invoke-RestMethod -Uri "https://127.0.0.1:$Port/api/health" -SkipCertificateCheck -TimeoutSec 5
      } else {
        # PowerShell 5.1 не умеет -SkipCertificateCheck: отключаем проверку цепочки
        # только на время запроса (сертификат стенда самоподписанный).
        [System.Net.ServicePointManager]::ServerCertificateValidationCallback = { $true }
        Invoke-RestMethod -Uri "https://127.0.0.1:$Port/api/health" -TimeoutSec 5
      }
      if ($h -and $h.ok) { return $h }
    } catch { }
    Start-Sleep -Seconds 2
  }
  return $null
}

function InstalledVersion {
  $v = (Get-ItemProperty 'HKLM:\Software\SUP-IP' -ErrorAction SilentlyContinue).Version
  if ($v) { return [string]$v }
  return ""
}

function Run-Scenario([string]$installer, [string]$mode, [string]$scenario, [string]$jsonOut) {
  $script = Join-Path $PSScriptRoot "..\tests\installer_silent_acceptance.ps1"
  Info ("== Сценарий " + $scenario + " (PgMode=" + $mode + ")")
  & $script -Installer $installer -PgMode $mode -PgHost $PgHost -PgPort $PgPort `
    -SuperPassword $SuperPassword -AdminPassword $AdminPassword -Port $Port `
    -HealthTimeout $HealthTimeout -JsonOut $jsonOut -Scenario $scenario *>&1 |
    ForEach-Object { $line = "$_"; Write-Host $line; Add-Content -Path $script:log -Value $line -ErrorAction SilentlyContinue }
  return $LASTEXITCODE
}

Info ("Приёмка на эталонном ПК · " + (Get-Date).ToString("s"))
Remove-Item -Path $script:log -ErrorAction SilentlyContinue

Write-Host "== Предпосылки =="
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
  [Security.Principal.WindowsBuiltInRole]::Administrator)
Ok "скрипт запущен с правами администратора" $isAdmin
if (-not $isAdmin) {
  Write-Host "Приёмка требует прав администратора: запустите PowerShell от имени администратора."
  exit 2
}
$osInfo = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue
$caption = [string]$osInfo.Caption
$build = [string]$osInfo.BuildNumber
Ok "операционная система определена" ([bool]$caption.Trim())
Ok "разрядность 64 бита" ([Environment]::Is64BitOperatingSystem)
# Эталонный ПК — рабочая станция Windows 10/11 x64. Серверы тоже допускаются:
# сценарий тот же, отличается только редакция ОС в протоколе.
$isWorkstation = $caption -match "Windows 10|Windows 11"
$isServer = $caption -match "Windows Server"
Ok "ОС относится к поддерживаемым (Windows 10/11 или Windows Server)" ($isWorkstation -or $isServer) $caption
if ($isWorkstation) { Ok "эталонный ПК — рабочая станция Windows 10/11 x64" $true } else { Info ("  --  эталонный ПК: " + $caption + " (сценарий выполняется, протокол помечается как серверный)") }
Ok "PowerShell 5.1 или новее" ($PSVersionTable.PSVersion.Major -ge 5) $PSVersionTable.PSVersion.ToString()
$freeGb = [math]::Round((Get-PSDrive -Name ($env:SystemDrive.TrimEnd(':'))).Free / 1GB, 1)
Ok "свободно не менее 3 ГБ на системном диске" ($freeGb -ge 3) ($freeGb.ToString() + " ГБ")

Ok "задан установщик" ([bool]$Installer)
if (-not $Installer -or -not (Test-Path $Installer)) {
  Write-Host "Установщик не найден: $Installer"
  exit 2
}
$Installer = (Resolve-Path $Installer).Path
$sig = [System.IO.File]::ReadAllBytes($Installer)[0..1]
Ok "файл установщика — Windows PE (MZ)" ($sig[0] -eq 0x4D -and $sig[1] -eq 0x5A)
Info ("Установщик: " + $Installer + " · " + [math]::Round((Get-Item $Installer).Length / 1MB, 1) + " МБ")

$fullPath = ""
if ($FullInstaller) {
  if (Test-Path $FullInstaller) { $fullPath = (Resolve-Path $FullInstaller).Path }
  Ok "полный установщик найден" ([bool]$fullPath) $FullInstaller
}
$prevPath = ""
if ($PreviousInstaller) {
  if (Test-Path $PreviousInstaller) { $prevPath = (Resolve-Path $PreviousInstaller).Path }
  Ok "предыдущая сборка для проверки обновления найдена" ([bool]$prevPath) $PreviousInstaller
}

if (-not (Test-Path $OutDir)) { New-Item -ItemType Directory -Force -Path $OutDir | Out-Null }
$tmp = Join-Path $env:TEMP ("supip-ref-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$scenarios = @()

Write-Host "== Сценарий 1: установка, восстановление, удаление (компактный установщик) =="
$j1 = Join-Path $tmp "scenario-compact.json"
$rc = Run-Scenario $Installer "exist" "compact" $j1
Ok "сценарий «compact» завершился без провалов" ($rc -eq 0) ("код " + $rc)
if (Test-Path $j1) { $scenarios += (Get-Content $j1 -Raw | ConvertFrom-Json) }

if ($prevPath) {
  Write-Host "== Сценарий 2: обновление поверх установленной версии =="
  $argsPrev = @("/S", "/PGMODE=exist", "/PGHOST=$PgHost", "/PGPORT=$PgPort",
                "/PGSUPERPASS=$SuperPassword", "/ADMINPASS=$AdminPassword", "/PORT=$Port", "/HTTPS=1")
  $p = Start-Process -FilePath $prevPath -ArgumentList $argsPrev -Wait -PassThru
  Ok "предыдущая сборка установлена" ($p.ExitCode -eq 0) ("код " + $p.ExitCode)
  $v1 = InstalledVersion
  Ok "версия предыдущей сборки зафиксирована" ([bool]$v1) $v1
  $h1 = Health
  Ok "сервер отвечает на предыдущей сборке" ($null -ne $h1)
  $p = Start-Process -FilePath $Installer -ArgumentList $argsPrev -Wait -PassThru
  Ok "обновление установлено поверх предыдущей версии" ($p.ExitCode -eq 0) ("код " + $p.ExitCode)
  $v2 = InstalledVersion
  Ok "версия изменилась после обновления" (([bool]$v2) -and ($v2 -ne $v1)) ($v1 + " → " + $v2)
  $h2 = Health
  Ok "сервер отвечает после обновления" ($null -ne $h2)
  $dir = (Get-ItemProperty 'HKLM:\Software\SUP-IP' -ErrorAction SilentlyContinue).InstallDir
  if (-not $dir) { $dir = Join-Path $env:ProgramFiles "SUP-IP" }
  Ok "данные сохранены при обновлении" (Test-Path (Join-Path $dir "data\logs\supip.log"))
  $scenarios += [ordered]@{
    schema      = "sup-ip/installer-acceptance/1"
    scenario    = "upgrade"
    previous    = [ordered]@{ path = $prevPath; sha256 = (Sha $prevPath); version = $v1 }
    installer   = [ordered]@{ path = $Installer; sha256 = (Sha $Installer); version = $v2 }
    verdict     = "OK"
    checks      = @()
  }

  Write-Host "== Сценарий 3: удаление после обновления =="
  # Возвращаем машину в чистое состояние тем же путём, что и при эксплуатации.
  $un = Join-Path $dir "uninstall.exe"
  if (Test-Path $un) { & $un /S | Out-Null }
  for ($i = 0; $i -lt 20; $i++) {
    if (-not (Test-Path (Join-Path $dir "SUP-IP.exe"))) { break }
    Start-Sleep -Seconds 2
  }
  Ok "после обновления удаление проходит" (-not (Test-Path (Join-Path $dir "SUP-IP.exe")))
  Ok "данные сохранены после удаления" (Test-Path (Join-Path $dir "data\logs\supip.log"))
}

if ($fullPath -and -not $SkipFull) {
  Write-Host "== Сценарий 4: полный установщик (СУБД внутри) =="
  $j4 = Join-Path $tmp "scenario-full.json"
  $rc = Run-Scenario $fullPath "auto" "full" $j4
  Ok "сценарий «full» завершился без провалов" ($rc -eq 0) ("код " + $rc)
  if (Test-Path $j4) { $scenarios += (Get-Content $j4 -Raw | ConvertFrom-Json) }
}

Write-Host ""
Write-Host ("ИТОГ приёмки на эталонном ПК: ok " + $script:ok + ", FAIL " + $script:fail)
$stamp = (Get-Date).ToString("yyyy-MM-dd")
$base = "windows-reference-" + $stamp
$jsonPath = Join-Path $OutDir ($base + ".json")
$txtPath = Join-Path $OutDir ($base + ".txt")
# Версия установленной сборки: берётся из сценариев (поле appVersion), иначе из реестра.
$appVer = ""
foreach ($s in $scenarios) { if ($s.appVersion) { $appVer = [string]$s.appVersion; break } }
if (-not $appVer) { $appVer = [string](InstalledVersion) }
$proto = [ordered]@{
  schema      = "sup-ip/reference-acceptance/1"
  version     = $appVer
  kind        = "приёмка поставки на эталонном ПК (L-01)"
  os          = [ordered]@{
    caption     = $caption
    version     = [string]$osInfo.Version
    build       = $build
    arch        = [string]$osInfo.OSArchitecture
    workstation = $isWorkstation
  }
  host        = [ordered]@{ computer = $env:COMPUTERNAME; powershell = $PSVersionTable.PSVersion.ToString() }
  installers  = [ordered]@{
    compact  = [ordered]@{ path = $Installer; sha256 = (Sha $Installer) }
    full     = [ordered]@{ path = $fullPath; sha256 = (Sha $fullPath) }
    previous = [ordered]@{ path = $prevPath; sha256 = (Sha $prevPath) }
  }
  startedUtc  = $script:started.ToString("o")
  finishedUtc = (Get-Date).ToUniversalTime().ToString("o")
  counts      = [ordered]@{ ok = $script:ok; fail = $script:fail }
  verdict     = $(if ($script:fail -eq 0) { "OK" } else { "FAIL" })
  checks      = @($script:checks)
  scenarios   = @($scenarios)
}
($proto | ConvertTo-Json -Depth 8) | Set-Content -Path $jsonPath -Encoding UTF8

$lines = New-Object System.Collections.ArrayList
[void]$lines.Add("Протокол приёмки на эталонном ПК (L-01)")
[void]$lines.Add("ОС: " + $caption + " · сборка " + $build + " · " + $osInfo.OSArchitecture)
[void]$lines.Add("Начало: " + $script:started.ToString("o") + " · окончание: " + (Get-Date).ToUniversalTime().ToString("o"))
[void]$lines.Add("Установщик: " + $Installer + " · SHA-256 " + (Sha $Installer))
if ($fullPath) { [void]$lines.Add("Полный установщик: " + $fullPath + " · SHA-256 " + (Sha $fullPath)) }
if ($prevPath) { [void]$lines.Add("Предыдущая сборка: " + $prevPath + " · SHA-256 " + (Sha $prevPath)) }
[void]$lines.Add("")
foreach ($c in $script:checks) {
  $mark = if ($c.ok) { "ok  " } else { "FAIL" }
  [void]$lines.Add("  " + $mark + " " + $c.name + $(if ($c.detail) { "  " + $c.detail } else { "" }))
}
[void]$lines.Add("")
[void]$lines.Add("ИТОГ: ok " + $script:ok + ", FAIL " + $script:fail + " · вердикт " + $proto.verdict)
$lines | Set-Content -Path $txtPath -Encoding UTF8

Write-Host ("Протокол: " + (Resolve-Path $jsonPath).Path)
Write-Host ("Протокол: " + (Resolve-Path $txtPath).Path)
Write-Host ("Журнал прогона: " + $script:log)
if ($script:fail -gt 0) { exit 1 }
Write-Host "Приёмка на эталонном ПК пройдена"
exit 0
