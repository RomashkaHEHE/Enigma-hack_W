# Останавливает процессы, запущенные scripts/run_local.py этой копии, — только по PID из .local/run_local.pids.
# Поиск по командной строке не используем: в раунде 1 он останавливал агентов соседних версий.
$pids = Join-Path $PSScriptRoot "..\.local\run_local.pids"
if (-not (Test-Path $pids)) { Write-Output "Нет $pids — нечего останавливать"; exit 0 }
Get-Content $pids | Where-Object { $_ -match '^\d+$' } | ForEach-Object {
  taskkill /PID $_ /T /F 2>$null | Out-Null
}
Remove-Item $pids
