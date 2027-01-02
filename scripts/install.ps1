# Installs email-sorter for the current user, or updates it. Safe to run again. Install.cmd runs this.
# Remove with Uninstall.cmd, or:  .\scripts\install.ps1 -Uninstall
param([switch]$Uninstall)

$ErrorActionPreference = "Stop"
$TaskName = "Email Sorter"
$Repo = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Repo ".venv"
$Shortcut = Join-Path ([Environment]::GetFolderPath("Programs")) "Email Sorter.lnk"

function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed with exit code $LASTEXITCODE" }
}

# The first Python that is new enough. Windows has a fake "python" that only opens the Store, so each one is tried.
function Find-Python {
    $ErrorActionPreference = "Continue"  # Windows PowerShell treats any stderr text as an error
    foreach ($Candidate in @(@("py", "-3"), @("python"), @("python3"))) {
        if (-not (Get-Command $Candidate[0] -ErrorAction SilentlyContinue)) { continue }
        $Before = @($Candidate | Select-Object -Skip 1)
        $Path = & $Candidate[0] @Before -c "import sys; print(sys.executable if sys.version_info >= (3, 11) else '')" 2>$null
        if ($LASTEXITCODE -eq 0 -and $Path) { return $Path }
    }
}

if ($Uninstall) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item $Shortcut -ErrorAction SilentlyContinue
    # The same choice as data_dir() in config.py, which cannot be asked if .venv is broken or gone
    $Data = if ($env:EMAIL_SORTER_HOME) { $env:EMAIL_SORTER_HOME } else { Join-Path $env:LOCALAPPDATA "email-sorter" }
    Write-Host "Email Sorter no longer runs. Your settings remain in $Data"
    Write-Host "You can now delete this folder: $Repo"
    exit 0
}

if (-not (Test-Path $Venv)) {
    $Found = Find-Python
    if (-not $Found) {
        Write-Host "Email Sorter needs Python 3.11 or newer. The download page opens now."
        Write-Host "Install it, then run Install again."
        Start-Process "https://www.python.org/downloads/"
        exit 1
    }
    Invoke-Checked $Found @("-m", "venv", $Venv)
}
$Python = Join-Path $Venv "Scripts\python.exe"
$Quiet = Join-Path $Venv "Scripts\pythonw.exe"  # the same Python, without a window

Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue  # so that an update takes effect
Write-Host "Installing..."
Invoke-Checked $Python @("-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--editable", "$Repo[api]")

# The app starts when you sign in and keeps running. The repeat only brings it back if it has stopped.
$Action = New-ScheduledTaskAction -Execute $Quiet -Argument "-m email_sorter app" -WorkingDirectory $Repo
$User = "$env:USERDOMAIN\$env:USERNAME"
$AtLogon = New-ScheduledTaskTrigger -AtLogOn -User $User
$AtLogon.Delay = "PT1M"
$Repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Hours 1)
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Seconds 0)  # 0 means no limit
$Principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $AtLogon, $Repeat `
    -Settings $Settings -Principal $Principal -Description "Sorts email and serves the control panel" -Force | Out-Null

$Link = (New-Object -ComObject WScript.Shell).CreateShortcut($Shortcut)
$Link.TargetPath = $Quiet
$Link.Arguments = "-m email_sorter open"
$Link.WorkingDirectory = $Repo
$Link.IconLocation = Join-Path $Repo "src\email_sorter\web\icon.ico"
$Link.Description = "Open the Email Sorter control panel"
$Link.Save()

Write-Host "Done. Email Sorter is in your Start menu. The control panel opens now."
Invoke-Checked $Python @("-m", "email_sorter", "open")
