# Runs INSIDE Windows Sandbox: upgrade from an older release to the candidate, then roll back (plan 3.4).
# Staged by: tests\sandbox\run.ps1 -Installer <candidate setup.exe> -Script upgrade_test.ps1 -Extra <older setup.exe>
#  1. install the older release; give it a user's data: a changed setting, a shader in Tessera Wall's shaders folder
#     and a saved look on it in state.json; run a wall (0.16.0 has no Looks: it must just leave them alone)
#  2. install the candidate over it: the data must be unchanged, the wall must start with the look, and quit cleanly
#  3. install the older release over the candidate: it must still start and play with the candidate's new state keys
# Writes report.txt (key = value) and the logs to out\.
$ErrorActionPreference = 'Continue'
$in  = Split-Path -Parent $MyInvocation.MyCommand.Path
$out = Join-Path (Split-Path -Parent $in) 'out'
$report = Join-Path $out 'report.txt'
function Note($k, $v) { "$k = $v" | Add-Content $report -Encoding utf8 }
"Tessera Wall upgrade and rollback test, $(Get-Date -Format s)" | Set-Content $report -Encoding utf8
$new = Get-ChildItem $in -Filter 'TesseraWall-setup-*.exe' | Select-Object -First 1
$old = Get-ChildItem (Join-Path $in 'extra') -Filter 'TesseraWall-setup-*.exe' | Select-Object -First 1
Note 'candidate' $new.Name
Note 'older' $old.Name
$app = Join-Path $env:LOCALAPPDATA 'Programs\Tessera Wall'
$exe = Join-Path $app 'TesseraWall.exe'
$home_ = Join-Path $env:APPDATA 'TesseraWall'
$cfg = Join-Path $home_ 'config.toml'
$state = Join-Path $home_ 'state.json'
$shader = Join-Path $home_ 'shaders\upgrade-test.glsl'
$log = Join-Path $env:TEMP 'tesserawall.log'
$video = 'av://lavfi:testsrc2=s=1280x720:r=30'

function Install($setup, $name) {
    $p = Start-Process $setup.FullName -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=$out\install-$name.log" -PassThru -Wait
    Note "install_$name" "exit $($p.ExitCode), version $(Get-Content (Join-Path $app 'VERSION') -ErrorAction SilentlyContinue)"
}
function Wall($name, $seconds) {
    Remove-Item $log -ErrorAction SilentlyContinue
    # --config: with --exit-after alone the app would use a throwaway settings folder, not the user's
    $w = Start-Process $exe -ArgumentList '--exit-after', $seconds, '--config', "`"$cfg`"", $video, $video -PassThru
    $w.WaitForExit(($seconds + 40) * 1000) | Out-Null
    Copy-Item $log (Join-Path $out "wall-$name.log") -ErrorAction SilentlyContinue
    $text = Get-Content $log -Raw -ErrorAction SilentlyContinue
    Note "wall_$name exit" $w.ExitCode
    Note "wall_$name played" ($text -match 'aspect known')
    Note "wall_$name traceback" ($text -match 'Traceback')
    return $text
}
function Fingerprint() {
    @($cfg, $shader) | ForEach-Object { if (Test-Path $_) { (Get-FileHash $_).Hash.Substring(0, 12) } else { 'missing' } }
}

# 1. the older release, with a user's data
Install $old 'older'
New-Item -ItemType Directory -Force (Split-Path $shader) | Out-Null
$utf8 = New-Object System.Text.UTF8Encoding $false       # no BOM, as the app writes them
[IO.File]::WriteAllText($cfg, "tile_gap = 9`n", $utf8)
[IO.File]::WriteAllText($shader, "//!HOOK MAIN`n//!BIND HOOKED`nvec4 hook() { return HOOKED_tex(HOOKED_pos) * vec4(1.0, 0.9, 0.9, 1.0); }`n", $utf8)
[IO.File]::WriteAllText($state, (@{ look = @{ shader = $shader; values = @{} }; hint_walls = 3 } | ConvertTo-Json -Depth 4), $utf8)
$null = Wall 'older' 15
$before = Fingerprint
$stateBefore = Get-Content $state -Raw | ConvertFrom-Json
Note 'older_left_look_in_state' ($stateBefore.look.shader -eq $shader)

# 2. the candidate over it
Install $new 'candidate'
Note 'data_unchanged_by_upgrade' (((Fingerprint) -join ',') -eq ($before -join ','))
$text = Wall 'candidate' 20
Note 'candidate_kept_look' ($text -match [regex]::Escape("look: $shader"))
Note 'candidate_held_back_look (expect False)' ($text -match 'look held back')
$s = Get-Content $state -Raw | ConvertFrom-Json
Note 'candidate_state_look_kept' ($s.look.shader -eq $shader)
Note 'candidate_state_hint_walls_kept' ($s.hint_walls -ge $stateBefore.hint_walls)   # the app counts the start hints it showed
Note 'candidate_clean_exit_cleared_note' ($s.look_in_use -eq '')
Note 'setting_kept' ((Get-Content $cfg -Raw) -match 'tile_gap = 9')
Copy-Item $state (Join-Path $out 'state-after-candidate.json') -ErrorAction SilentlyContinue

# 3. back to the older release, over the candidate
Install $old 'rollback'
$null = Wall 'rollback' 15
Note 'setting_kept_after_rollback' ((Get-Content $cfg -Raw) -match 'tile_gap = 9')
Note 'shader_kept_after_rollback' (Test-Path $shader)
Get-Process mpv -ErrorAction SilentlyContinue | Stop-Process -Force    # inside the throwaway Sandbox only

'done' | Set-Content (Join-Path $out 'done.txt')
Start-Sleep 2
if ($env:USERNAME -eq 'WDAGUtilityAccount') { Stop-Computer -Force }
