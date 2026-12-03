# Tessera Wall user guide

Everything Tessera Wall can do, in more detail than the [README](../README.md): opening videos, web
links, channels and searches, templates, every key, settings, updates and troubleshooting.

- [Use](#use)
  - [Web videos](#web-videos)
  - [Templates](#templates)
- [Settings](#settings)
- [Updates](#updates)
- [Troubleshooting](#troubleshooting)

## Use

- Start Tessera Wall with nothing selected and a small window asks what to play: drop videos or folders on
  it, choose them with a button, use a template, reopen the last session where you left it, or open a
  wall you saved.
- Or select videos or a folder in Explorer, right-click, and choose **Play together in Tessera Wall**
  or **Send to > Tessera Wall** (on Windows 11 both are under *Show more options*).
- Or drop them on the Desktop shortcut. Doing either while a wall is open adds to it.
- **Send to > Tessera Wall (random 6)** opens six random videos from the selection.
- Command line: `pythonw tesserawall.pyw [--random N] [--resume] [--template NAME] FILE_OR_FOLDER...`

### Web videos

Links work as well as files: YouTube, Twitch and the other sites [yt-dlp](https://github.com/yt-dlp/yt-dlp)
supports, and direct stream addresses (`.m3u8`, `.mp4` links, RTMP). Copy a link and press **Ctrl+V** in
the start window or the wall, drag a link from your browser onto either, or give links on the command
line. Each link plays at up to 1080p (`stream_max_height` in the settings file); on Twitch an ad at the
start of a stream may play at a higher quality before the stream itself begins. Templates, **N** and
*Move on* work with files in folders only, so they leave links alone.

**Channels, Shorts and playlists.** Give a YouTube channel, one of its tabs or a playlist instead of a
single video, for example `https://www.youtube.com/@NASA/shorts`, and the wall opens 6 random videos from
it (*Videos from a channel, playlist or search* in Settings). From then on that channel works like a folder:
**N** swaps a video for another from it, **+** adds one more, **Page Down**/**Page Up** step through it in
order, and *Move on* keeps picking from it. When one of its videos ends, another from it takes its place,
so a Shorts tab becomes an endless wall of that creator's Shorts (*When a channel or playlist video ends*
in Settings, or **E** while pointing at one, changes that to the next in order or to playing it again).
While a video plays, Tessera Wall looks up the one that will follow it, so the switch takes about half a
second instead of several, and the tile fades through black rather than freezing on the last frame. A channel link on its own means its Videos tab. The newest
500 videos are listed, which takes a few seconds for a big channel, and the list is remembered for a
day.

**Searches.** A YouTube search works the same way: choose *Search YouTube…* in the start window or the
menu bar and type what you want, or paste a YouTube results link
(`https://www.youtube.com/results?search_query=…`). The first 100 results are listed, in about five
seconds, and the wall opens 6 of them. On the command line, `TesseraWall.exe "ytsearch:lofi hip hop"`
does the same.

**Random or newest.** *Which ones* in Settings picks videos from a channel, playlist or search at random
(the default) or *Newest first*: a channel's latest uploads, a playlist from the top, a search's best
matches. Either way, a video that has already been on the wall comes back only once all the others have
been, and N, *Move on* and the endless feed work down the list. With *Newest first* a channel's list is
fetched again after an hour instead of a day.

**Recent and pinned.** The channels, playlists and searches you open are remembered: the start window
lists the latest ones under *Channels and searches*, and the menu bar's *Recent* opens one in the wall.
Click the star next to one, in either list, to pin it, so it stays at the top of both; the cross in the
start window removes one.

To keep data use down, each video asks for a quality that suits its share of the screen (720p with
six on a 1440p monitor), never above `stream_max_height`.

Live streams work while the channel is live. Sites change often and sometimes break playback for a while,
so Tessera Wall keeps yt-dlp up to date (see *Updates*). If a link will not open, it checks for a newer
yt-dlp straight away and tries the link again before giving up. YouTube also needs
[Deno](https://deno.com), which is included.

### Templates

A template opens videos of matching shapes from a folder, picked at random, in fixed rows: for example
four 16:9 videos in a 2×2 grid, or four portrait videos side by side. Choose **Use a template…** in the
start window, or right-click a folder and choose **Play as a template in Tessera Wall** (on Windows 11
under *Show more options*). The first time, Tessera Wall reads every video's shape, which takes a moment
for a large folder; after that it remembers.

- **Best fit** looks at what the folder holds and picks the shape and number of videos that fill your
  screen best (at most 9; `best_fit_max` in the templates file).
- Built in: 2×2, 3×3 and 4×4 landscape; 3 or 4 portrait in a row; 2 square side by side; one landscape
  above three portrait.
- If the folder does not have enough matching videos, the wall opens what it found and says so.
- A template wall keeps its arrangement: pointing at a video brings its sound and outline but does not
  enlarge it (press **L** for *Grow on hover* if you want that).
- **N** in a template wall swaps in another random video *of the same shape*, so the rows keep fitting.
- For an endless random wall, set *When a video ends* to *Random from folder* in Settings (or press
  **E** in the wall): each video that finishes is replaced by another of the same shape.
- For long videos, set *Move on* (or press **Ctrl+E**) so each video is replaced after 30 s to 2 min,
  and tick *Start videos at a random point* to see a different part of each one. The video you are
  pointing at is never moved on.

Your own templates go in `%APPDATA%\TesseraWall\templates.toml` (created with an example). Each row lists
the shape of each slot, `landscape`, `portrait`, `square`, `any` or an exact ratio such as `"16:9"` or
`"2.39"`:

```toml
[[template]]
name = "Big one, four small"
rows = [["landscape"], ["landscape", "landscape", "landscape", "landscape"]]
```

A slot can take its videos from a folder of its own: give it as `{ shape = ..., folder = ... }`, with
an absolute path or one relative to the folder you apply the template to (use single quotes for Windows
paths):

```toml
[[template]]
name = "Films above, phone clips below"
rows = [["landscape", "landscape"],
        [{ shape = "portrait", folder = 'D:\Videos\Phone' }, { shape = "portrait", folder = 'D:\Videos\Phone' },
         { shape = "portrait", folder = 'D:\Videos\Phone' }]]
```

A template whose slots *all* have their own folders needs no folder at all: it appears in the start
window as **Play template "…"** and opens with one click.

From the command line: `--template "2x2 landscape" FOLDER`, or `--template best FOLDER` (no FOLDER for a
template whose slots all have folders).

To look closely at part of a video (a face in the crowd, a camera's corner, a scoreboard), hold **Ctrl**
and turn the wheel over it: it magnifies around the spot you point at, and dragging moves the picture.
The rest of the wall stays as it is. **Z** or Ctrl+wheel back brings it to normal size; a new file in
that spot starts at normal size.

For a wall that is just videos (signage, a background wall, recording or streaming the screen), press
**I** for clean mode: no outline, dimming, progress line, menu bar, messages or pointer. Every key and
the mouse still work, and **I** brings it all back. Each of those can also be switched off on its own in
Settings, under *On screen*, where *Clean mode* makes every wall open that way.

Press **H** in the wall for the list of controls, or rest the pointer on the top edge of the screen
for a small menu bar with *Add videos*, *Add a folder*, *Search YouTube…*, *Recent*, *Controls*, *Save wall…*,
*Settings* and *Close*, each with its key shown. From the keyboard, **F10** opens the menu bar (arrows move, Enter picks, Esc closes);
**Ctrl+O** adds videos, **Ctrl+Shift+O** a folder, and **Ctrl+F** searches YouTube.

A wall holds up to 24 videos. Before opening each one, Tessera Wall estimates whether your graphics card
and free memory have room for it; videos that would not fit are left out and the wall says so, instead
of the whole PC slowing to a crawl.

| Input | Action |
|---|---|
| Hover | Focus a video: audio fades to it, it enlarges, the others dim |
| Click | Pin the video so hover cannot change focus (click again to release) |
| Double-click | Zoom the video to most of the screen (again to undo) |
| Right-click | Menu for that video (pause, pin, zoom, keep its sound, next or random video, tracks, snapshot, close), each item with its key |
| `Ctrl`+wheel | Magnify the video under the pointer, up to 8x, around the spot you point at |
| Drag a magnified video | Look around it |
| Drag onto another video | Swap their positions |
| Point at / click / drag the bottom edge | Show the time under the pointer / seek within the focused video |
| `Tab` / `Shift+Tab` | Focus the next / previous video (moves the pin, if one is set) |
| `1` … `9` | Focus and pin video 1–9, counting row by row (the same number again releases it) |
| `+` / `-` | Add one more random video from the same folder (same shape in a template wall) / close one |
| `Space` / `Shift+Space` | Pause the focused video / pause or resume all |
| `Left` `Right` wheel | Seek the focused video; with `Shift`, seek all |
| `R` | Restart all from the beginning |
| `Up` `Down` | Volume of the video you hear (remembered per video) |
| `K` | Keep the sound on the focused video while you point at others; again to let it follow the pointer |
| `Page Down` / `Page Up` | Next / previous file from the focused video's folder |
| `N` | Swap the focused video for a random one from its folder (same shape, in a template wall) |
| `E` | When a video ends: play it again, play the next file in its folder, a random one, or stop on its last frame |
| `Ctrl+E` | Move every video on to another file after 30 s, 1 min, 2 min, or never (the one you point at stays) |
| `G` | Sync: every video follows the focused one (pause, seek, speed, frame steps); again to stop |
| `Ctrl+G` | Sync, but each video keeps its current time difference (cameras that started at different times) |
| `[` `]` / `Backspace` | Slower / faster; back to normal speed |
| `,` `.` | Step one frame back / forward |
| `B` | Loop a section: set start, set end, clear |
| `T` / `A` | Next subtitle track / next audio track |
| `P` | Save a snapshot of the focused video (in Pictures\Tessera Wall; `snapshot_dir` in the settings file) |
| `X` `Delete` middle-click | Close the focused video |
| `L` | Arrangement: grow on hover, best fit, even grid |
| `C` | Black bars: crop a little, crop to fill, never crop |
| `S` | Settings |
| `Ctrl+S` | Save this wall under a name, to open it again from the start window |
| `Ctrl+V` | Open the links (YouTube, Twitch, stream addresses) on the clipboard, or files and folders copied in Explorer |
| `Ctrl+B` | Black out: hide, pause and mute everything; `Ctrl+B` or `Esc` brings it all back |
| `F5` | Reload the settings file |
| `F10` | Open the menu bar from the keyboard (arrows move, Enter picks, Esc closes) |
| `Ctrl+O` / `Ctrl+Shift+O` | Add videos / add a folder |
| `Ctrl+F` | Search YouTube |
| `U` | Open the download page, when a newer version is available |
| `Z` | The focused video back to normal size after magnifying |
| `I` | Clean mode: hide the outline, progress line, menu bar, messages and pointer (again to bring them back) |
| `0` | Unpin, unfocus, release `K` and mute everything |
| `Esc` | Close the controls list, else release pin/zoom, else quit |
| `Q` | Quit and remember this session |
| Pointer at the top edge | Menu bar: add videos, controls, save wall, settings, close |

## Looks

A look is one mpv shader on every video of the wall: a CRT effect, film grain, sharpening. Press **V** (or
choose *Look* on the top-edge menu bar) to open the Look panel, pick a shader from the list, and move its
sliders: every video changes together. Escape or *Done* closes the panel; the look stays.

The list shows the `.glsl` and `.hook` files in `%APPDATA%\TesseraWall\shaders` (*Open the shaders
folder* creates and opens it) and in mpv's own `%APPDATA%\mpv\shaders`. *Choose a file…* takes one from
anywhere. Shaders are not included with Tessera Wall; libplacebo's
[custom shader page](https://libplacebo.org/custom-shaders/) and mpv's
[User Scripts wiki](https://github.com/mpv-player/mpv/wiki/User-Scripts#user-shaders) list many.

*Get more shaders…*, at the end of the list, shows a catalogue of shaders chosen and checked for Tessera
Wall, with a description, the GPU cost, the licence and a link to the source of each, and a short preview
clip. *Install* downloads one into Tessera Wall's shaders folder; it then appears in the list. Each download
is checked against the catalogue that came with your version, and a file that differs is not kept. A file
with the same name already in the folder is never replaced, and *Remove* only removes shaders installed
this way. Each installed shader gets a `.licence.txt` file beside it with its licence and source.

The sliders are the values the shader's author made tunable (its `//!PARAM` lines, or the numeric
`#define`s of a shader that has none). Your values are remembered per shader, so switching back to one
brings its tuning back, and new videos join with them. *Reset values* goes back to the shader's own.

Things to know:

- A shader runs once per video, so a heavy one on a big wall costs that many times as much; if the videos
  start to stutter, choose a lighter shader or fewer videos.
- Some shaders (many CRT ones) only work with mpv's default renderer, which Tessera Wall uses. A shader
  that fails shows why at the bottom of the panel.
- The look replaces any shaders your own mpv config adds (`use_user_mpv_config`).
- If the videos crash, freeze or go black while a look is on (a shader too heavy for the graphics card can
  make Windows reset the graphics driver), the look is switched off at once. That shader is not put back by
  itself: choosing it again shows what happened and asks first. If Tessera Wall did not close properly
  while a look was on (for example a forced power-off), it starts without the look and offers to turn it
  back on.

The sliders come from [hookdial](https://github.com/jdotcollins/mpv-hookdial), an mpv script included with
Tessera Wall.

## Settings

The settings most people want are in a **Settings** window: press **S** in the wall, choose *Settings*
on the top-edge menu bar, or click *Settings* in the start window. Changes apply immediately and are
saved as you make them.

Everything else lives in `%APPDATA%\TesseraWall\config.toml`, which the Settings window also writes to. The file is created the first time Tessera Wall runs,
with every setting listed, described and commented out. Remove the `#` from a line, change the value,
and press **F5** in the wall to apply it. A mistake in the file never stops the wall: a bad line is
ignored and reported on screen.

## Updates

Tessera Wall does not update itself. Once a week it asks GitHub for the number of the latest release, and
if it is newer than yours, the start window and the wall tell you and offer the download page. That
request contains nothing about you, your videos or your settings; GitHub sees it like any website visit.
To switch it off, set `update_check = false` in the settings file.

yt-dlp, which plays web links, is different: video sites change faster than Tessera Wall releases, so
Tessera Wall keeps a second copy of it in `%LOCALAPPDATA%\TesseraWall\yt-dlp` up to date. Once a day,
and straight away when a link will not open (at most every few hours), it asks yt-dlp's GitHub releases
for a newer stable version and downloads it if there is one. The copy installed with Tessera Wall is
never changed: if an update ever fails to run, or a link fails with it, Tessera Wall goes back to the
installed copy. `update_check = false` stops all of this; a yt-dlp you installed yourself
(`ytdlp_path`) is never touched.

Each Tessera Wall release includes tested copies of mpv and Deno. New versions of those reach you through
new Tessera Wall releases, not separately.

## Troubleshooting

- **"The video player component (mpv) is missing"**: run the installer again to repair it. If you run
  from source, install mpv or set `mpv_path = "C:\\path\\to\\mpv.exe"` in the settings file.
- **Something misbehaves**: open Tessera Wall (the start window) and click **Copy diagnostics**, then
  paste the result into an [issue](https://github.com/jdotcollins/tessera-wall/issues). It holds your
  Windows, graphics and display details and the end of the log of the run before, which is usually the
  one that went wrong. Read it before posting: the log names the videos and links you played. The log
  itself is `%TEMP%\tesserawall.log` (this run) and `%TEMP%\tesserawall.previous.log` (the run before).
- **GPU driver timeout or reset popups**: keep `safe_rendering = true` (the default). If they still
  happen, set `anim_ms = 0`, then try `extra_mpv_args = ["--vo=gpu"]`, then `["--hwdec=no"]`.
- **HDR videos look flat**: that is the cost of `safe_rendering`. Setting it to `false` restores HDR
  output, at the risk above.
- **Playback stutters with many large videos**: try `unfocused_skip = "nonref"`.
