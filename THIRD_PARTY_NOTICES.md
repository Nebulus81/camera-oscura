# Third-party notices

Camera Oscura is free software under the GNU General Public License v3.0 or later
(see `LICENSE`). The Windows installer, the portable zip and the Mac app also contain the
software listed below, each under its own license. Their full license texts are in the
`licenses` folder inside the program: `_internal\licenses` on Windows,
`Camera Oscura.app/Contents/Resources/licenses` on the Mac (right-click the app › Show
Package Contents). In this repository they come from `packaging/licenses` and from the
packages themselves.

Nothing in this list is modified by Camera Oscura. Versions are those of release 0.2.0.

| Component | Version | License | Source |
|---|---|---|---|
| Python (interpreter and standard library) | 3.14 | PSF License 2.0 | https://www.python.org |
| Qt (through PySide6 and Shiboken6), including the Qt translations (`qtbase_*.qm`) | 6.12 | LGPL-3.0 | https://download.qt.io/official_releases/qt/ · https://code.qt.io/cgit/pyside/pyside-setup.git/ |
| LibRaw (through rawpy) | 0.22.2 | LGPL-2.1 or CDDL-1.0 (used under LGPL-2.1) | https://www.libraw.org |
| rawpy | 0.28 | MIT | https://github.com/letmaik/rawpy |
| NumPy (with OpenBLAS and the GCC runtime libraries it bundles) | 2.5 | BSD-3-Clause; bundled libraries as listed in NumPy's license file | https://numpy.org |
| tifffile | 2026.11 | BSD-3-Clause | https://github.com/cgohlke/tifffile |
| Pillow (with libjpeg-turbo, zlib, libpng, libtiff, Little CMS, FreeType and the other libraries it bundles) | 13.0 | MIT-CMU (HPND); bundled libraries as listed in Pillow's license file | https://python-pillow.org |
| OpenCV, headless build (with the libraries it bundles) | 5.0 (Windows), 5.1 (Mac) | Apache-2.0; bundled libraries as listed in OpenCV's `LICENSE-3RD-PARTY.txt` | https://opencv.org |
| FFmpeg (inside OpenCV, Mac app only; on Windows OpenCV's FFmpeg module is left out) | 9.0.2 | LGPL-2.1-or-later (built without GPL parts) | https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz |
| The libraries FFmpeg uses (OpenSSL, dav1d, libvpx, liblzma, libX11 and others), JasPer inside rawpy, OpenSSL and Zstandard used by Python (Mac app only) | — | Apache-2.0, BSD, MIT, 0BSD, JasPer 2.0; list with versions, source addresses and texts in `packaging/licenses/mac-libraries.txt` | see that file |
| Fraunces, IBM Plex Sans, IBM Plex Mono, Archivo, Chakra Petch, Michroma, Oxanium, Saira (fonts) | — | SIL Open Font License 1.1 (texts next to the fonts, `resources/fonts/OFL-*.txt`) | Google Fonts / the type foundries |
| PyO3 (Windows only, like the other Rust parts below: the bridge between Python and the Rust engine) | 0.30 | MIT OR Apache-2.0 | https://github.com/PyO3/pyo3 |
| rust-numpy (the `numpy` crate: NumPy arrays in the Rust engine) | 0.30 | BSD-2-Clause | https://github.com/PyO3/rust-numpy |
| rayon (parallel work in the Rust engine) | 1.12 | MIT OR Apache-2.0 | https://github.com/rayon-rs/rayon |
| num_cpus (number of processor cores) | 1.17 | MIT OR Apache-2.0 | https://github.com/seanmonstar/num_cpus |
| The other Rust crates these depend on (ndarray, crossbeam, libc and others; full list with versions in `licenses\rust\rust-crates.txt` of the installed program) | — | MIT OR Apache-2.0 (unicode-ident also Unicode-3.0) | https://crates.io |
| PyInstaller bootloader (starts the program) | 6.22 | GPL-2.0-or-later with the PyInstaller bootloader exception | https://pyinstaller.org |
| Inno Setup (the Windows installer program) | 6 | Inno Setup License | https://jrsoftware.org/isinfo.php |

## LGPL libraries

Qt and LibRaw, and FFmpeg in the Mac app, are under the GNU Lesser General Public License
(texts in `licenses`). They are separate files (DLLs on Windows, `.dylib` files and
frameworks on the Mac) inside the program: you can replace them with your own compatible
build. After changing a file inside the Mac app, sign it again on your Mac with
`codesign --force --deep --sign - "Camera Oscura.app"`. Their source
code is available from the addresses above; on request (an issue at
https://github.com/Nebulus81/camera-oscura/issues), the author of Camera Oscura will also
provide the exact source of the versions shipped.

## Trademarks

Kodak, Adobe, Lightroom and DNG are trademarks of their owners. They are named only
to describe compatibility (for example "DNG files that open in Lightroom").
Camera Oscura is an independent project, not affiliated with, endorsed or sponsored
by Kodak, Adobe or any other company named here.
