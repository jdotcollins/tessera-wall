# Renders banner.html to the README banners and the social preview with headless Chrome (needs Chrome
# and internet access for the fonts). Run from anywhere:  powershell -File assets\logo\render.ps1
# The icon itself (.ico, .png) comes from tools\make_icon.py, not from here.
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$chrome = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
            "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe",
            "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
            "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $chrome) { throw "Chrome or Edge not found" }
$page = "file:///" + ((Join-Path $here 'banner.html') -replace '\\', '/')
foreach ($job in @(@{ hash = 'dark'; out = 'banner-dark.png'; h = 400; scale = 2 },
                   @{ hash = 'light'; out = 'banner-light.png'; h = 400; scale = 2 },
                   @{ hash = 'dark,social'; out = 'social-preview.png'; h = 640; scale = 1 })) {
    $out = Join-Path $here $job.out
    Start-Process $chrome -Wait -ArgumentList '--headless=new', '--disable-gpu', '--hide-scrollbars',
        "--force-device-scale-factor=$($job.scale)", "--window-size=1280,$($job.h)", '--virtual-time-budget=5000',
        '--allow-file-access-from-files', "--screenshot=$out", "$page#$($job.hash)"
    "wrote $out"
}
