# Changelog

All notable changes to Camera Oscura are listed here.
Versions follow the form `MAJOR.MINOR.PATCH`, with pre-releases shown as `-beta.N` or `-rc.N`.

## 0.2.0-beta.2

### Changed
- The Rust engine (Settings › Advanced, still off by default) now does most of the work on the
  pixels: conversion, development, grain, measuring a roll, and preparing the data of DNG, TIFF
  and JPEG files. Before, it only resized images. The results are identical to the Python engine,
  byte for byte, on the one PC it was checked on (see the known limits in the release notes).
  Python stays the usual engine, and you can go back to it at any time.
- Importing and re-measuring a roll read the next scan while the current one is being worked on,
  with either engine. This keeps at most one more scan in memory.
- In Develop, when you move to another frame or grab a slider, work on frames you are no longer
  waiting for stops sooner.

### Fixed
- `error.log` no longer fills with "Windows fatal exception: code 0x8001010d" blocks when a
  screen reader or a similar program reads the windows. Windows had already handled them; when
  the app closes normally, one line with their number is left instead. Real crashes are still
  recorded in full.

## 0.2.0-beta.1

### Added
- Library: remove one or more frames from the catalog (right-click, Delete on the contact sheet,
  File menu, or the Develop filmstrip). The other frames, their picks and the roll levels stay as
  they are; removing the last frame removes the roll. Your scans are never touched.
- "Re-measure the roll" is always available (button in the Library bar, right-click on a roll,
  File menu), for example after removing frames that were imported by mistake.
- While a roll is being measured, its progress appears in a small box at the bottom of the
  contact sheet; "Roll ready" shows there for a moment, then the box goes away. The last strip
  can still be scrolled above the box.
- The Import window says that one roll is one film, developed together and scanned with the same
  light.
- Safer automatic crop: when the frame found has proportions far from every real film format
  (35 mm, half frame, 6×4.5, 6×6, 6×7, 4×5, 6×9, 6×12, XPan, 6×17, horizontal or vertical) or
  would leave too much of the visible film out, the crop is not applied. The whole scan is used,
  without automatic straightening, and a warning explains why. Real panoramic frames are kept.
- When the first crop is rejected, a second attempt looks for the whole frame up to the film
  border, stepping over uniform areas of the picture (sky, sea, a blurred table) that look like
  film base. If it passes the same check the crop is applied with a warning asking you to check
  it, since it may leave a little of the picture out.
- Develop, Geometry: a short note under Flip reminds you to use it when the edge text of the film
  reads backwards (a scan taken from the emulsion side).
- Develop, Basic: short grey lines separate white balance, tone and presence, as in Lightroom.
- About: "Project page" and "Report a problem" open the project's pages in the browser.
- The built-in film border follows the photo's proportions: a 35 mm strip with whole sprocket
  holes for 3:2 and XPan photos (never stretched), and a medium format border without holes
  (120 style) for square, 6×4.5, 6×7, 6×17 and other shapes. Your own border stays as it is,
  with a visible note in the Export window when some photos have a different shape.
- About: "Check for updates" opens the releases page in the browser; Camera Oscura itself never
  connects to the internet. If the browser cannot be opened, the three links of About show the
  address to copy.
- Settings › Advanced: a new calculation engine written in Rust, still being built. For now it is
  used only to resize images, with results identical to the Python engine, which stays the usual
  one. You can turn it on there; the change applies at the next start, and if the Rust engine
  cannot be used Camera Oscura goes back to Python on its own.
- Only one Camera Oscura per Windows user: starting it again shows a message and brings the open
  window to the front. The installer and the uninstaller warn while the app is open.

### Fixed
- Delete on the contact sheet no longer removes the whole roll.
- The folder field in the Import window no longer squeezes its two lines together.
- The "Size" label next to the thumbnail slider no longer disappears in a narrow window
  (in Italian it is now "Miniature").
- After clicking a button that turns itself off, the orange keyboard ring no longer appears on
  the next control.
- Without saved window preferences, the window opens centred at its real minimum width.
- The window fits small screens (for example 1366 × 768 at 125%): side panels that do not fit
  close one at a time, and the Import, Export and Settings windows scroll.
- The window never grows past the screen when a side panel opens (a long scan file name in the
  Library's frame panel could push it off screen), and it comes back when the panel closes.
- A side panel edge no longer stays attached to the mouse after Alt+Tab during a drag.
- Thumbnails left to update when the app was closed are updated at the next start, even without
  opening Develop; thumbnails that are up to date are not redone.
- Several warnings about the film base colour of a frame are shown as one warning with a
  bulleted list of reasons.
- The "settings cannot be read" note in Develop, and the export summary, no longer show internal
  codes.
- With a filter on, the Develop filmstrip stays centred on the current frame.

### Changed
- Frame warnings are shorter and in plain words, in English and Italian. A warning without its
  own text now shows a generic message instead of an internal code.
- The Export window, Settings and the start of the app are faster, and the preview follows the
  sliders more quickly.
- Drop-down arrows and the filmstrip bar follow the theme colours; switching theme is quicker.
- With both side panels of the Library open the window needs at least about 1246 px of width
  (1320 in Italian), a little more than in 0.1.0, so that the "Size" label always fits.
- The version is shown as `0.2.0-beta.1` in About, in the installer and in the names of the
  release files. Windows file versions now rise from beta to release candidate to final release,
  so a final release always counts as newer than its betas.
- Installing over an earlier version now removes the program files that the new version no
  longer ships. Your preferences and catalog are not touched.
- Rolls imported with an earlier version ask for "Re-measure the roll" when opened in Develop,
  because the frame detection now checks the crop. Picks, rotations and settings are kept.

## 0.1.0

First public release.
