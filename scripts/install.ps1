# Installs email-sorter for the current user and schedules it. Safe to run again.
# Remove with:  .\scripts\install.ps1 -Uninstall
param([switch]$Uninstall)

$ErrorActionPreference = "Stop"
$TaskName = "Email Sorter"
$Repo = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Repo ".venv"

function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed with exit code $LASTEXITCODE" }
}

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "The schedule is removed. Settings remain in $env:LOCALAPPDATA\email-sorter"
    exit 0
}

if (-not (Test-Path $Venv)) {
    Invoke-Checked "python" @("-c", "import sys; sys.exit('Python 3.11 or newer is needed') if sys.version_info < (3, 11) else None")
    Invoke-Checked "python" @("-m", "venv", $Venv)
}
$Python = Join-Path $Venv "Scripts\python.exe"
Invoke-Checked $Python @("-m", "pip", "install", "--quiet", "--editable", $Repo)
Invoke-Checked $Python @("-m", "email_sorter", "setup")

$ErrorActionPreference = "Continue"  # Windows PowerShell treats any stderr text as an error
& $Python -c "from email_sorter.classify import pick_backend; from email_sorter.config import AIConfig; pick_backend(AIConfig())" 2>&1 | Out-Null
$ErrorActionPreference = "Stop"
if ($LASTEXITCODE -ne 0) {
    Write-Warning "The Claude Code command line was not found (the Claude desktop app is not enough). Install it and sign in:"
    Write-Host '  irm https://claude.ai/install.ps1 | iex'
    Write-Host '  & "$env:USERPROFILE\.local\bin\claude.exe" auth login'
}

# Starts a few minutes after sign-in and again every 4 hours while the PC is on.
# The app itself skips a start when it finished a run in the last 20 hours.
$Action = New-ScheduledTaskAction -Execute (Join-Path $Venv "Scripts\pythonw.exe") `
    -Argument "-m email_sorter run" -WorkingDirectory $Repo
$User = "$env:USERDOMAIN\$env:USERNAME"
$AtLogon = New-ScheduledTaskTrigger -AtLogOn -User $User
$AtLogon.Delay = "PT3M"
$Repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Hours 4)
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2)
$Principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $AtLogon, $Repeat `
    -Settings $Settings -Principal $Principal -Description "Sorts Gmail once a day" -Force | Out-Null

Write-Host "Done. '$TaskName' now runs about once a day while you are signed in."
Write-Host "Try it first without changes:  .\.venv\Scripts\email-sorter run --dry-run"
