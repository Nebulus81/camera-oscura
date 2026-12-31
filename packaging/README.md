# Building the release files

From the project folder, on Windows, with the virtual environment of the project:

```powershell
.venv\Scripts\python.exe -m pip install -e .[build]
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

The build also compiles the Rust engine in `rust\` (`scripts\build_rust.py`), so it needs the
Rust toolchain ([rustup](https://rustup.rs/)) and, on Windows, the Visual Studio C++ build tools.
It stops before touching anything if `release\`, `dist\` or `build\` contain signed files
(`.minisig`): move them out of the project first.

`build.ps1` makes, in `release\`:

- `CameraOscura-<version>-Setup.exe` — the installer (needs [Inno Setup 6](https://jrsoftware.org/isinfo.php));
  it always asks for administrator rights and installs for all users in `C:\Program Files\Camera Oscura`;
- `CameraOscura-<version>-Portable.zip` — the portable version;
- `SHA256SUMS.txt` — the SHA256 of both files.

The program itself is built by PyInstaller from `camera_oscura.spec` as a folder
(`dist\Camera Oscura\`), not as a single exe: it starts faster and the LGPL libraries stay
replaceable files.

The release files are not signed with a paid Windows certificate; they are signed with minisign,
and how to check them is explained in the main README.

## Mac

The Mac app needs a Mac with Apple Silicon. Without one, start the workflow by hand on GitHub: Actions ›
Build Mac package › Run workflow. It runs the tests, builds `CameraOscura-<version>-macOS-arm64.dmg`, starts the app
from the `.dmg` on the oldest macOS supported and keeps the file for 5 days as an artifact of the run.

On a Mac, from the project folder, with Python 3.14:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r packaging/requirements-mac.txt
.venv/bin/python -m pip install --no-deps --no-build-isolation -e .
.venv/bin/python packaging/build_mac.py
```

`build_mac.py` stops if a library needs a newer macOS than the one declared (`MINIMUM_MACOS`), if the FFmpeg
inside OpenCV has GPL parts, or if the app does not start. The app has only an *ad hoc* signature, which
Apple Silicon needs to run it: it is not signed or notarized by Apple. The libraries that only the Mac app
contains, with licenses and source addresses, are in `packaging/licenses/mac-libraries.txt`: update that file
when the version of Python, OpenCV or rawpy changes.
