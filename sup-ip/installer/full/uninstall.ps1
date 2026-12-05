# СУП-ИП · удаление установки, созданной единым установщиком (v1.34.0)
#   powershell -NoProfile -ExecutionPolicy Bypass -File installer\uninstall.ps1 -Root "C:\Program Files\SUP-IP" [-KeepData]
param(
  [Parameter(Mandatory = $true)][string]$Root,
  [switch]$KeepData
)
$ErrorActionPreference = "Continue"
$logDir = Join-Path $Root "data\logs"
$logFile = Join-Path $logDir "setup.log"
function Log([string]$t) {
  $line = "{0}  {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $t
  Write-Host $line
  try { Add-Content -Path $logFile -Value $line -Encoding UTF8 } catch { }
}

Log "=== СУП-ИП: удаление из $Root (данные: $(if ($KeepData) { 'сохраняются' } else { 'удаляются' })) ==="

# Останавливаем работающий сервер этого каталога, не затрагивая чужие процессы.
Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue | Where-Object {
  $_.CommandLine -and $_.CommandLine -like "*$Root*server.py*"
} | ForEach-Object {
  try { Stop-Process -Id $_.ProcessId -Force; Log ("Остановлен сервер, PID " + $_.ProcessId) } catch { }
}

foreach ($dir in @((Join-Path ([Environment]::GetFolderPath("Programs")) "СУП-ИП"), [Environment]::GetFolderPath("Desktop"))) {
  $lnk = Join-Path $dir "СУП-ИП.lnk"
  if (Test-Path $lnk) { Remove-Item $lnk -Force; Log ("Удалён ярлык: " + $lnk) }
}
Remove-Item "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\SUP-IP" -Recurse -Force -ErrorAction SilentlyContinue
Log "Запись «Программы и компоненты» удалена"

$keep = @("data")
Get-ChildItem -Path $Root -Force | Where-Object { -not ($KeepData -and $keep -contains $_.Name) } | ForEach-Object {
  try { Remove-Item $_.FullName -Recurse -Force } catch { Log ("Не удалено: " + $_.FullName + " — " + $_.Exception.Message) }
}
if (-not $KeepData) {
  try { Remove-Item $Root -Recurse -Force } catch { Log ("Каталог не удалён целиком: " + $_.Exception.Message) }
}
Log "=== Удаление завершено ==="
exit 0
