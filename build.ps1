<#
Builds the standalone Tessera Wall app and its Windows installer.

  powershell -ExecutionPolicy Bypass -File build.ps1 [-SkipInstaller | -InstallerOnly] [-MpvDir C:\path\to\mpv]

  -InstallerOnly packages an app folder already in build\dist\TesseraWall (steps 1-2 skipped). The release
  workflow (.github/workflows/release.yml) uses it to package app files after they have been signed.

Needs:  python -m pip install --require-hashes -r requirements-build.txt   (PyInstaller, tkinterdnd2, truststore)
        Inno Setup 6, with ISCC.exe on PATH or in its default folder   (installer)
        Internet access on the first build (to fetch the pinned mpv; cached in downloads\ after that)

Steps:  1. PyInstaller bundles Python + the app into build\dist\TesseraWall\TesseraWall.exe (no Python needed to run).
        2. The pinned mpv build (below) is downloaded once, checked against its SHA-256 and unpacked into
           build\dist\TesseraWall\mpv\ so users never have to install it. -MpvDir ships a local mpv folder
           instead: for trying another build only, never for a release (the notice then says "unpinned").
        3. Inno Setup turns that folder into build\installer\TesseraWall-setup-<version>.exe.

Updating the pinned mpv: pick a release at https://github.com/shinchiro/mpv-winbuild-cmake/releases
(the plain x86_64 build, not -v3, which needs AVX2), copy its tag, file name and the sha256 digest
shown on the release page into the four $Mpv* values below, then re-run the tests against the build.
Releases there are pruned after a while, so keep downloads\ (or the archive) for builds you shipped.
Every Tessera Wall release attaches the archive it shipped; $MpvMirror points at one of them and is used
when the upstream download fails (same SHA-256 check either way). Point it at the first release that
ships a newly pinned mpv once that release is out.
#>
param([string]$MpvDir = '', [switch]$SkipInstaller, [switch]$InstallerOnly)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

# The mpv shipped inside the app. mpv is GPL; THIRD-PARTY-NOTICES.txt is generated from these.
$MpvRelease = '20261111'
$MpvAsset   = 'mpv-x86_64-20261111-git-bcde6b93cc.7z'
$MpvSha256  = 'f259b5fd4b5c395617c948a4fadcdf55bba1c5282fb7c13e88626b3f71072baf'
$MpvCommit  = 'bcde6b93cc'
$MpvMirror  = "https://github.com/jdotcollins/tessera-wall/releases/download/v0.15.0/$MpvAsset"

# yt-dlp, which mpv uses to play web links (YouTube, Twitch...). Public domain (Unlicense). Pinned like
# mpv and never modified; the app keeps a separate copy updated from yt-dlp's stable channel (ytdlp.py),
# because sites change faster than releases.
$YtdlpVersion = '2026.11.23'
$YtdlpSha256  = '622ed48023cac1daa52a3bf3a6ac38f03514de214b5f0fa069389fd0f6d17e5c'

# Deno, the JavaScript runtime yt-dlp needs for YouTube (MIT). Pinned per release like mpv; yt-dlp needs
# 2.3.0 or newer. SHA-256 of the official deno-x86_64-pc-windows-msvc.zip (GitHub's published digest).
$DenoVersion = '2.9.8'
$DenoSha256  = 'cba84b26e0df5ae7f74fc66b86a95b866872a86292ebd84fa1e959927edd93bf'

# The Vulkan loader (vulkan-1.dll; Khronos/LunarG, Apache-2.0 and MIT). mpv.exe imports it directly, and
# Windows does not ship it: GPU drivers install it. Without it mpv cannot start at all, so on a PC whose
# driver has no Vulkan (a VM, Microsoft's basic display driver, some old Intel graphics) nothing played.
# From LunarG's Vulkan Runtime components zip; SHA-256 as published in https://vulkan.lunarg.com/sdk/files.json.
# mpv still draws with Direct3D 11; the loader only has to be there.
$VulkanVersion = '1.4.363.0'
$VulkanSha256  = 'a25a927aa8b9f0371048f1861cf88ac3b9bc9b1fb332c42d897c8ab32695769a'

# hookdial, the mpv script behind the Look panel (MIT). Kept in vendor\hookdial (see vendor\README.md); this
# names the release that copy is, for THIRD-PARTY-NOTICES.txt.
$HookdialVersion = 'v0.1.3'

$version = (Get-Content VERSION -Raw).Trim()
"Building Tessera Wall $version"
$app = Join-Path $PSScriptRoot 'build\dist\TesseraWall'

# 3. installer (called at the end, or straight away with -InstallerOnly)
function Build-Installer {
    $iscc = (Get-Command iscc.exe -ErrorAction SilentlyContinue).Source
    if (-not $iscc) {
        # per-user install (e.g. winget --scope user) first, then the machine-wide default
        $iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
                  "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
                  "$env:ProgramFiles\Inno Setup 6\ISCC.exe") |
            Where-Object { Test-Path $_ } | Select-Object -First 1
    }
    if (-not $iscc -or -not (Test-Path $iscc)) { throw "Inno Setup 6 not found. Install it, or re-run with -SkipInstaller." }
    & $iscc "/DAppVersion=$version" installer.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
    "Installer: $(Join-Path $PSScriptRoot "build\installer\TesseraWall-setup-$version.exe")"
}
if ($InstallerOnly) {
    if (-not (Test-Path (Join-Path $app 'TesseraWall.exe'))) { throw "No app folder at ${app}: run build.ps1 -SkipInstaller first" }
    $bundled = (Get-Content (Join-Path $app 'VERSION') -Raw).Trim()
    if ($bundled -ne $version) { throw "The app folder is version $bundled, VERSION says $version" }
    Build-Installer
    return
}

python -m PyInstaller --version | Out-Null
if ($LASTEXITCODE -ne 0) { throw "PyInstaller is not installed. Run: python -m pip install --require-hashes -r requirements-build.txt" }
# Without truststore the packaged app's update check fails on a fresh Windows (updates.tls_context).
python -c "import truststore" 2>$null
if ($LASTEXITCODE -ne 0) { throw "truststore is not installed. Run: python -m pip install --require-hashes -r requirements-build.txt" }

# 1. app bundle (one folder; --windowed = no console window)
# The exe's version resource: SignPath checks each signed file's product name and version.
$nums = @(([regex]::Matches($version, '\d+') | Select-Object -First 3 | ForEach-Object { [int]$_.Value }) + @(0, 0, 0, 0))[0..3]
$vtuple = $nums -join ', '
New-Item -ItemType Directory -Force build | Out-Null
$versionFile = Join-Path $PSScriptRoot 'build\version_info.txt'
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($vtuple), prodvers=($vtuple), mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Tessera Wall contributors'),
      StringStruct('FileDescription', 'Tessera Wall'),
      StringStruct('FileVersion', '$version'),
      StringStruct('InternalName', 'TesseraWall'),
      StringStruct('LegalCopyright', 'Copyright (c) 2026 Tessera Wall contributors. MIT License.'),
      StringStruct('OriginalFilename', 'TesseraWall.exe'),
      StringStruct('ProductName', 'Tessera Wall'),
      StringStruct('ProductVersion', '$version')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"@ | Set-Content $versionFile -Encoding ascii
python -m PyInstaller --noconfirm --clean --windowed --name TesseraWall `
    --collect-all tkinterdnd2 `
    --icon (Join-Path $PSScriptRoot 'tesserawall.ico') `
    --version-file $versionFile `
    --distpath build\dist --workpath build\work --specpath build `
    tesserawall.pyw
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

# 2. bundled mpv
$pinned = -not $MpvDir
if ($pinned) {
    $archive = Join-Path $PSScriptRoot "downloads\$MpvAsset"
    if (-not (Test-Path $archive)) {
        New-Item -ItemType Directory -Force (Split-Path $archive) | Out-Null
        $url = "https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/$MpvRelease/$MpvAsset"
        "Downloading $url"
        try {
            Invoke-WebRequest $url -OutFile "$archive.part" -UseBasicParsing
        } catch {
            "  failed ($($_.Exception.Message)); trying the copy attached to a Tessera Wall release: $MpvMirror"
            Invoke-WebRequest $MpvMirror -OutFile "$archive.part" -UseBasicParsing
        }
        Move-Item "$archive.part" $archive -Force
    }
    $hash = (Get-FileHash $archive -Algorithm SHA256).Hash.ToLower()
    if ($hash -ne $MpvSha256) {
        throw "$archive has SHA-256 $hash, expected $MpvSha256. Delete it to download again; if it fails again, do not ship it."
    }
    $MpvDir = Join-Path $PSScriptRoot "build\mpv-$MpvRelease"
    if (Test-Path $MpvDir) { Remove-Item $MpvDir -Recurse -Force }
    New-Item -ItemType Directory -Force $MpvDir | Out-Null
    # Windows' own tar (libarchive) reads .7z. By full path: Git's GNU tar, first on PATH in a Git Bash
    # session, cannot, and reads "C:" as a remote host.
    & (Join-Path $env:SystemRoot 'System32\tar.exe') -xf $archive -C $MpvDir
    if ($LASTEXITCODE -ne 0) { throw "Could not unpack $archive" }
}
$mpvExe = Join-Path $MpvDir 'mpv.exe'
if (-not (Test-Path $mpvExe)) { throw "mpv.exe not found in $MpvDir" }
$dest = Join-Path $app 'mpv'
New-Item -ItemType Directory -Force $dest | Out-Null
# What mpv needs at run time. Not its updater, installer or file-association scripts: the copy inside
# Tessera Wall is updated by building a new Tessera Wall, and must not register itself as the system's player.
foreach ($item in 'mpv.exe', 'd3dcompiler_43.dll', 'mpv', 'doc') {
    $src = Join-Path $MpvDir $item
    if (Test-Path $src) { Copy-Item $src (Join-Path $dest $item) -Recurse -Force }
}

# 2a. the Vulkan loader beside mpv.exe (checked against the pinned SHA-256)
$vulkanZip = "VulkanRT-X64-$VulkanVersion-Components.zip"
$vulkanCache = Join-Path $PSScriptRoot "downloads\$vulkanZip"
if (-not (Test-Path $vulkanCache)) {
    New-Item -ItemType Directory -Force (Split-Path $vulkanCache) | Out-Null
    $url = "https://sdk.lunarg.com/sdk/download/$VulkanVersion/windows/$vulkanZip"
    "Downloading $url"
    Invoke-WebRequest $url -OutFile "$vulkanCache.part" -UseBasicParsing
    Move-Item "$vulkanCache.part" $vulkanCache -Force
}
$hash = (Get-FileHash $vulkanCache -Algorithm SHA256).Hash.ToLower()
if ($hash -ne $VulkanSha256) {
    throw "$vulkanCache has SHA-256 $hash, expected $VulkanSha256. Delete it to download again; if it fails again, do not ship it."
}
$vulkanTmp = Join-Path $PSScriptRoot 'build\vulkan'
if (Test-Path $vulkanTmp) { Remove-Item $vulkanTmp -Recurse -Force }
Expand-Archive $vulkanCache $vulkanTmp
$vulkanRoot = Join-Path $vulkanTmp "VulkanRT-X64-$VulkanVersion-Components"
Copy-Item (Join-Path $vulkanRoot 'x64\vulkan-1.dll') (Join-Path $dest 'vulkan-1.dll') -Force
$vulkanLicence = Join-Path $vulkanRoot 'VulkanRT-License.txt'
"Bundled: Vulkan loader $((Get-Item (Join-Path $dest 'vulkan-1.dll')).VersionInfo.FileVersion)"

$mpvVersion = (& $mpvExe --version | Select-Object -First 1)
"Bundled: $mpvVersion$(if (-not $pinned) { '  (UNPINNED local build: not for release)' })"

# 2b. bundled yt-dlp (checked against the pinned SHA-256)
$ytdlpCache = Join-Path $PSScriptRoot "downloads\yt-dlp-$YtdlpVersion.exe"
if (-not (Test-Path $ytdlpCache)) {
    New-Item -ItemType Directory -Force (Split-Path $ytdlpCache) | Out-Null
    $url = "https://github.com/yt-dlp/yt-dlp/releases/download/$YtdlpVersion/yt-dlp.exe"
    "Downloading $url"
    Invoke-WebRequest $url -OutFile "$ytdlpCache.part" -UseBasicParsing
    Move-Item "$ytdlpCache.part" $ytdlpCache -Force
}
$hash = (Get-FileHash $ytdlpCache -Algorithm SHA256).Hash.ToLower()
if ($hash -ne $YtdlpSha256) {
    throw "$ytdlpCache has SHA-256 $hash, expected $YtdlpSha256. Delete it to download again; if it fails again, do not ship it."
}
New-Item -ItemType Directory -Force (Join-Path $app 'yt-dlp') | Out-Null
Copy-Item $ytdlpCache (Join-Path $app 'yt-dlp\yt-dlp.exe') -Force
Set-Content (Join-Path $app 'yt-dlp\version.txt') $YtdlpVersion -NoNewline   # read by ytdlp.bundled_version
"Bundled: yt-dlp $YtdlpVersion"

# 2c. bundled Deno, beside yt-dlp (checked against the pinned SHA-256)
$denoCache = Join-Path $PSScriptRoot "downloads\deno-$DenoVersion-x86_64-pc-windows-msvc.zip"
if (-not (Test-Path $denoCache)) {
    $url = "https://github.com/denoland/deno/releases/download/v$DenoVersion/deno-x86_64-pc-windows-msvc.zip"
    "Downloading $url"
    Invoke-WebRequest $url -OutFile "$denoCache.part" -UseBasicParsing
    Move-Item "$denoCache.part" $denoCache -Force
}
$hash = (Get-FileHash $denoCache -Algorithm SHA256).Hash.ToLower()
if ($hash -ne $DenoSha256) {
    throw "$denoCache has SHA-256 $hash, expected $DenoSha256. Delete it to download again; if it fails again, do not ship it."
}
$denoTmp = Join-Path $PSScriptRoot 'build\deno'
if (Test-Path $denoTmp) { Remove-Item $denoTmp -Recurse -Force }
Expand-Archive $denoCache $denoTmp
Copy-Item (Join-Path $denoTmp 'deno.exe') (Join-Path $app 'yt-dlp\deno.exe') -Force
$denoReported = (& (Join-Path $app 'yt-dlp\deno.exe') --version | Select-Object -First 1)
if ($denoReported -notmatch "^deno $([regex]::Escape($DenoVersion)) ") { throw "deno.exe reports '$denoReported'" }
"Bundled: $denoReported"

if ($pinned) {
    $origin = @"
  Build:          $MpvAsset
                  SHA-256 $MpvSha256
  Built by:       the mpv-winbuild-cmake project, release $MpvRelease
                  https://github.com/shinchiro/mpv-winbuild-cmake/releases/tag/$MpvRelease
  mpv source:     https://github.com/mpv-player/mpv/tree/$MpvCommit
  The build scripts, which fetch every library compiled into mpv.exe (FFmpeg, libass, libplacebo and
  others) from its upstream source, are in that project at the same release:
                  https://github.com/shinchiro/mpv-winbuild-cmake/tree/$MpvRelease
"@
} else {
    $origin = "  Build:          unpinned local copy from $MpvDir (development build, not for release)"
}
@"
Tessera Wall $version includes a copy of mpv, a separate program that Tessera Wall starts to play each video.

  $mpvVersion
  Location in this installation: mpv\mpv.exe
$origin

mpv is free software licensed under the GNU General Public License (version 2 or later; builds that
include GPLv3 components are under version 3). It is not part of Tessera Wall and Tessera Wall's MIT licence does
not apply to it. mpv comes with no warranty.

  Project:        https://mpv.io   https://github.com/mpv-player/mpv
  Licence text:   https://github.com/mpv-player/mpv/blob/master/LICENSE.GPL

Tessera Wall also includes yt-dlp $YtdlpVersion (yt-dlp\yt-dlp.exe, SHA-256 $YtdlpSha256), which mpv
uses to play links to web pages such as YouTube. It is released into the public domain (the Unlicense).
This copy is never modified; unless update checks are switched off, Tessera Wall keeps a separate copy in
%LOCALAPPDATA%\TesseraWall\yt-dlp updated from yt-dlp's stable releases.
  Project:        https://github.com/yt-dlp/yt-dlp

Tessera Wall also includes Deno $DenoVersion (yt-dlp\deno.exe, from deno-x86_64-pc-windows-msvc.zip, SHA-256
$DenoSha256), the JavaScript runtime yt-dlp uses for YouTube. Its licence follows at the end of this file.
  Project:        https://deno.com   https://github.com/denoland/deno

Tessera Wall also includes the Vulkan loader $VulkanVersion (mpv\vulkan-1.dll, from LunarG's
$vulkanZip, SHA-256 $VulkanSha256), which mpv needs to start on PCs whose graphics driver does not
install it. It is open source (Apache 2.0 and MIT); its licence follows at the end of this file.
  Project:        https://github.com/KhronosGroup/Vulkan-Loader   https://vulkan.lunarg.com

Tessera Wall also includes hookdial $HookdialVersion (hookdial\), an mpv script every player loads for the Look
panel: it gives a shader's tunable values to Tessera Wall and applies changes. MIT licence (hookdial\LICENSE).
data\shader-catalogue.json is hookdial's shader catalogue (MIT); the shaders it lists are not included and keep
their own licences, shown before each download and saved beside each downloaded shader.
  Project:        https://github.com/jdotcollins/mpv-hookdial

Tessera Wall also includes Python (PSF licence), Tcl/Tk (BSD-style licence), tkinterdnd2 (MIT), tkdnd (BSD) and
truststore (MIT, https://github.com/sethmlarson/truststore).
"@ | Set-Content (Join-Path $app 'THIRD-PARTY-NOTICES.txt') -Encoding utf8
@("", "---- Deno $DenoVersion ----", "") + (Get-Content (Join-Path $PSScriptRoot 'licenses\deno-LICENSE.md')) |
    Add-Content (Join-Path $app 'THIRD-PARTY-NOTICES.txt') -Encoding utf8
@("", "---- Vulkan loader $VulkanVersion ----", "") + (Get-Content $vulkanLicence) |
    Add-Content (Join-Path $app 'THIRD-PARTY-NOTICES.txt') -Encoding utf8
Copy-Item tesserawall.ico, tesserawall.png $app -Force          # window icons, loaded by set_icon() at run time
Copy-Item probe.lua $app -Force                                 # mpv script used by probe.py (templates)
Copy-Item vendor\hookdial (Join-Path $app 'hookdial') -Recurse -Force   # mpv script for looks (looks.py)
New-Item -ItemType Directory -Force (Join-Path $app 'data') | Out-Null
Copy-Item data\shader-costs.json (Join-Path $app 'data') -Force   # GPU cost per shader, for the Look panel (looks.py)
Copy-Item data\shader-catalogue.json (Join-Path $app 'data') -Force   # hookdial's catalogue, for Get more shaders (shader_downloads.py)
Copy-Item LICENSE (Join-Path $app 'LICENSE.txt') -Force
Copy-Item VERSION (Join-Path $app 'VERSION') -Force     # read by the update check (updates.current_version)
Copy-Item README.md (Join-Path $app 'README.md') -Force

"App folder: $app  ($([math]::Round((Get-ChildItem $app -Recurse -File | Measure-Object Length -Sum).Sum / 1MB)) MB)"
if ($SkipInstaller) { return }
Build-Installer
