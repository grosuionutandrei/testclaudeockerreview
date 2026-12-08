<#
.SYNOPSIS
  Send one prompt to Claude Code in the always-running "claude-bg" container
  and send the answer where you choose. No interactive window needed.

.DESCRIPTION
  -SendTo picks where the answer goes:
    Console    print it here (default; can be captured: $a = .\ask-claude.ps1 ...)
    Clipboard  copy it, ready to paste anywhere
    File       write it to -Path (default: answer.md next to this script), replacing it
    Log        append it to -Path (default: answers.log), with a header line.
               Watch it live in another window with: .\watch-answers.ps1
    Notepad    write it to -Path (default: answer.md) and open it in Notepad
    Popup      show it in a message box
  Several at once also works: -SendTo Console,Clipboard,Log

.EXAMPLE
  .\ask-claude.ps1 "List the files in /workspace"

.EXAMPLE
  .\ask-claude.ps1 "Summarize main.py" -SendTo Clipboard

.EXAMPLE
  git diff | .\ask-claude.ps1 "Review this diff for bugs" -SendTo Log

.EXAMPLE
  .\ask-claude.ps1 "Explain the Dockerfile" -SendTo File -Path E:\claudecodedocker\out\dockerfile.md

.EXAMPLE
  # Allow Claude to edit files and run Python, without asking
  .\ask-claude.ps1 "Fix the failing test in tests/" -AllowedTools "Read,Grep,Glob,Edit,Write,Bash(python3 *)" -PermissionMode acceptEdits
#>
[CmdletBinding()]
param(
    # What to ask Claude.
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$Prompt,

    # Where the answer goes (one or more): Console, Clipboard, File, Log, Notepad, Popup
    [string[]]$SendTo = @("Console"),

    # File used by -SendTo File / Log / Notepad.
    [string]$Path,

    # Tools Claude may use without asking. Default: read-only.
    [string]$AllowedTools = "Read,Grep,Glob",

    # Optional: default, acceptEdits, plan, bypassPermissions
    [string]$PermissionMode,

    # Return the full JSON (result, cost, session_id, ...) instead of plain text.
    [switch]$Json,

    # Optional text piped in, sent to Claude together with the prompt.
    [Parameter(ValueFromPipeline = $true)]
    [string]$InputText
)

begin {
    # "Continue": docker prints status lines on stderr, which Windows
    # PowerShell would otherwise turn into terminating errors.
    $ErrorActionPreference = "Continue"
    $compose = Join-Path $PSScriptRoot "docker-compose.yml"
    $piped = New-Object System.Collections.Generic.List[string]

    # Accept "File,Log" as one string too (that is how "powershell -File" passes lists).
    $valid = "Console", "Clipboard", "File", "Log", "Notepad", "Popup"
    $SendTo = @($SendTo | ForEach-Object { $_ -split "," } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    foreach ($d in $SendTo) {
        if ($valid -notcontains $d) { throw "Unknown -SendTo '$d'. Use one or more of: $($valid -join ', ')" }
    }

    # UTF-8 both ways (Windows PowerShell defaults to ASCII/OEM otherwise).
    $utf8 = New-Object System.Text.UTF8Encoding $false
    $OutputEncoding = $utf8
    [Console]::OutputEncoding = $utf8
}

process {
    if ($null -ne $InputText) { $piped.Add($InputText) }
}

end {
    # Make sure the background container is running (does nothing if it already is).
    docker compose -f $compose up -d --quiet-pull claude-bg 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not start the claude-bg container. Is Docker Desktop running?" }

    $claudeArgs = @("claude", "-p", $Prompt, "--allowedTools", $AllowedTools)
    if ($PermissionMode) { $claudeArgs += @("--permission-mode", $PermissionMode) }
    if ($Json) { $claudeArgs += @("--output-format", "json") }

    $execArgs = @("compose", "-f", $compose, "exec", "-T", "claude-bg") + $claudeArgs

    # Run Claude and capture the answer.
    if ($piped.Count -gt 0) {
        $lines = ($piped -join "`n") | & docker @execArgs
    } else {
        $lines = & docker @execArgs
    }
    $code = $LASTEXITCODE
    $answer = ($lines | ForEach-Object { "$_" }) -join [Environment]::NewLine

    if ($code -ne 0) {
        Write-Error "Claude exited with code $code."
        if ($answer) { Write-Output $answer }
        exit $code
    }

    # Send the answer to each chosen destination.
    foreach ($dest in $SendTo) {
        switch ($dest) {
            "Console" {
                Write-Output $answer
            }
            "Clipboard" {
                Set-Clipboard -Value $answer
                Write-Host "Answer copied to the clipboard." -ForegroundColor Green
            }
            { $_ -in "File", "Notepad" } {
                $file = if ($Path) { $Path } else { Join-Path $PSScriptRoot "answer.md" }
                $dir = Split-Path -Parent $file
                if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
                [IO.File]::WriteAllText($file, $answer + [Environment]::NewLine, $utf8)
                if ($dest -eq "Notepad") {
                    Start-Process notepad.exe -ArgumentList "`"$file`""
                } else {
                    Write-Host "Answer written to $file" -ForegroundColor Green
                }
            }
            "Log" {
                $file = if ($Path) { $Path } else { Join-Path $PSScriptRoot "answers.log" }
                $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
                $entry = "===== $stamp | $Prompt =====" + [Environment]::NewLine + $answer + [Environment]::NewLine + [Environment]::NewLine
                [IO.File]::AppendAllText($file, $entry, $utf8)
                Write-Host "Answer appended to $file" -ForegroundColor Green
            }
            "Popup" {
                Add-Type -AssemblyName PresentationFramework
                [void][System.Windows.MessageBox]::Show($answer, "Claude: $Prompt")
            }
        }
    }
    exit 0
}
