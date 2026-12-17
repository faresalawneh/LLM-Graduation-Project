# Restores the Windows time settings recorded in windows_time_before_20261128T144406Z.txt. Run ELEVATED.
# Before-state: service Stopped, StartType Manual,
# Parameters\NtpServer [String] "time.windows.com,0x9", Parameters\Type [String] "NTP".
$log = Join-Path $env:TEMP 'gp2_time_revert.log'
$script:failed = $false
& {
  "=== revert started $([DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ'))"
  $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
  "elevated=$admin"
  if (-not $admin) { $script:failed = $true; return }
  try {
    $key = 'HKLM:\SYSTEM\CurrentControlSet\Services\W32Time\Parameters'
    Set-ItemProperty -Path $key -Name NtpServer -Value 'time.windows.com,0x9' -Type String -ErrorAction Stop
    Set-ItemProperty -Path $key -Name Type -Value 'NTP' -Type String -ErrorAction Stop
    'registry NtpServer and Type restored'
    if ((Get-Service w32time).Status -eq 'Running') {
      & w32tm.exe /config /update 2>&1 | ForEach-Object { "$_" }; "w32tm /config /update exit=$LASTEXITCODE"
      if ($LASTEXITCODE -ne 0) { $script:failed = $true }
      Stop-Service w32time -ErrorAction Stop; 'Stop-Service w32time: done'
    }
    Set-Service w32time -StartupType Manual -ErrorAction Stop; 'Set-Service w32time -StartupType Manual: done'
  } catch { "ERROR: $($_.Exception.Message)"; $script:failed = $true }
} 2>&1 | Out-File -FilePath $log -Append -Encoding utf8
if ($script:failed) { exit 1 } else { exit 0 }
