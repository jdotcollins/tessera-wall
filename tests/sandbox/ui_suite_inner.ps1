# Runs INSIDE Windows Sandbox (started by tests\sandbox\ui_suite.ps1): every test in ctl\tests.txt ("name minutes"
# per line) from the staged source, one after another; then the Sandbox closes and everything in it is discarded.
$box = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$src, $out = (Join-Path $box 'src'), (Join-Path $box 'out')
$py = Join-Path $box 'python\python.exe'
$env:PYTHONDONTWRITEBYTECODE = '1'                     # the source tree is mapped read-only
$env:PATH = "$box\mpv;$env:PATH"                       # config.find_mpv finds it on PATH
if (Test-Path (Join-Path $box 'ctl\site\sitecustomize.py')) { $env:PYTHONPATH = Join-Path $box 'ctl\site' }
$env:TESSERAWALL_MPV_LOG_DIR = Join-Path $out 'mpvlogs'
$tests = Get-Content (Join-Path $box 'ctl\tests.txt') | Where-Object { $_.Trim() -and -not $_.StartsWith('#') }
$sum = Join-Path $out 'summary.tsv'
"test`texit`tseconds" | Set-Content $sum
Start-Sleep 8                                          # let the desktop settle after logon
foreach ($t in $tests) {
    $name, $mins = $t.Trim().Split(' ')[0], [int]($t.Trim().Split(' ')[-1])
    $log = Join-Path $env:TEMP 'tesserawall.log'
    Remove-Item $log -ErrorAction SilentlyContinue
    $con = Join-Path $out "$name.txt"
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $p = Start-Process $py -ArgumentList '-B', "`"$src\tests\$name`"" -WorkingDirectory $src -PassThru -NoNewWindow `
         -RedirectStandardOutput $con -RedirectStandardError "$con.err"
    $null = $p.Handle                                  # without this, ExitCode stays empty after WaitForExit(ms)
    # Keep every generation of the app log: tests delete it between phases.
    $gen, $lastLen, $deadline = 0, 0, (Get-Date).AddMinutes($mins)
    while (-not $p.HasExited -and (Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 700
        $len = if (Test-Path $log) { (Get-Item $log).Length } else { 0 }
        if ($len -lt $lastLen) { $gen++ }
        if ($len -gt 0 -and $len -ne $lastLen) { Copy-Item $log (Join-Path $out "$name.log.$gen") -ErrorAction SilentlyContinue }
        $lastLen = $len
    }
    if (-not $p.HasExited) { $p.Kill(); $code = 'TIMEOUT' } else { $p.WaitForExit(); $code = $p.ExitCode }
    # Anything the test left running would disturb the next one (this Sandbox runs nothing else of ours).
    Get-Process mpv, python, TesseraWall -ErrorAction SilentlyContinue | Where-Object { $_.Id -ne $PID } |
        Stop-Process -Force -ErrorAction SilentlyContinue
    Copy-Item $log (Join-Path $out "$name.log") -ErrorAction SilentlyContinue
    "$name`t$code`t$([int]$sw.Elapsed.TotalSeconds)" | Add-Content $sum
    Start-Sleep 2
}
'done' | Set-Content (Join-Path $out 'done.txt')
Start-Sleep 2
if ($env:USERNAME -eq 'WDAGUtilityAccount') { Stop-Computer -Force }   # closes the Sandbox
