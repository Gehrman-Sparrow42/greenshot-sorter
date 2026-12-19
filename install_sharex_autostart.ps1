# Start ShareX elevated at logon, without a UAC prompt each time.
#
# Games that run as administrator block hotkeys for normal-privilege apps
# (Windows UIPI), so a non-elevated ShareX misses F13/F14/Ctrl+8 in those games.
# The account must be a member of Administrators. Run this once from an
# elevated PowerShell signed in as that account (not a separate admin account).
#Requires -RunAsAdministrator
param(
    [string]$ShareX = "$env:LOCALAPPDATA\Programs\ShareX\ShareX.exe",
    [string]$TaskName = 'ShareX (elevated)'
)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $ShareX)) {
    throw "ShareX not found: $ShareX. Run this as the account that uses ShareX, not a separate admin account."
}

$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $ShareX -Argument '-silent'
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
# Priority 4 keeps ShareX at normal process priority (the task default, 7, is below normal).
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -Priority 4 -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings -Force | Out-Null
Remove-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name ShareX `
    -ErrorAction SilentlyContinue

# Replace a running non-elevated instance; ShareX saves its settings on exit.
if (Get-Process ShareX -ErrorAction SilentlyContinue) {
    & $ShareX -ExitShareX
    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-Process ShareX -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 500
    }
}
Start-Process -FilePath $ShareX -ArgumentList '-silent'
Write-Output "Registered '$TaskName' for $user and started ShareX elevated."
