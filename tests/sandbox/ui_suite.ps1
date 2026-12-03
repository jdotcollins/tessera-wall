# Runs EVERY end-to-end UI test (real clicks and keys) one after another in ONE Windows Sandbox, so none of them
# touches this PC's mouse, keyboard or windows. ui_run.ps1 runs one test per Sandbox; this is the whole suite.
# Maps a clean copy of the source at -Ref (git archive: uncommitted changes are NOT included), this PC's Python
# (with tkinterdnd2 and truststore), an mpv folder and the built app read-only, and an out folder read-write.
# NEEDS INTERNET inside the Sandbox for the link tests, and the Windows Sandbox feature. Nothing here is changed.
#   Run: powershell -ExecutionPolicy Bypass -File tests\sandbox\ui_suite.ps1 [-Ref HEAD] [-Mpv C:\mpv]
#        [-App build\dist\TesseraWall] [-Tests tests\sandbox\ui_suite_tests.txt] [-SlowSleep] [-Minutes 240]
#   Then read build\sandbox-suite\out\summary.tsv (test, exit code, seconds). Beside it, per test: <test>.txt and
#   .txt.err (its output), <test>.log.N (every generation of the app's log; tests delete it between phases)
#   and mpvlogs\ (one log per player).
# The Sandbox's screen is small and odd-sized (about 2032 x 1111), and its players start slowly (software
# rendering): -SlowSleep stretches the TEST scripts' own waits 2.5 times (not the app's) for a re-run of the
# tests that failed on timing. Its GPU is not this PC's: the look and economy tests can fail there for that.
param([string]$Ref = 'HEAD', [string]$Mpv = 'C:\mpv', [string]$App = '', [string]$Tests = '',
      [switch]$SlowSleep, [int]$Minutes = 240)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path "$env:SystemRoot\System32\WindowsSandbox.exe")) { throw "Windows Sandbox is not enabled" }
if (Get-Process WindowsSandbox, WindowsSandboxClient, WindowsSandboxRemoteSession -ErrorAction SilentlyContinue) {
    throw "A Sandbox is already running (only one can run at a time)"
}
if (-not (Test-Path (Join-Path $Mpv 'mpv.exe'))) { throw "No mpv.exe in $Mpv (pass -Mpv)" }
if (-not $Tests) { $Tests = Join-Path $PSScriptRoot 'ui_suite_tests.txt' }
if (-not (Test-Path $Tests)) { throw "No test list $Tests" }
if (-not $App) { $App = Join-Path $root 'build\dist\TesseraWall' }
if (-not (Test-Path (Join-Path $App 'TesseraWall.exe'))) {
    Write-Warning "No built app in $App (build.ps1 makes one): sources_test and streams_test will fail"
    $App = ''
}
$python = (& python -c "import sys; print(sys.base_prefix)").Trim()
foreach ($m in 'tkinterdnd2', 'truststore') {
    & python -c "import $m" 2>$null
    if ($LASTEXITCODE) { throw "This PC's Python lacks $m (pip install $m)" }
}

$base = Join-Path $root 'build\sandbox-suite'
$stage, $out, $ctl = (Join-Path $base 'stage'), (Join-Path $base 'out'), (Join-Path $base 'ctl')
foreach ($d in $stage, $out, $ctl) {
    if (Test-Path $d) { Remove-Item $d -Recurse -Force }
    New-Item -ItemType Directory $d | Out-Null
}
$tar = Join-Path $base 'src.tar'
git -C $root archive --format=tar -o $tar $Ref
if ($LASTEXITCODE) { throw "git archive $Ref failed" }
# Windows' own tar: Git's GNU tar (first on PATH in Git Bash) reads "C:" in the path as a remote host.
& "$env:SystemRoot\System32\tar.exe" -xf $tar -C $stage
Remove-Item $tar
if (-not (Test-Path (Join-Path $stage 'tesserawall.pyw'))) { throw "Staging failed: no source in $stage" }
if ($App) {
    New-Item -ItemType Directory -Force (Join-Path $stage 'build\dist') | Out-Null
    Copy-Item $App (Join-Path $stage 'build\dist\TesseraWall') -Recurse
}
Copy-Item (Join-Path $PSScriptRoot 'ui_suite_inner.ps1') $ctl
Copy-Item $Tests (Join-Path $ctl 'tests.txt')
if ($SlowSleep) { Copy-Item (Join-Path $PSScriptRoot 'slow_sleep') (Join-Path $ctl 'site') -Recurse }

$box = 'C:\Users\WDAGUtilityAccount\Desktop\ui'
$wsb = Join-Path $base 'suite.wsb'
@"
<Configuration>
  <Networking>Enable</Networking>
  <vGPU>Enable</vGPU>
  <MemoryInMB>8192</MemoryInMB>
  <MappedFolders>
    <MappedFolder><HostFolder>$stage</HostFolder><SandboxFolder>$box\src</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>$python</HostFolder><SandboxFolder>$box\python</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>$Mpv</HostFolder><SandboxFolder>$box\mpv</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>$ctl</HostFolder><SandboxFolder>$box\ctl</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>$out</HostFolder><SandboxFolder>$box\out</SandboxFolder><ReadOnly>false</ReadOnly></MappedFolder>
  </MappedFolders>
  <LogonCommand>
    <Command>powershell.exe -NoProfile -ExecutionPolicy Bypass -File $box\ctl\ui_suite_inner.ps1</Command>
  </LogonCommand>
</Configuration>
"@ | Set-Content $wsb -Encoding utf8
Write-Host "Starting Windows Sandbox: $((Get-Content $Tests | Where-Object { $_.Trim() -and -not $_.StartsWith('#') }).Count) tests from $Ref"
Start-Process "$env:SystemRoot\System32\WindowsSandbox.exe" -ArgumentList "`"$wsb`""
$deadline = (Get-Date).AddMinutes($Minutes)
while ((Get-Date) -lt $deadline -and -not (Test-Path (Join-Path $out 'done.txt'))) { Start-Sleep 15 }
if (-not (Test-Path (Join-Path $out 'done.txt'))) { Write-Warning "Timed out after $Minutes minutes; partial results:" }
Get-Content (Join-Path $out 'summary.tsv') -ErrorAction SilentlyContinue
