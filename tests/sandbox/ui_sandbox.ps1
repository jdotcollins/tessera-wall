# Runs INSIDE Windows Sandbox (started by tests\sandbox\ui_run.ps1): one end-to-end UI test from the mapped
# source tree with the mapped Python and mpv, its output in the mapped out folder; then the Sandbox closes.
param([string]$Test = 'shaders_ui_test.py')
$box = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)))
$out = Join-Path $box 'out'
$env:PYTHONDONTWRITEBYTECODE = '1'        # the source tree is mapped read-only
Start-Sleep 5                             # let the desktop settle after logon
& "$box\python\python.exe" -B "$box\src\tests\$Test" --out $out --mpv "$box\mpv\mpv.exe" *> (Join-Path $out 'console.txt')
"exit $LASTEXITCODE" | Add-Content (Join-Path $out 'console.txt')
'done' | Set-Content (Join-Path $out 'done.txt')
Start-Sleep 2
if ($env:USERNAME -eq 'WDAGUtilityAccount') { Stop-Computer -Force }   # closes the Sandbox; everything is discarded
