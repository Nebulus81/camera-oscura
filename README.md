# Camera Oscura

**From camera-scanned film negatives to finished photos: a JPEG to share, or a DNG for
Lightroom.**

*Put in your negative scans: out comes a file ready to use — a JPEG to share, or a DNG you
edit like a RAW from your mirrorless.*

[Leggi in italiano](README.it.md)

![Develop: one frame with the roll data, conversion and adjustment panels and the filmstrip](docs/screenshots/develop-dark.png)

Camera Oscura is a free desktop app for Windows, working entirely offline, for people who
scan film negatives with their own digital camera. Import a roll and the conversion is done
for you: it evens out the light of your setup (if you add a shot of the empty light panel),
removes the orange mask and inverts every frame with levels shared by the whole roll, so
colours stay consistent. Then use it the way you like: export straight away without touching
a slider; adjust the basics and export a JPEG, with a film strip border if you want one; or
export a linear DNG that opens in Lightroom like a RAW file, with every adjustment still
editable. Everything stays on your computer: no account, no cloud, no internet connection.

It works on the whole photo (tone, colour, geometry, grain): there are no masks, brushes or
local retouching. For those, export the DNG and carry on in Lightroom or another editor.

The interface is in English and Italian, with a dark and a light theme.

## Three ways to use it

1. **Convert and export.** Import, check the contact sheet, export: the conversion alone
   already gives you a finished file.
2. **Straight to JPEG.** Adjust the Basic sliders and grain, then export a JPEG (sRGB or
   Adobe RGB), with a film strip border if you like.
3. **DNG for Lightroom.** Export a linear DNG: every adjustment is a Lightroom setting, so you
   edit it like a RAW from your mirrorless.

## How it works

1. **Scan** your negatives with your camera on a light panel, in RAW. If you can, take one
   extra shot of the light panel without film (the *flat field*) and one of a blank piece of
   film (the *film base*).
2. **Import** the folder of scans: choose the film and, for each scanning session, the flat
   field and film base shots if you have them.
3. Camera Oscura **measures the roll**: it finds each frame on the scan, the colour of the
   film base and common levels for the whole roll, and shows the roll as a contact sheet.
4. **Check each frame in Develop**: the conversion is already done; adjust geometry, rotation
   or the basic sliders only where you want.
5. **Export** linear DNG files and import them in Lightroom, or export TIFF or JPEG.

## Main features

### Library: the roll as a contact sheet

![Library: a whole roll as a contact sheet, with picks, rejects and the frame card](docs/screenshots/library-dark.png)

Each roll is shown as strips of six frames, like a contact sheet. Mark the frames you want
to keep (P) or reject (X), filter them, and see at a glance which frames have a warning
(for example a frame that was not found on the scan). You can remove frames imported by
mistake and re-measure the roll at any time. If two different films seem to be in the same roll,
the app tells you and offers to split it into two rolls.

### From negative to positive

![Negative | Positive comparison on the same frame](docs/screenshots/preview-negative-positive.png)

<table>
<tr>
<td width="55%" valign="top">

The conversion works on the linear RAW data, before any curve:

- **Flat field**: the shot of the light panel without film corrects uneven light and
  vignetting of your setup.
- **Film base**: the orange mask is measured automatically on the unexposed film around the
  frames, or taken from your shot of blank film, and divided out.
- **Roll levels**: black and white points are common to the whole roll, so every frame gets
  the same conversion and colours stay consistent; differences in exposure stay as they
  were, like in a RAW file.
- **Film profiles**: Generic C-41 and Kodak Gold 200 (both still estimates, not yet
  calibrated on a colour chart). Use the profile of the film you actually shot.
- **Rendering profile** *Neutro*, embedded in the DNG; *Standard* and *Vivido* will come in
  a later version.

The histogram shows how much of the frame is above white but still **recoverable** in the
DNG, and how much is **lost**.

</td>
<td width="45%" valign="top">
<img src="docs/screenshots/panel-histogram-conversion.png" width="300" alt="Histogram with recoverable and lost highlights, and the Conversion panel: rendering profile, film base, flat field and roll levels">
</td>
</tr>
</table>

### Geometry

<table>
<tr>
<td width="55%" valign="top">

Camera Oscura finds the frame on the scan and proposes crop, straightening, perspective and
curvature correction; each automatic correction has a check box to turn it off. You can also
rotate, flip, set a manual angle and the inset from the frame edge.

Or **crop by hand** (R): move, resize and turn the frame on the whole scan, with fixed
proportions, lines to compose the photo and a ruler to straighten it. You can copy the crop
to other frames.

In the DNG the crop, straightening, rotation and flip are **settings, not pixels**: the
whole scan, film borders included, is in the file and you can change the crop in Lightroom.
With *Frame only* turned off in the Export window, JPEG and TIFF files keep the borders too.

</td>
<td width="45%" valign="top">
<img src="docs/screenshots/panel-geometry-light.png" width="290" alt="Geometry panel in the light theme: auto crop, straighten, perspective, curvature, rotation, flip, manual angle and inset">
</td>
</tr>
</table>

### Basic adjustments and grain

<table>
<tr>
<td width="50%" valign="top">
<img src="docs/screenshots/panel-basic.png" width="290" alt="Basic panel: white balance, temperature, tint, exposure, contrast, highlights, shadows, whites, blacks, vibrance and saturation">
</td>
<td width="50%" valign="top">

The **Basic** panel has the same ten sliders as Lightroom: temperature, tint, exposure,
contrast, highlights, shadows, whites, blacks, vibrance and saturation, plus a channel
balance for the conversion.

In the DNG they are written as Lightroom settings with the same numbers, so in Lightroom you
start where you left off and can change everything. The preview was measured against
Lightroom and comes close, but small differences remain on some photos. In JPEG and TIFF
files the adjustments are applied to the pixels.

The only effect is **grain** (amount, size, roughness): in the DNG it is a Lightroom grain
setting, in JPEG and TIFF it is added to the pixels.

<img src="docs/screenshots/panel-effects.png" width="290" alt="Effects panel with the grain amount, size and roughness sliders">

</td>
</tr>
</table>

### Before and after

![Develop in the light theme "Tavolo Luminoso", with the Before | After comparison](docs/screenshots/develop-light.png)

*Before | After* compares the frame as imported with your adjustments; *Negative | Positive*
shows the scan next to the conversion. Five neutral backgrounds keep the colours honest in
both themes.

### Roll and frame data

<table>
<tr>
<td width="55%" valign="top">

Camera, lens, film and ISO belong to the roll; date, time, shutter speed, aperture, focal
length, place and coordinates can be set for the whole roll or for a single frame. They are
written in the exported files (EXIF and XMP), so Lightroom can show and search them. Empty
fields are not written.

</td>
<td width="45%" valign="top">
<img src="docs/screenshots/panel-roll-data.png" width="270" alt="Roll envelope panel with camera, lens, film and ISO, and the frame data: date, time, shutter speed and aperture">
</td>
</tr>
</table>

### Export

![Export window: JPEG with the film strip border, one preview per frame](docs/screenshots/export.png)

- **Linear DNG** (the main format): all development settings stay editable in Lightroom.
- **16-bit TIFF** (ProPhoto RGB) and **JPEG** (sRGB or Adobe RGB, four quality levels), also
  as an extra JPEG next to the DNG, with an optional long side (2160 or 1080 px).
- An optional **film strip border** for JPEG files: a 35 mm strip for 3:2 and panoramic
  photos, a medium format border for the other shapes.
- File names from a pattern, and never overwritten without asking.

## Download and install

Requirements: a 64-bit PC with **Windows 10 or 11**. No Python or other program is needed.

With both side panels of the Library open the window needs at least about 1290 px of width
(1364 in Italian). On narrower screens the Library keeps one side panel open at a time
(opening one closes the other), while Develop keeps both; screens down to 1366 × 768 at 125%
scale are supported, and the Import, Export and Settings windows scroll.

From the [Releases](https://github.com/Nebulus81/camera-oscura/releases) page download one of:

- `CameraOscura-<version>-Setup.exe` — the installer: it needs administrator rights and installs
  the program for all users in `C:\Program Files\Camera Oscura` (Start menu shortcut,
  uninstaller).
- `CameraOscura-<version>-Portable.zip` — the portable version: unzip it anywhere (also on a USB
  drive) and start `Camera Oscura.exe`. Settings and catalog are kept in
  `%APPDATA%\CameraOscura` in both versions.

### Windows warnings

Camera Oscura is an independent open source project and its files are not signed with a
paid Windows code-signing certificate. Because of this, Windows shows one or two warnings.
They are normal for unsigned programs:

- **User Account Control (always, with the installer).** The installer needs administrator
  rights, so Windows always asks "Do you want to allow this app from an unknown publisher
  to make changes to your device?", with **Publisher: Unknown**. Click **Yes** (Windows may
  ask for an administrator password). The portable version does not need administrator
  rights and does not show this window.
- **SmartScreen (sometimes, for files downloaded from the internet).** Before that, the first
  time you open a file downloaded from the internet (the installer, or `Camera Oscura.exe`
  from the portable zip), Windows may show a blue window "Windows protected your PC". Click
  **More info**, then **Run anyway**. It may not appear at all.

If you want to be sure the file is the original one before saying yes, check it as described
below.

### Check that the file is genuine

Each release has a `SHA256SUMS.txt` file and a signature (`.minisig`) for every file.

**SHA256** (in PowerShell, in the folder of the downloaded file):

```powershell
Get-FileHash .\CameraOscura-<version>-Setup.exe -Algorithm SHA256
```

Replace `<version>` with the version you downloaded, for example `0.2.0-beta.3`, here and in
the commands below.

The value must be the same as the one written for that file in `SHA256SUMS.txt`.

**minisign** (proves that the files come from the author): install
[minisign](https://jedisct1.github.io/minisign/), put the `.minisig` files next to the
downloaded ones and run:

```powershell
minisign -Vm CameraOscura-<version>-Setup.exe -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
minisign -Vm CameraOscura-<version>-Portable.zip -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
minisign -Vm SHA256SUMS.txt -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
```

The project's public key is:

```
RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
```

Files from 0.2.0-beta.1 on are signed with this key. The files of 0.1.0 were signed with the
previous key, `RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9`: use that one to check them.

"Signature and comment signature verified" means the file is genuine.

## Run from the source code

Needs Python 3.11 or later.

```powershell
git clone https://github.com/Nebulus81/camera-oscura.git
cd camera-oscura
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .[dev]
.venv\Scripts\python.exe -m camera_oscura.ui
```

Tests: `.venv\Scripts\python.exe -m pytest -m "not slow"`. Tests that need real scans are
skipped when the scans are not there. How to build the installer: `packaging/README.md`.

Optional: the new Rust calculation engine (Settings › Advanced, off by default) needs Rust and maturin:
`.venv\Scripts\python.exe scripts\build_rust.py`. Without it, Python is used.

## Alternatives

If you want more control over the conversion, look at **NegPy** and **FreeCCR**: they are
more technical open source tools for film negative conversion.

## License

- Program code: **GNU GPL v3.0 or later** (`LICENSE`). Copyright © 2026 Marco Duranti.
- Design (theme colour tokens in `docs/design/`, app icon, film frame image) and the screenshots in
  `docs/screenshots` (photos by Marco Duranti): **CC BY-NC-ND 4.0**, see `LICENSE-DESIGN.md`.
- Fonts: SIL Open Font License 1.1. Other libraries: see `THIRD_PARTY_NOTICES.md`.

If you distribute a modified version, say clearly that it is modified and that it is not
the original Camera Oscura.

Kodak, Adobe, Lightroom and DNG are trademarks of their owners and are named only to
describe compatibility. Camera Oscura is not affiliated with, endorsed or sponsored by them.

Contributions, and especially film calibrations, are welcome: see `CONTRIBUTING.md`.
