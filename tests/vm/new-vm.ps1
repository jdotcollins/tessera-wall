# Creates the Windows 10 test VM "TW-Win10" (Hyper-V, generation 1, NAT through the Default Switch),
# installs Windows 10 22H2 Enterprise Evaluation unattended (autounattend.xml), waits for the automatic
# sign-in, and saves a checkpoint "clean" that run.ps1 goes back to before every test. Takes 20-40 minutes,
# no clicks. Needs tests\vm\enable-hyperv.ps1 run once (and a restart); no elevation after that.
#   Run: powershell -ExecutionPolicy Bypass -File tests\vm\new-vm.ps1 [-Iso path] [-Folder path]
# The evaluation ISO (5.5 GB, free from Microsoft's Evaluation Center) is downloaded if -Iso is missing.
# The evaluation runs 90 days from the install; after that, delete the VM and run this again.
param(
    [string]$Folder = (Join-Path $env:USERPROFILE 'VMs\win10'),
    [string]$Iso = '',
    [string]$Name = 'TW-Win10'
)
$ErrorActionPreference = 'Stop'
if (-not (Get-Command New-VM -ErrorAction SilentlyContinue)) { throw "Hyper-V is not on: run tests\vm\enable-hyperv.ps1 elevated, then restart." }
if (Get-VM -Name $Name -ErrorAction SilentlyContinue) { throw "A VM named $Name exists. Remove it first (Remove-VM $Name -Force) to rebuild it." }
New-Item -ItemType Directory -Force $Folder | Out-Null
if (-not $Iso) { $Iso = Join-Path $Folder 'win10-22h2-enterprise-eval.iso' }
if (-not (Test-Path $Iso)) {
    "Downloading the Windows 10 evaluation ISO (5.5 GB)..."
    curl.exe -L -f -o $Iso 'https://go.microsoft.com/fwlink/p/?LinkID=2208844&clcid=0x409&culture=en-us&country=US'
    if ($LASTEXITCODE) { throw "Download failed ($LASTEXITCODE)" }
}

# The answer file and first-sign-in script go on a small second DVD: Windows Setup looks for
# autounattend.xml at the root of every drive. IMAPI2 (built into Windows) writes the ISO.
function New-SmallIso([string]$Path, [string[]]$Files) {
    if (-not ('TwIsoStream' -as [type])) {
        Add-Type -TypeDefinition @'
using System; using System.IO; using System.Runtime.InteropServices; using System.Runtime.InteropServices.ComTypes;
public static class TwIsoStream {
    public static void Save(object stream, string path) {
        var s = (IStream)stream; var buf = new byte[65536]; IntPtr read = Marshal.AllocHGlobal(4);
        try { using (var f = File.Create(path)) { while (true) { s.Read(buf, buf.Length, read);
            int n = Marshal.ReadInt32(read); if (n <= 0) break; f.Write(buf, 0, n); } } }
        finally { Marshal.FreeHGlobal(read); }
    }
}
'@
    }
    $fs = New-Object -ComObject IMAPI2FS.MsftFileSystemImage
    $fs.FileSystemsToCreate = 3           # ISO 9660 + Joliet
    $fs.VolumeName = 'TWANSWER'
    foreach ($f in $Files) { $fs.Root.AddTree($f, $false) }
    [TwIsoStream]::Save($fs.CreateResultImage().ImageStream, $Path)
}
# A random password for the VM's "tester" account, made per VM and kept next to the VM (not in the repo).
$pwFile = Join-Path $Folder 'tester-password.txt'
$bytes = New-Object byte[] 18
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$password = 'Tw-' + ([Convert]::ToBase64String($bytes) -replace '[+/=]', 'x')
Set-Content -Path $pwFile -Value $password -NoNewline -Encoding ascii
$staging = Join-Path $Folder 'answer'
if (Test-Path $staging) { Remove-Item $staging -Recurse -Force }
New-Item -ItemType Directory $staging | Out-Null
$xml = (Get-Content (Join-Path $PSScriptRoot 'autounattend.xml') -Raw).Replace('__TW_PASSWORD__', $password)
[IO.File]::WriteAllText((Join-Path $staging 'autounattend.xml'), $xml, (New-Object Text.UTF8Encoding $false))
Copy-Item (Join-Path $PSScriptRoot 'tw-firstlogon.ps1') $staging
$answer = Join-Path $Folder 'answer.iso'
New-SmallIso $answer @((Join-Path $staging 'autounattend.xml'), (Join-Path $staging 'tw-firstlogon.ps1'))
Remove-Item $staging -Recurse -Force

$disk = Join-Path $Folder "$Name.vhdx"
if (Test-Path $disk) { Remove-Item $disk }
New-VM -Name $Name -Generation 1 -MemoryStartupBytes 4GB -NewVHDPath $disk -NewVHDSizeBytes 64GB `
       -Path $Folder -SwitchName 'Default Switch' | Out-Null
# Fixed memory: with Hyper-V's dynamic memory Windows sees only a little more than it uses, so the app's
# free-memory guard (resources.room_for_one_more) refused every video after the first.
Set-VM -Name $Name -ProcessorCount 4 -StaticMemory -MemoryStartupBytes 4GB `
       -AutomaticCheckpointsEnabled $false -CheckpointType Standard
Set-VMDvdDrive -VMName $Name -ControllerNumber 1 -ControllerLocation 0 -Path $Iso
Add-VMDvdDrive -VMName $Name -ControllerNumber 1 -ControllerLocation 1 -Path $answer
Set-VMBios -VMName $Name -StartupOrder @('IDE', 'CD', 'LegacyNetworkAdapter', 'Floppy')
Start-VM -Name $Name
"Installing Windows 10 in $Name (watch in Hyper-V Manager if you like)..."

# Done when the first sign-in script has run: PowerShell Direct then reaches the VM and finds its marker.
$cred = New-Object PSCredential 'tester', (ConvertTo-SecureString $password -AsPlainText -Force)
$deadline = (Get-Date).AddMinutes(75)
$ready = $false
while (-not $ready -and (Get-Date) -lt $deadline) {
    Start-Sleep 30
    try {
        $ready = Invoke-Command -VMName $Name -Credential $cred -ErrorAction Stop { Test-Path C:\tw-ready.txt }
    } catch { }
}
if (-not $ready) { throw "Windows did not finish installing within 75 minutes; look at $Name in Hyper-V Manager." }
Start-Sleep 60                            # let the desktop settle after the first sign-in
Get-VMDvdDrive -VMName $Name | Set-VMDvdDrive -Path $null
$info = Invoke-Command -VMName $Name -Credential $cred {
    $v = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
    "$($v.ProductName) $($v.DisplayVersion) build $($v.CurrentBuild).$($v.UBR)"
}
Checkpoint-VM -Name $Name -SnapshotName 'clean'
"$Name ready: $info. Checkpoint 'clean' saved. Test with: tests\vm\run.ps1"
