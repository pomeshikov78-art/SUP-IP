# Windows acceptance: service install, health, backup, upgrade snapshot/rollback, uninstall.
# Requires PostgreSQL service and built SUP-IP.exe artifact. Does not replace NSIS GUI acceptance.
param([string]$Exe = ".\SUP-IP.exe", [string]$Dsn = "host=127.0.0.1 port=5432 dbname=supip user=supip password=supip")
$ErrorActionPreference = "Stop"
function Ok($n, $c) { if ($c) { Write-Host "  ok  $n" } else { Write-Host "FAIL  $n"; exit 1 } }

$ini = @"
[server]
host = 127.0.0.1
port = 8000
dsn = $Dsn
cert =
key =
seed = 1
"@
Set-Content -Path install.ini -Value $ini -Encoding UTF8
& $Exe --install-auto install.ini
Ok "install-auto exit 0" ($LASTEXITCODE -eq 0)
Start-Sleep -Seconds 3
$h = Invoke-RestMethod http://127.0.0.1:8000/api/health
Ok "health ok" ($h.ok -eq $true)
Ok "health PostgreSQL" ($h.db -eq "PostgreSQL")
& $Exe --service status
Ok "service status exit 0" ($LASTEXITCODE -eq 0)
& $Exe --backup-now
Ok "backup exit 0" ($LASTEXITCODE -eq 0)
python ..\tools\make_project_docs.py
Ok "project docs generated" ($LASTEXITCODE -eq 0)
python -c "import deployment, json, tempfile, os; d=tempfile.mkdtemp(); s=deployment.snapshot('.', d); deployment.rollback(s, '.'); print('rollback ok')"
Ok "program snapshot/rollback" ($LASTEXITCODE -eq 0)
& $Exe --service stop
Ok "service stop" ($LASTEXITCODE -eq 0)
& $Exe --service remove
Ok "service remove" ($LASTEXITCODE -eq 0)
Write-Host "Windows acceptance OK"
