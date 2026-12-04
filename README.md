<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo/banner-dark.png">
  <img alt="Tessera Wall: many videos at once, as one full-screen wall" src="assets/logo/banner-light.png">
</picture>

<p>
  <a href="https://github.com/jdotcollins/tessera-wall/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/jdotcollins/tessera-wall?label=release&color=FFB547&labelColor=3B1541"></a>
  <img alt="Windows 10 and 11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-3B1541">
  <a href="LICENSE"><img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-3B1541"></a>
</p>

Tessera Wall opens several videos at once as one full-screen wall. Point at a video and its sound fades
in while it grows and the others dim: you watch them all and listen to one. It plays files, folders,
YouTube and Twitch links, whole channels and searches, with [mpv](https://mpv.io) doing the playing.

Good for:

- several live streams, matches or a race day at once;
- a folder of clips or camera footage, to find the moment you want;
- a channel's Shorts, a playlist or a YouTube search as a wall that never runs out;
- a wall of video in a shop, a studio or behind a stream (clean mode hides everything but the videos).

<!-- Demo recording of the wall goes here: hover, grow, sound following the pointer. -->

## Install

**[Download the installer](https://github.com/jdotcollins/tessera-wall/releases/latest)**
(*TesseraWall-setup-x.y.z.exe*) and run it. Windows 10 or 11, 64-bit. It installs for your account only,
without administrator rights, and includes everything it needs: mpv, yt-dlp and Deno.

Windows will probably show a blue **"Windows protected your PC"** box, because the installer is not yet
signed by a known publisher. Click **More info**, then **Run anyway**.

<details>
<summary>Run from source instead (for developers)</summary>

Needs Python 3.11 or newer and [mpv](https://mpv.io/installation/) installed separately (found on `PATH`
or in the usual folders; otherwise set `mpv_path` in the settings file). Optional:
`pip install tkinterdnd2` to drop files onto an open wall.

```
git clone https://github.com/jdotcollins/tessera-wall.git
cd tessera-wall
powershell -ExecutionPolicy Bypass -File install.ps1
```

`install.ps1` adds **Tessera Wall** and **Tessera Wall (random 6)** to Explorer's *Send to* menu and
puts a shortcut on the Desktop. `install.ps1 -Uninstall` removes them. Re-run it if you move the folder.

</details>

## What it does

<table>
<tr>
<td width="50%" valign="top">

**Point to listen.** Sound follows the pointer with a short crossfade; the video you point at grows and
the others dim. Click to pin one, or press **K** to keep its sound while you look around.

</td>
<td width="50%" valign="top">

**Files, folders and links.** Drop videos or folders on it, press **Ctrl+V** with a link copied, or
right-click in Explorer. YouTube, Twitch and the other sites yt-dlp supports, and direct streams.

</td>
</tr>
<tr>
<td valign="top">

**Walls that never run out.** Open a channel, its Shorts, a playlist or a YouTube search, and the wall
picks videos from it. When one ends, another takes its place.

</td>
<td valign="top">

**Templates.** Fixed rows of matching shapes: four 16:9 in a grid, portrait clips side by side, one big
above three small. *Best fit* picks the layout that fills your screen.

</td>
</tr>
<tr>
<td valign="top">

**Look closer, keep in step.** **Ctrl**+wheel magnifies part of a video. **G** makes every video follow
the one you point at, for footage from several cameras.

</td>
<td valign="top">

**Kind to your PC.** Before opening a video it checks that your graphics card and memory have room,
instead of letting the PC slow to a crawl. Up to 24 videos.

</td>
</tr>
</table>

<p>
  <img alt="The start window: drop videos, folders or links, or choose them" src="assets/screenshots/start-window.png" width="50%">
  <img alt="The Settings window" src="assets/screenshots/settings.png" width="46%">
</p>

## The keys that matter

| Key | Does |
|---|---|
| Point at a video | Its sound, bigger, the others dimmed |
| Click / double-click | Pin it / zoom it to most of the screen |
| Right-click | Its menu, with each item's key |
| `Left` `Right`, wheel | Seek; with `Shift`, seek all |
| `Up` `Down` | Volume |
| `Space` | Pause; `Shift+Space` pauses all |
| `N` / `Page Down` | Another random video / the next file in its folder |
| `+` / `-` | One more video / one fewer |
| `Ctrl+V` | Open the links on the clipboard |
| `I` | Clean mode: only the videos |
| `V` | Look: one shader (a CRT effect, sharpening…) on every video, tuned with sliders |
| `H` | Every control, on screen |
| `Esc` | Back out of pin or zoom, then quit |

All of them, with templates, channels and settings explained: **[the user guide](docs/GUIDE.md)**.

## Privacy

No account, no tracking, nothing about you or your videos is sent anywhere. Tessera Wall goes online
only for the links you open, a weekly check for a newer release (it asks GitHub for the latest version
number), and keeping its copy of yt-dlp current so web links keep working. `update_check = false` in the
settings file stops both checks. *Get more shaders* contacts GitHub only when you click a preview or
*Install*; its list ships with the app. **Copy diagnostics**, for bug reports, only puts text on your clipboard.

## Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by
[SignPath Foundation](https://signpath.org). Until that is set up, releases are unsigned and say so.

- Committers and reviewers: [jdotcollins](https://github.com/jdotcollins)
- Approvers: [jdotcollins](https://github.com/jdotcollins)

Every signed file is built by GitHub Actions from this repository's tagged source
([release.yml](.github/workflows/release.yml)), and each signing request is approved by hand. Privacy:
see [Privacy](#privacy) above; this program will not transfer any information to other networked systems
unless specifically requested by the user or the person installing or operating it, apart from the update
checks described there, which `update_check = false` turns off.

## Questions

**Mac or Linux?** Windows only. The wall is built on Windows features (embedding a player in each tile,
ending every player with the app), so other systems would need a different design.

**Do I need mpv?** No, a tested copy is included. Your own mpv settings and scripts are left alone
unless you turn on `use_user_mpv_config`.

**Is this part of mpv?** No. Tessera Wall is an independent app that uses mpv to play each video. The
purple in its icon is a nod to mpv, not an affiliation.

**How many videos can it play?** Up to 24, as many as your graphics card has room for. Six 1080p videos
use about 1 GB of graphics memory.

**Something went wrong.** Click **Copy diagnostics** in the start window and paste it into an
[issue](https://github.com/jdotcollins/tessera-wall/issues). More in
[troubleshooting](docs/GUIDE.md#troubleshooting).

## Status

Beta. Developed and tested on one PC (Windows 11, one 2560×1440 monitor at 100, 125 and 150 % scaling,
AMD graphics) and on a fresh Windows 11 install. Other graphics cards, Windows 10 and more than one
monitor are untested so far: if you try it on one of those, a short
[report](https://github.com/jdotcollins/tessera-wall/issues) (it works, or what went wrong) helps a lot.

## Building and development

`build.ps1` produces the standalone app (no Python needed) with its pinned copy of mpv, and the Windows
installer; releases are built by GitHub Actions. See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for how
it works, the rules that keep it stable, the tests and the release checklist.

## How it's made

Written with an AI coding assistant (Claude, in Claude Code). I review and test every change, make the decisions and answer for the result.

## Licence

MIT. See [LICENSE](LICENSE). The installer also includes mpv (GPL), yt-dlp (Unlicense) and Deno (MIT),
separate programs under their own licences; see `THIRD-PARTY-NOTICES.txt` in the installation.
