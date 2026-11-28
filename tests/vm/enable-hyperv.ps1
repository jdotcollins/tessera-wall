# One-time setup for the Windows 10 test VM (tests\vm). The only step that needs administrator rights:
# turns on Hyper-V and adds you to "Hyper-V Administrators", so new-vm.ps1 and run.ps1 then work without
# elevation. Restart Windows afterwards (Hyper-V and the group membership both need it).
#   Run from an elevated PowerShell:  powershell -ExecutionPolicy Bypass -File tests\vm\enable-hyperv.ps1
$ErrorActionPreference = 'Stop'
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw "Run this from an elevated PowerShell (right-click > Run as administrator)." }

$feature = Get-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V-All
if ($feature.State -ne 'Enabled') {
    Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V-All -All -NoRestart | Out-Null
    "Hyper-V turned on."
} else { "Hyper-V was already on." }

# The group's name is localised; its SID is not.
$group = (New-Object Security.Principal.SecurityIdentifier 'S-1-5-32-578').Translate([Security.Principal.NTAccount]).Value.Split('\')[-1]
$me = [Security.Principal.WindowsIdentity]::GetCurrent().Name
if (-not (Get-LocalGroupMember -Group $group -ErrorAction SilentlyContinue | Where-Object Name -eq $me)) {
    Add-LocalGroupMember -Group $group -Member $me
    "Added $me to $group."
}
"Restart Windows, then run tests\vm\new-vm.ps1 (no elevation needed)."
