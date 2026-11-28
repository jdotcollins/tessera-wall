# Clean-PC test on Windows 10: the same install, use, update and uninstall as the Windows Sandbox test
# (tests\sandbox\sandbox_test.ps1, run unchanged), in the VM made by new-vm.ps1. Goes back to the VM's
# "clean" checkpoint first, so every run starts from a fresh Windows 10. The VM's screen is its own: this
# PC's screen, mouse and keyboard are not used. NEEDS INTERNET (YouTube, yt-dlp's update check).
#   Run: powershell -ExecutionPolicy Bypass -File tests\vm\run.ps1 [-Installer path\to\setup.exe] [-Script name]
# Then read build\vm\out\report.txt (and wall.png, the logs). -Keep leaves the VM running to look at.
param([string]$Installer, [string]$Script = 'sandbox_test.ps1', [string]$Name = 'TW-Win10', [switch]$Keep,
      [string]$Folder = (Join-Path $env:USERPROFILE 'VMs\win10'))
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $Installer) {
    $Installer = Get-ChildItem (Join-Path $root 'build\installer') -Filter 'TesseraWall-setup-*.exe' |
                 Sort-Object LastWriteTime | Select-Object -Last 1 -ExpandProperty FullName
}
if (-not $Installer -or -not (Test-Path $Installer)) { throw "No installer: run build.ps1 first, or pass -Installer" }
$clip = Join-Path $env:TEMP 'tesserawall-p4-clips\land0.mkv'
if (-not (Test-Path $clip)) { throw "Run tests\phase4_test.py once first (it makes the clip $clip)" }
if (-not (Get-VMSnapshot -VMName $Name -Name 'clean' -ErrorAction SilentlyContinue)) { throw "No VM $Name with a 'clean' checkpoint: run tests\vm\new-vm.ps1" }

$out = Join-Path $root 'build\vm\out'
if (Test-Path $out) { Remove-Item $out -Recurse -Force }
New-Item -ItemType Directory $out | Out-Null

"Going back to the clean checkpoint of $Name..."
if ((Get-VM $Name).State -ne 'Off') { Stop-VM $Name -TurnOff -Force }
Restore-VMSnapshot -VMName $Name -Name 'clean' -Confirm:$false
Start-VM $Name
$pwFile = Join-Path $Folder 'tester-password.txt'
if (-not (Test-Path $pwFile)) { throw "No $pwFile (new-vm.ps1 writes it): pass -Folder, or rebuild the VM." }
$password = (Get-Content $pwFile -Raw).Trim()
$cred = New-Object PSCredential 'tester', (ConvertTo-SecureString $password -AsPlainText -Force)
$session = $null
$deadline = (Get-Date).AddMinutes(5)
while (-not $session -and (Get-Date) -lt $deadline) {
    try { $session = New-PSSession -VMName $Name -Credential $cred -ErrorAction Stop } catch { Start-Sleep 5 }
}
if (-not $session) { throw "Could not reach $Name over PowerShell Direct." }
try {
    # The same layout the Sandbox uses: the script finds its files in ..\in and writes to ..\out.
    Invoke-Command $session { foreach ($d in 'C:\tw\in', 'C:\tw\out') { New-Item -ItemType Directory -Force $d | Out-Null } }
    Copy-Item $Installer -Destination 'C:\tw\in\' -ToSession $session
    Copy-Item $clip -Destination 'C:\tw\in\clip one.mkv' -ToSession $session
    Copy-Item (Join-Path $root "tests\sandbox\$Script") -Destination 'C:\tw\in\' -ToSession $session
    "Testing $(Split-Path -Leaf $Installer) on Windows 10..."
    # On the signed-in desktop, not in PowerShell Direct's own hidden session: the app needs a real screen.
    Invoke-Command $session -ArgumentList $Script {
        param($s)
        $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File C:\tw\in\$s"
        $who = New-ScheduledTaskPrincipal -UserId 'tester' -LogonType Interactive
        Register-ScheduledTask -TaskName 'tw-test' -Action $action -Principal $who -Force | Out-Null
        Start-ScheduledTask -TaskName 'tw-test'
    }
    $deadline = (Get-Date).AddMinutes(12)
    while ((Get-Date) -lt $deadline -and -not (Invoke-Command $session { Test-Path C:\tw\out\done.txt })) { Start-Sleep 5 }
    Copy-Item 'C:\tw\out\*' -Destination $out -FromSession $session -Recurse -ErrorAction SilentlyContinue
} finally {
    Remove-PSSession $session
    if (-not $Keep) { Stop-VM $Name -TurnOff -Force }
}
$report = Join-Path $out 'report.txt'
if (Test-Path (Join-Path $out 'done.txt')) { Get-Content $report } else { "Timed out; partial report:"; Get-Content $report -ErrorAction SilentlyContinue }
