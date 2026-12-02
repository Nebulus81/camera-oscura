# Camera Oscura

**Turn film negative scans made with a digital camera into files ready for Lightroom.**

*Put in your negative scans: out comes a file ready to edit, as if you had shot it in RAW
with your mirrorless.*

[Leggi in italiano](README.it.md)

![Develop: one frame with the roll data, conversion and adjustment panels and the filmstrip](docs/screenshots/develop-dark.png)

Camera Oscura is a free desktop app for Windows for people who scan their film with their
own digital camera. It reads the RAW files of your scans, corrects the light of your setup,
removes the orange mask and inverts the negative, then writes a **linear DNG** that behaves
like a RAW file in Lightroom: temperature, tint, exposure, highlights and the other sliders
still work there.

It is a conversion tool, not an editor: it gives you a clean, consistent starting point for
the whole roll, and creative editing is done afterwards in Lightroom (or any program that
reads DNG). If you only want JPEG files, the basic adjustments are there too.

Everything stays on your computer: no account, no cloud, no internet connection. The
interface is in English and Italian, with a dark and a light theme.

## How it works

1. **Scan** your negatives with your camera on a light panel, in RAW. If you can, take one
   extra shot of the light panel without film (the *flat field*) and one of a blank piece of
   film (the *film base*).
2. **Import** the folder of scans: choose the film and, for each scanning session, the flat
   field and film base shots if you have them.
3. Camera Oscura **measures the roll**: it finds each frame on the scan, the colour of the
   film base and common levels for the whole roll, and shows the roll as a contact sheet.
4. **Check each frame in Develop**: the conversion is already done; adjust crop, rotation or
   the basic sliders only where you want.
5. **Export** linear DNG files and import them in Lightroom, or export TIFF or JPEG.

## Main features

### Library: the roll as a contact sheet

![Library: a whole roll as a contact sheet, with picks, rejects and the frame card](docs/screenshots/library-dark.png)

Each roll is shown as strips of six frames, like a contact sheet. Mark the frames you want
to keep (P) or reject (X), filter them, and see at a glance which frames have a warning
(for example a frame that was not found on the scan).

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
- **Rendering profile** *Neutro*, embedded in the DNG; *Standard* and *Vivido* are planned
  for version 0.2.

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
- An optional **film strip border** for JPEG files.
- File names from a pattern, and never overwritten without asking.

## Download and install

Requirements: a 64-bit PC with **Windows 10 or 11**. No Python or other program is needed.

Known limit of version 0.1: the window needs at least about 1223 px of width (1269 in
Italian) with the Library side panels open. On narrower screens (for example 1366 px at 125%
scale) close a side panel. This will be improved in version 0.2.

From the [Releases](https://github.com/Nebulus81/camera-oscura/releases) page download one of:

- `CameraOscura-0.1.0-Setup.exe` — the installer: it needs administrator rights and installs
  the program for all users in `C:\Program Files\Camera Oscura` (Start menu shortcut,
  uninstaller).
- `CameraOscura-0.1.0-Portable.zip` — the portable version: unzip it anywhere (also on a USB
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
Get-FileHash .\CameraOscura-0.1.0-Setup.exe -Algorithm SHA256
```

The value must be the same as the one written for that file in `SHA256SUMS.txt`.

**minisign** (proves that the files come from the author): install
[minisign](https://jedisct1.github.io/minisign/), put the `.minisig` files next to the
downloaded ones and run:

```powershell
minisign -Vm CameraOscura-0.1.0-Setup.exe -P RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9
minisign -Vm CameraOscura-0.1.0-Portable.zip -P RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9
minisign -Vm SHA256SUMS.txt -P RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9
```

The project's public key is:

```
RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9
```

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
