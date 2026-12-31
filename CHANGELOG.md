# Changelog

All notable changes to Camera Oscura are listed here.
Versions follow the form `MAJOR.MINOR.PATCH`, with pre-releases shown as `-beta.N` or `-rc.N`.

## 0.2.0 Rivelatore

The first stable release after 0.1.0: it includes everything listed under the three betas below.
"Rivelatore" is Italian for the developer, the bath that makes the picture appear on the film.

### Added
- Camera Oscura for Mac: a `.dmg` for Macs with Apple Silicon and macOS 15 or later. It does the same
  things as the Windows version, without the optional Rust engine. It is not signed by Apple, so the
  first time it is opened from System Settings: the README explains how.

### Changed
- Export: the messages about file names that cannot be used are the same on Windows and Mac.

### Fixed
- In some rolls with more than one scanning session, frames came out green or almost black: the film
  base measured for their session was wrong, but they still used the roll levels of the other sessions.
  Now each frame of that session uses its own levels, a warning says so, and "Roll levels" is shown as
  off in Develop.
- When the frame was not found and the black film holder shows around it, a frame using its own levels
  had a strong blue cast, and its DNG could show blotches and bands of colour in Lightroom. Colours and
  DNG range now come from the central part of the scan. If the holder reaches that part too, crop by
  hand and re-measure the roll.
- Rolls already imported get both corrections only when you re-measure them.

## 0.2.0-beta.3

### Added
- Develop: crop by hand (Geometry › Manual, or R). You see the whole scan with a frame you can
  move, resize and turn with the mouse or the keyboard, with a choice of proportions (Original,
  3:2, 1:1, 4:5, 16:9, Free) and a swap button. Enter confirms, Esc cancels.
- Lines to compose the photo while cropping: thirds, grid, diagonals, triangles, golden ratio and
  golden spiral. Choose them from the menu in the crop bar or press O; Shift+O turns the triangles
  and the spiral. Settings › Develop chooses which ones are in the menu.
- Ruler: draw a line along a horizon or a wall and the photo straightens.
- "Copy crop" and "Paste crop", in the Geometry panel, put the same crop on this frame, on the selected
  frames or on the whole roll; Ctrl+Shift+C and Ctrl+Shift+V do it without opening the crop. Each
  photo keeps its own rotation and flip. While cropping, Ctrl+click and Shift+click on the filmstrip
  choose the frames to paste on without leaving the photo. Scans with other proportions are
  skipped and listed; one Ctrl+Z, from any of those photos, undoes the whole paste.
- Library: after a roll is measured, the app compares the colour of the film base of its frames. When
  two different films seem to be in the same roll, a notice offers "Split the roll…": it shows the two
  groups, lets you move frames between them, then makes two rolls and measures them again. Edits,
  picks and crops stay. "Ignore" hides the notice for that roll. Rolls imported before this version are
  checked the next time you re-measure them. Films with a very similar base may not be recognised.
- Library: when the scans of a roll have been moved or their folder renamed, a notice above the contact
  sheet offers "Find the folder…". The app looks for them, flat field and film base file included, in the
  folder you choose and its subfolders, and links them again; picks and edits stay. For rolls imported from
  this version on, it also compares the file size, because cameras use the same names again.
  If the roll was re-measured while the scans were away, it is measured again by itself.
- Library: rotate and flip all the selected frames, with the buttons under Pick / Reject / Unflag, the
  right-click menu, or Ctrl+[ and Ctrl+]. The right-click menu of the Develop filmstrip has them too.
- "Show in Folder", in the right-click menu of a frame or a roll.
- Library: a button next to the filters hides the rejected frames, with any filter.
- "Back to automatic", in the Geometry panel, removes your crop. In the DNG the crop is still
  a setting you can change in Lightroom.

### Changed
- With both side panels of the Library open, the window needs a little more width: at least about
  1290 px (1364 in Italian).
- Cropping by hand does not change the colours. Only when the app did not find the frame, your
  crop is used for the colours the next time you re-measure the roll; the app tells you when.
- With your own crop, Auto crop, Straighten and Inset are shown as off, and the warnings about
  the automatic crop go away.
- When a frame or a roll has more than one warning, they are shown as a list with bullets.
- The "remove more than usual" crop warning no longer appears on many crops that are right.

### Fixed
- Re-measuring a roll with missing scans no longer removes their thumbnails; with no scan left in its
  place, the roll is not measured and keeps what it has.
- Rotating a photo back and forth while its thumbnail was being made could leave a wrong thumbnail.
- On a flipped photo, Rotate Left and Rotate Right turned it the wrong way.
- Check boxes that are off because they do not apply no longer look the same as active ones.
- In Develop, buttons and labels no longer overlap while a section of the panel opens or closes.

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
