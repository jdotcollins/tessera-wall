# Runs INSIDE Windows Sandbox: the installer's wizard clicked through the way a person would (Enter on each
# page, screenshots of every page), then run again while the app is open, the way an update goes: Inno
# should offer to close Tessera Wall, update it and start it again. The silent installs in sandbox_test.ps1
# never show these pages. Started by:
#   powershell -ExecutionPolicy Bypass -File tests\sandbox\run.ps1 -Script wizard_test.ps1 [-Installer ...]
# Then read build\sandbox\out\report.txt and look at the install-*.png / update-*.png pages.
$ErrorActionPreference = 'Continue'
$in  = Split-Path -Parent $MyInvocation.MyCommand.Path
$out = Join-Path (Split-Path -Parent $in) 'out'
$report = Join-Path $out 'report.txt'
function Note($k, $v) { "$k = $v" | Add-Content $report -Encoding utf8 }
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
function Shot($name) {
    try {
        $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
        $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
        $bmp.Save((Join-Path $out "$name.png"), [System.Drawing.Imaging.ImageFormat]::Png)
        $g.Dispose(); $bmp.Dispose()
    } catch { Note "screenshot_$name" "failed: $_" }
}
$shell = New-Object -ComObject WScript.Shell
$app = Join-Path $env:LOCALAPPDATA 'Programs\Tessera Wall'

function Wizard($label) {
    # Inno's setup.exe unpacks and runs setup.tmp, which owns the wizard window "Setup - Tessera Wall".
    $setup = Get-ChildItem $in -Filter 'TesseraWall-setup-*.exe' | Select-Object -First 1
    $p = Start-Process $setup.FullName -ArgumentList "/LOG=$out\$label.log" -PassThru
    $pages = 0
    while (-not $p.HasExited -and $pages -lt 15) {
        Start-Sleep -Milliseconds 2500
        $title = (Get-Process | Where-Object { $_.MainWindowTitle -like 'Setup - *' } | Select-Object -First 1).MainWindowTitle
        Shot ('{0}-{1:00}' -f $label, $pages)
        if ($title -and $shell.AppActivate($title)) {
            Start-Sleep -Milliseconds 300
            $shell.SendKeys('{ENTER}')                     # the page's default button: Next / Install / Finish
        }
        $pages++
    }
    Start-Sleep 1
    Note "${label}_pages" $pages
    Note "${label}_finished" $p.HasExited
    if ($p.HasExited) { Note "${label}_exit" $p.ExitCode }
}

"Tessera Wall installer wizard test, $(Get-Date -Format s)" | Set-Content $report -Encoding utf8
Note 'windows' ((Get-CimInstance Win32_OperatingSystem) | ForEach-Object { "$($_.Caption) $($_.Version)" })

# 1. first install, all defaults; Finish starts the app
Wizard 'install'
Start-Sleep 5
Note 'installed_version' (Get-Content (Join-Path $app 'VERSION') -ErrorAction SilentlyContinue)
Note 'desktop_shortcut' (Test-Path (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Tessera Wall.lnk'))
Note 'menu_folder' (Test-Path 'HKCU:\Software\Classes\Directory\shell\tesserawall\command')
$running = @(Get-Process TesseraWall -ErrorAction SilentlyContinue)
Note 'app_started_by_finish' ($running.Count -gt 0)
Shot 'after-install'

# 2. the same installer again with the app open: an update
$before = @($running | ForEach-Object Id)
Wizard 'update'
Start-Sleep 6
$after = @(Get-Process TesseraWall -ErrorAction SilentlyContinue | ForEach-Object Id)
Note 'app_running_after_update' ($after.Count -gt 0)
Note 'app_was_restarted' (($after.Count -gt 0) -and -not ($after | Where-Object { $before -contains $_ }))
Note 'update_log_closed_app' ([bool](Select-String -Path "$out\update.log" -Pattern 'shut down|Shutting down|RestartManager' -Quiet))
Shot 'after-update'

'done' | Set-Content (Join-Path $out 'done.txt')
Start-Sleep 2
Stop-Computer -Force
