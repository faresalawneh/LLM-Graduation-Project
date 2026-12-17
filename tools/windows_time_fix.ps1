# Card P1: sync Windows time for a GPU run. Run ELEVATED. Undo with windows_time_revert.ps1.
$log = Join-Path $env:TEMP 'gp2_time_fix.log'
$script:failed = $false
& {
  "=== fix started $([DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ'))"
  $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
  "elevated=$admin"
  if (-not $admin) { $script:failed = $true; return }
  try {
    Set-Service w32time -StartupType Automatic -ErrorAction Stop; 'Set-Service w32time -StartupType Automatic: done'
    Start-Service w32time -ErrorAction Stop; 'Start-Service w32time: done'
  } catch { "ERROR: $($_.Exception.Message)"; $script:failed = $true; return }
  '--- w32tm /config'
  & w32tm.exe /config '/manualpeerlist:time.windows.com,0x9 ntp.ubuntu.com,0x9' /syncfromflags:manual /update 2>&1 | ForEach-Object { "$_" }
  "exit=$LASTEXITCODE"; if ($LASTEXITCODE -ne 0) { $script:failed = $true; return }
  '--- w32tm /resync /force'
  & w32tm.exe /resync /force 2>&1 | ForEach-Object { "$_" }
  "exit=$LASTEXITCODE"; if ($LASTEXITCODE -ne 0) { $script:failed = $true; return }
  '--- w32tm /query /status'
  & w32tm.exe /query /status 2>&1 | ForEach-Object { "$_" }
} 2>&1 | Out-File -FilePath $log -Append -Encoding utf8
if ($script:failed) { exit 1 } else { exit 0 }
