# Останавливает локальные процессы uvicorn этого проекта (мок стенда и агент)
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -match 'uvicorn (mock_stand|motiv_agent)' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
