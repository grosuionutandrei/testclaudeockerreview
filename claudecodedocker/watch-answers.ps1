<#
.SYNOPSIS
  Live viewer: shows every answer that ask-claude.ps1 -SendTo Log appends.
  Leave this running in its own PowerShell window. Ctrl+C to stop.
#>
param(
    [string]$Path = (Join-Path $PSScriptRoot "answers.log")
)

$utf8 = New-Object System.Text.UTF8Encoding $false
[Console]::OutputEncoding = $utf8

if (-not (Test-Path $Path)) { [IO.File]::WriteAllText($Path, "", $utf8) }
Write-Host "Watching $Path for new Claude answers (Ctrl+C to stop)..." -ForegroundColor Cyan
Get-Content -Path $Path -Wait -Tail 0 -Encoding UTF8
