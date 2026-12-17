# Read-only: the Windows time settings, in a fixed order, so two captures can be compared.
$ErrorActionPreference = 'Continue'
function Section($t) { "=== $t" }
Section 'w32tm /query /configuration'; & w32tm.exe /query /configuration 2>&1 | ForEach-Object { "$_" }; "exit=$LASTEXITCODE"
Section 'w32tm /query /source';        & w32tm.exe /query /source 2>&1 | ForEach-Object { "$_" }; "exit=$LASTEXITCODE"
Section 'w32tm /query /status';        & w32tm.exe /query /status 2>&1 | ForEach-Object { "$_" }; "exit=$LASTEXITCODE"
Section 'Get-Service w32time';         $s = Get-Service w32time; "Status=$($s.Status)"; "StartType=$($s.StartType)"
Section 'registry HKLM\SYSTEM\CurrentControlSet\Services\W32Time\Parameters (NtpServer, Type)'
$k = Get-Item 'HKLM:\SYSTEM\CurrentControlSet\Services\W32Time\Parameters'
foreach ($n in 'NtpServer','Type') {
  if ($k.GetValueNames() -contains $n) { "$n [$($k.GetValueKind($n))] = $($k.GetValue($n, $null, 'DoNotExpandEnvironmentNames'))" } else { "$n = (value does not exist)" }
}
