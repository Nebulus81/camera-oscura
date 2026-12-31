# Camera Oscura

**From camera-scanned film negatives to finished photos: a JPEG to share, or a DNG for
Lightroom.**

*Put in your negative scans: out comes a file ready to use — a JPEG to share, or a DNG you
edit like a RAW from your mirrorless.*

[Leggi in italiano](README.it.md)

![Develop: one frame with the roll data, conversion and adjustment panels and the filmstrip](docs/screenshots/develop-dark.png)

Camera Oscura is a free desktop app for Windows and Mac, working entirely offline, for people who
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

## New in 0.2

- **Mac version**: for Macs with Apple Silicon and macOS 15 or later.
- **Crop by hand** (R): on the whole scan, with fixed proportions, lines to compose and a ruler.
- **Two films in one roll**: the app notices, shows you the two groups and splits the roll in two.
- **Hide the rejected frames**: one button in the Library, and the contact sheet shows only the others.
- **Turn several frames at once**: select them and rotate or flip them together.
- **Find moved scans**: show the app the new folder; picks and edits stay.

![Crop by hand: the whole scan with the crop frame, a grid to compose the photo and the bar to choose proportions and lines](docs/screenshots/crop-by-hand.png)

![Split the Roll window: the frames in two groups, with the buttons to move a frame to the other group](docs/screenshots/split-roll.png)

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

- The **flat field**, your shot of the light panel without film, corrects uneven light and
  vignetting of your setup.
- The orange mask of the **film base** is measured automatically on the unexposed film around the
  frames, or taken from your shot of blank film, and divided out.
- With the **roll levels**, black and white points are common to the whole roll, so every frame gets
  the same conversion and colours stay consistent; differences in exposure stay as they
  were, like in a RAW file.
- There are two **film profiles**, Generic C-41 and Kodak Gold 200 (both still estimates, not yet
  calibrated on a colour chart). Use the profile of the film you actually shot.
- The **rendering profile** *Neutro* is embedded in the DNG; *Standard* and *Vivido* will come in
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
<img src="docs/screenshots/panel-geometry-light.png" width="290" alt="Geometry panel in the light theme: automatic crop, straighten, inset, perspective and curvature, then crop by hand, copy and paste crop, angle, ruler, rotation and flip">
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

- In a **linear DNG** (the main format) all development settings stay editable in Lightroom.
- **16-bit TIFF** (ProPhoto RGB) and **JPEG** (sRGB or Adobe RGB, four quality levels), also
  as an extra JPEG next to the DNG, with an optional long side (2160 or 1080 px).
- An optional **film strip border** for JPEG files: a 35 mm strip for 3:2 and panoramic
  photos, a medium format border for the other shapes.
- File names from a pattern, and never overwritten without asking.

## Download and install

### Requirements

| Computer | What you need |
|---|---|
| Windows | A 64-bit PC with Windows 10 or 11 |
| Mac | A Mac with Apple Silicon (M1 or later) and macOS 15 or later. Macs with an Intel processor are not supported |

No Python or other program is needed.

### Which file to download

All the files are on the [Releases](https://github.com/Nebulus81/camera-oscura/releases) page.

| File | What it is | Instructions |
|---|---|---|
| `CameraOscura-<version>-Setup.exe` | Windows, installer | [Windows](#windows) |
| `CameraOscura-<version>-Portable.zip` | Windows, portable version: it runs without being installed, also from a USB drive | [Windows](#windows) |
| `CameraOscura-<version>-macOS-arm64.dmg` | Mac | [Mac](#mac) |

In the file names and in the commands below, `<version>` stands for the version you downloaded, for
example `0.2.0`.

### Screen size

With both side panels of the Library open the window needs at least about 1290 px of width
(1364 in Italian). On narrower screens the Library keeps one side panel open at a time
(opening one closes the other), while Develop keeps both; screens down to 1366 × 768 at 125%
scale are supported, and the Import, Export and Settings windows scroll.

## Windows

If you want to be sure that the file is the original one before opening it, first
[check the file](#check-the-file-on-windows).

### Install on Windows

With the installer:

1. Open `CameraOscura-<version>-Setup.exe`.
2. Windows shows one or two warnings, which are normal for programs without a paid signature:
   1. If a blue window says "Windows protected your PC", click **More info**, then **Run anyway**.
      It appears only sometimes, for files downloaded from the internet.
   2. When Windows asks "Do you want to allow this app from an unknown publisher to make changes
      to your device?", with **Publisher: Unknown**, click **Yes**. This window always appears,
      because the installer needs administrator rights; Windows may ask for an administrator
      password.
3. Follow the installer. It installs the program for all users in `C:\Program Files\Camera Oscura`,
   with a shortcut in the Start menu.

With the portable version:

1. Unzip `CameraOscura-<version>-Portable.zip` anywhere you like, also on a USB drive.

The portable version does not need administrator rights.

### First start on Windows

1. Open the app:
   - if you used the installer, open **Camera Oscura** from the Start menu;
   - if you use the portable version, open `Camera Oscura.exe` in the folder you unzipped.
2. With the portable version, the blue window "Windows protected your PC" may appear the first
   time. Click **More info**, then **Run anyway**.

The warnings appear because Camera Oscura is an independent open source project and its files are
not signed with a paid Windows code-signing certificate.

### Update on Windows

1. Quit Camera Oscura.
2. Install the new version:
   - with the installer, open the new `Setup.exe`: it replaces the previous version;
   - with the portable version, unzip the new file into a new folder and delete the old one.

Your rolls, edits and settings stay.

### Uninstall on Windows

1. Quit Camera Oscura.
2. Remove the program:
   - if you used the installer, open **Uninstall Camera Oscura** from the Start menu;
   - if you use the portable version, delete its folder.
3. If you want to remove everything, also delete the `%APPDATA%\CameraOscura` folder: it holds the
   settings and the catalog of both versions.

Your scans are never touched.

### Check the file on Windows

Each release has a `SHA256SUMS.txt` file and a signature (`.minisig`) for every file. The first
check tells you that the download is intact, the second that the file comes from the author.

1. Download `SHA256SUMS.txt` and the `.minisig` files into the same folder as the downloaded file.
2. Open PowerShell in that folder and calculate the SHA-256 value:

   ```powershell
   Get-FileHash .\CameraOscura-<version>-Setup.exe -Algorithm SHA256
   ```

3. Compare it with the value written for that file in `SHA256SUMS.txt`: they must be the same.
4. Install [minisign](https://jedisct1.github.io/minisign/) and check the signatures of the files
   you downloaded:

   ```powershell
   minisign -Vm CameraOscura-<version>-Setup.exe -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
   minisign -Vm CameraOscura-<version>-Portable.zip -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
   minisign -Vm SHA256SUMS.txt -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
   ```

5. "Signature and comment signature verified" means the file is genuine.

For version 0.1.0 use the [previous key](#public-key).

## Mac

The Mac version does the same things as the Windows one. Only the optional Rust calculation engine
is missing: calculations use Python.

If you want to be sure that the file is the original one before opening it, first
[check the file](#check-the-file-on-a-mac).

### Install on a Mac

1. Open the downloaded `.dmg` file.
2. Drag **Camera Oscura** onto **Applications**. Do this before opening the app: do not start it
   from the window of the `.dmg`.

### First start on a Mac

1. Open **Camera Oscura** from Applications. The first time macOS stops it with a warning that
   "Camera Oscura.app" was not opened, because Apple could not verify that it is free of malware.
2. Click **Done**, not **Move to Trash**.
3. Open **System Settings › Privacy & Security** and scroll down to the message about Camera Oscura.
4. Click **Open Anyway**, then confirm with your password.
   - The button stays there for about an hour after the warning.
   - If you do not see it, open the app once more.

From then on the app opens normally.

The warning appears because Camera Oscura is an independent open source project without the paid
Apple developer account needed to have its apps checked by Apple: it does not mean that something
was found in the file.

### Update on a Mac

1. Quit Camera Oscura.
2. Open the new `.dmg` file, drag **Camera Oscura** onto **Applications** and choose **Replace**.
3. Open **Camera Oscura** from Applications. The warning of the first start may come back for the
   new copy: if it does, repeat steps 2 to 4 of [First start on a Mac](#first-start-on-a-mac).

Your rolls, edits and settings stay.

### Uninstall on a Mac

1. Quit Camera Oscura.
2. Move it from Applications to the Trash.
3. If you want to remove everything, also delete the `.config/CameraOscura` folder inside your home
   folder: it holds the settings and the catalog. It is hidden: press ⌘⇧. in the Finder to see it.

Your scans are never touched.

### Check the file on a Mac

Each release has a `SHA256SUMS.txt` file and a signature (`.minisig`) for every file. The first
check tells you that the download is intact, the second that the file comes from the author.

1. Download `SHA256SUMS.txt` and the `.minisig` files into the same folder as the downloaded file.
2. Open Terminal in that folder and calculate the SHA-256 value:

   ```sh
   shasum -a 256 CameraOscura-<version>-macOS-arm64.dmg
   ```

3. Compare it with the value written for that file in `SHA256SUMS.txt`: they must be the same.
4. Install [minisign](https://jedisct1.github.io/minisign/) and check the signatures:

   ```sh
   minisign -Vm CameraOscura-<version>-macOS-arm64.dmg -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
   minisign -Vm SHA256SUMS.txt -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
   ```

5. "Signature and comment signature verified" means the file is genuine.

## Public key

The public key of the project, already written in the commands above, signs the files from
0.2.0-beta.1 on:

```
RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
```

The files of 0.1.0 were signed with the previous key. To check them, use this one in the commands:

```
RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9
```

## Run from the source code

Needs Python 3.11 or later. How to build the packages: `packaging/README.md`.

### Source code on Windows

1. Download the code and install the libraries:

   ```powershell
   git clone https://github.com/Nebulus81/camera-oscura.git
   cd camera-oscura
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install -e .[dev]
   ```

2. Start the app:

   ```powershell
   .venv\Scripts\python.exe -m camera_oscura.ui
   ```

3. To run the tests (those that need real scans are skipped when the scans are not there):

   ```powershell
   .venv\Scripts\python.exe -m pytest -m "not slow"
   ```

4. Optional: build the new Rust calculation engine (Settings › Advanced, off by default). It needs
   Rust and maturin; without it, Python is used.

   ```powershell
   .venv\Scripts\python.exe scripts\build_rust.py
   ```

### Source code on a Mac

1. Download the code and install the libraries:

   ```sh
   git clone https://github.com/Nebulus81/camera-oscura.git
   cd camera-oscura
   python3 -m venv .venv
   .venv/bin/python -m pip install -e ".[dev]"
   ```

2. Start the app:

   ```sh
   .venv/bin/python -m camera_oscura.ui
   ```

3. To run the tests (those that need real scans are skipped when the scans are not there):

   ```sh
   .venv/bin/python -m pytest -m "not slow"
   ```

## Alternatives

If you want more control over the conversion, look at **NegPy** and **FreeCCR**: they are
more technical open source tools for film negative conversion.

## License

- The program code is released under the **GNU GPL v3.0 or later** (`LICENSE`). Copyright © 2026 Marco Duranti.
- The design (theme colour tokens in `docs/design/`, app icon, film frame image) and the screenshots
  in `docs/screenshots` (photos by Marco Duranti) are under **CC BY-NC-ND 4.0**, see `LICENSE-DESIGN.md`.
- The fonts are under the SIL Open Font License 1.1. For the other libraries see
  `THIRD_PARTY_NOTICES.md`.

If you distribute a modified version, say clearly that it is modified and that it is not
the original Camera Oscura.

Kodak, Adobe, Lightroom and DNG are trademarks of their owners and are named only to
describe compatibility. Camera Oscura is not affiliated with, endorsed or sponsored by them.

Contributions, and especially film calibrations, are welcome: see `CONTRIBUTING.md`.
