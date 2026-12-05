# Windows acceptance: service install, health, backup, upgrade snapshot/rollback, uninstall.
# Requires PostgreSQL service and built SUP-IP.exe artifact. Does not replace NSIS GUI acceptance.
# Параметры DSN разбираются в ключи INI мастера установки ([install]) — мастер сам проверяет
# схему, создаёт сертификат HTTPS и ставит службу Windows, поэтому всё проверяется на живом сервере.
param(
  [string]$Exe = ".\SUP-IP.exe",
  [string]$Dsn = "host=127.0.0.1 port=5432 dbname=supip user=supip password=supip",
  [string]$SuperUser = "postgres",
  [string]$SuperPassword = "postgres",
  [string]$AdminPassword = "SupipAccept2026",
  [int]$Port = 8000
)
$ErrorActionPreference = "Stop"
function Ok($n, $c) { if ($c) { Write-Host "  ok  $n" } else { Write-Host "FAIL  $n"; exit 1 } }

$kv = @{}
foreach ($p in $Dsn.Split(' ')) { if ($p -match '^([A-Za-z_]+)=(.+)$') { $kv[$matches[1]] = $matches[2] } }
$pgHost = if ($kv['host']) { $kv['host'] } else { '127.0.0.1' }
$pgPort = if ($kv['port']) { $kv['port'] } else { '5432' }
$appDb = if ($kv['dbname']) { $kv['dbname'] } else { 'supip' }
$appUser = if ($kv['user']) { $kv['user'] } else { 'supip' }
$appPass = if ($kv['password']) { $kv['password'] } else { 'supip' }

$ini = @"
[install]
pg_host = $pgHost
pg_port = $pgPort
pg_super = $SuperUser
pg_super_pass = $SuperPassword
app_db = $appDb
app_user = $appUser
app_pass = $appPass
port = $Port
host = 127.0.0.1
cn = supip-acceptance
service = 1
admin_pass = $AdminPassword
"@
Set-Content -Path install.ini -Value $ini -Encoding UTF8

function Show-Diagnostics {
  # Журнал сервера и состояние службы — единственный источник причины отказа в CI,
  # где журнал job недоступен: вывод попадает в аннотацию прогона.
  foreach ($f in @("dist\data\logs\supip.log", "dist\data\logs\setup.log")) {
    if (Test-Path $f) { Write-Host "--- $f"; Get-Content $f -Tail 40 | ForEach-Object { Write-Host $_ } }
  }
  Write-Host "--- sc qc / queryex SUP-IP"
  sc.exe qc SUP-IP | ForEach-Object { Write-Host $_ }
  sc.exe queryex SUP-IP | ForEach-Object { Write-Host $_ }
  Write-Host "--- install report"
  if (Test-Path "dist\data\install-report.txt") { Get-Content "dist\data\install-report.txt" -Tail 20 | ForEach-Object { Write-Host $_ } }
}

& $Exe --install-auto install.ini
if ($LASTEXITCODE -ne 0) { Show-Diagnostics }
Ok "install-auto exit 0" ($LASTEXITCODE -eq 0)

# Мастер поднимает службу и включает HTTPS (самоподписанный сертификат): ждём ответа,
# а не фиксированную паузу — на холодном старте служба поднимается несколько секунд.
$h = $null
for ($i = 0; $i -lt 30; $i++) {
  try {
    $h = if ($PSVersionTable.PSVersion.Major -ge 6) {
      Invoke-RestMethod -Uri "https://127.0.0.1:$Port/api/health" -SkipCertificateCheck -TimeoutSec 5
    } else {
      Invoke-RestMethod -Uri "https://127.0.0.1:$Port/api/health" -TimeoutSec 5
    }
    if ($h) { break }
  } catch {
    $h = $null
    Start-Sleep -Seconds 2
  }
}
if ($null -eq $h) { Show-Diagnostics }
Ok "health отвечает" ($null -ne $h)
Ok "health ok" ($h.ok -eq $true)
Ok "health PostgreSQL" ($h.db -eq "PostgreSQL")

& $Exe --service status
Ok "service status exit 0" ($LASTEXITCODE -eq 0)
& $Exe --backup-now
Ok "backup exit 0" ($LASTEXITCODE -eq 0)
python ..\tools\make_project_docs.py
Ok "project docs generated" ($LASTEXITCODE -eq 0)
# rollback(install, snap): первым идёт каталог установки, вторым — каталог снимка
# (snapshot возвращает метаданные, а не каталог).
python -c "import deployment, tempfile; d=tempfile.mkdtemp(); m=deployment.snapshot('.', d); f=deployment.rollback('.', d); assert f, 'пустой снимок'; print('rollback ok: ' + ', '.join(f))"
Ok "program snapshot/rollback" ($LASTEXITCODE -eq 0)
& $Exe --service stop
Ok "service stop" ($LASTEXITCODE -eq 0)
& $Exe --service remove
Ok "service remove" ($LASTEXITCODE -eq 0)
Write-Host "Windows acceptance OK"
