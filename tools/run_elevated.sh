#!/usr/bin/env bash
# Run one PowerShell script elevated from WSL (UAC prompt). Usage: run_elevated.sh <script.ps1>
set -euo pipefail
PS=/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe
INNER="$(iconv -f UTF-8 -t UTF-16LE "$(realpath "$1")" | base64 -w0)"
OUTER="try { \$p = Start-Process powershell.exe -Verb RunAs -Wait -PassThru -ErrorAction Stop -ArgumentList '-NoProfile','-NonInteractive','-EncodedCommand','${INNER}'; Write-Output \"ELEVATED_EXIT=\$(\$p.ExitCode)\" } catch { Write-Output \"ELEVATION_FAILED: \$(\$_.Exception.Message)\" }"
cd /mnt/c
"$PS" -NoProfile -NonInteractive -EncodedCommand "$(printf '%s' "$OUTER" | iconv -f UTF-8 -t UTF-16LE | base64 -w0)" 2>/dev/null | tr -d '\r'
