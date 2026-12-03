# Runs an end-to-end UI test (real clicks and keys) inside Windows Sandbox, so it never touches this PC's mouse,
# keyboard or windows: only a Sandbox window opens, for a few minutes, and everything in it is discarded.
# Maps this source tree, this PC's Python (with its tkinterdnd2 and truststore) and an mpv folder read-only,
# and an out folder read-write; the test writes report.json, screenshots and the app's logs there.
# NEEDS INTERNET inside the Sandbox and the Windows Sandbox feature. Nothing on this PC is installed or changed.
#   Run: powershell -ExecutionPolicy Bypass -File tests\sandbox\ui_run.ps1 [-Test shaders_ui_test.py] [-Mpv C:\mpv]
#   Then read build\sandbox-ui\out\report.json and look at the PNGs beside it.
param([string]$Test = 'shaders_ui_test.py', [string]$Mpv = 'C:\mpv', [int]$Minutes = 10)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path "$env:SystemRoot\System32\WindowsSandbox.exe")) { throw "Windows Sandbox is not enabled" }
if (-not (Test-Path (Join-Path $Mpv 'mpv.exe'))) { throw "No mpv.exe in $Mpv (pass -Mpv)" }
if (-not (Test-Path (Join-Path $root "tests\$Test"))) { throw "No tests\$Test" }
$python = (& python -c "import sys; print(sys.base_prefix)").Trim()
foreach ($m in 'tkinterdnd2', 'truststore') {
    & python -c "import $m" 2>$null
    if ($LASTEXITCODE) { throw "This PC's Python lacks $m (pip install $m)" }
}

$base = Join-Path $root 'build\sandbox-ui'
$out = Join-Path $base 'out'
if (Test-Path $out) { Remove-Item $out -Recurse -Force }
New-Item -ItemType Directory -Force $out | Out-Null
$box = 'C:\Users\WDAGUtilityAccount\Desktop\ui'
$wsb = Join-Path $base 'tessera-ui.wsb'
@"
<Configuration>
  <Networking>Enable</Networking>
  <vGPU>Enable</vGPU>
  <MemoryInMB>8192</MemoryInMB>
  <MappedFolders>
    <MappedFolder><HostFolder>$root</HostFolder><SandboxFolder>$box\src</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>$python</HostFolder><SandboxFolder>$box\python</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>$Mpv</HostFolder><SandboxFolder>$box\mpv</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>$out</HostFolder><SandboxFolder>$box\out</SandboxFolder><ReadOnly>false</ReadOnly></MappedFolder>
  </MappedFolders>
  <LogonCommand>
    <Command>powershell.exe -NoProfile -ExecutionPolicy Bypass -File $box\src\tests\sandbox\ui_sandbox.ps1 -Test $Test</Command>
  </LogonCommand>
</Configuration>
"@ | Set-Content $wsb -Encoding utf8
"Running tests\$Test in Windows Sandbox (a Sandbox window opens; this PC's mouse and keyboard stay yours)..."
Start-Process "$env:SystemRoot\System32\WindowsSandbox.exe" -ArgumentList "`"$wsb`""
$deadline = (Get-Date).AddMinutes($Minutes)
while ((Get-Date) -lt $deadline -and -not (Test-Path (Join-Path $out 'done.txt'))) { Start-Sleep 5 }
if (-not (Test-Path (Join-Path $out 'done.txt'))) { "Timed out after $Minutes minutes; partial results:" }
Get-Content (Join-Path $out 'report.json') -ErrorAction SilentlyContinue
Get-Content (Join-Path $out 'console.txt') -ErrorAction SilentlyContinue | Select-Object -Last 15
