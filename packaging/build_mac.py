"""Costruisce il pacchetto per Mac: `Camera Oscura.app` dentro un .dmg da trascinare in Applicazioni.

Solo su un Mac con Apple Silicon, dalla radice del progetto (di solito lo lancia GitHub Actions,
.github/workflows/build-mac.yml):
    python -m pip install -r packaging/requirements-mac.txt
    python -m pip install --no-deps -e .
    python packaging/build_mac.py
Solo l'avvio di prova: python packaging/build_mac.py --start "/percorso/Camera Oscura.app"

Risultato in release/: CameraOscura-<versione>-macOS-arm64.dmg, non firmato da Apple. Si ferma
(BuildError) se una libreria manca o ha un'altra versione, se un file del pacchetto chiede un macOS
più recente di quello promesso, se la firma "ad hoc" non è valida o se l'app non parte.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "packaging" / "requirements-mac.txt"
APP = ROOT / "dist" / "Camera Oscura.app"
MINIMUM_MACOS = (15, 0)  # la stessa di LSMinimumSystemVersion in camera_oscura.spec e del secondo lavoro di build-mac.yml
# I collegamenti di PySide6 tra Qt e Python portano il numero del Mac su cui li hanno costruiti (26.0), non
# il macOS che serve (Qt chiede il 14.4): che partano su un macOS più vecchio lo prova il
# secondo lavoro di build-mac.yml
BINDINGS = re.compile(r"/(?:PySide6|shiboken6)/[^/]+\.abi3\.[^/]+$")
START_SECONDS = 20  # l'app deve restare aperta tanto, senza errori nel registro


class BuildError(Exception):
    pass


def wrong_versions(requirements: str, installed=version) -> list[str]:
    """Le librerie che mancano o non hanno la versione fissata (vuoto = tutto giusto)."""
    wrong = []
    for line in requirements.splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        name, _, wanted = line.partition("==")
        try:
            found = installed(name)
        except PackageNotFoundError:
            found = "manca"
        if found != wanted:
            wrong.append(f"{name}: serve {wanted or 'una versione fissata'}, trovata {found}")
    return wrong


def too_recent(build_info: str, limit: tuple[int, int] = MINIMUM_MACOS) -> str | None:
    """La versione minima di macOS scritta in un file (uscita di `vtool -show-build`), se è più alta
    di `limit`; None se va bene o se il file non la dice."""
    # "version" è il macOS minimo solo nei file vecchi; negli altri è la versione degli strumenti di Apple
    field = "version" if "LC_VERSION_MIN_MACOSX" in build_info else "minos"
    for major, minor in re.findall(rf"^\s*{field}\s+(\d+)\.(\d+)", build_info, re.M):
        if (int(major), int(minor)) > limit:
            return f"{major}.{minor}"
    return None


def run(*command, **options) -> str:
    done = subprocess.run([str(part) for part in command], capture_output=True, text=True, **options)
    if done.returncode != 0:
        raise BuildError(f"{command[0]} non è riuscito:\n{done.stdout[-3000:]}\n{done.stderr[-3000:]}")
    return done.stdout


def check_binaries(app: Path) -> int:
    """Ogni programma e libreria del pacchetto parte dal macOS promesso. Ritorna quanti sono."""
    files = [p for p in app.rglob("*") if p.is_file() and not p.is_symlink()
             and p.open("rb").read(4) in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")]
    bad = {str(p.relative_to(app)): found for p in files if not BINDINGS.search(p.as_posix())
           and (found := too_recent(run("vtool", "-arch", "arm64", "-show-build", p)))}
    if bad or not files:
        raise BuildError(f"File che chiedono un macOS più recente di {MINIMUM_MACOS}: {bad or 'nessun file trovato'}")
    return len(files)


def check_ffmpeg(app: Path) -> int:
    """L'FFmpeg dentro OpenCV è quello LGPL descritto in licenses/mac-libraries.txt. Ritorna quanti file."""
    files = [p for p in app.rglob("lib*.dylib") if p.name.startswith(("libav", "libsw")) and not p.is_symlink()
             and b"--prefix=" in p.read_bytes()]
    if bad := [p.name for p in files if b"--enable-gpl" in p.read_bytes() or b"--enable-nonfree" in p.read_bytes()]:
        raise BuildError(f"FFmpeg con parti GPL o non libere: {bad}. Aggiornare licenze e note, o cambiare OpenCV")
    return len(files)


def check_start(app: Path) -> None:
    """Avvio di prova come dal Finder (senza LANG), con preferenze e catalogo in una cartella vuota."""
    with tempfile.TemporaryDirectory() as folder:
        env = {k: v for k, v in os.environ.items() if k in ("HOME", "PATH", "TMPDIR", "USER")}
        env["XDG_CONFIG_HOME"] = folder
        data = Path(folder) / "CameraOscura"
        process = subprocess.Popen([str(app / "Contents" / "MacOS" / "Camera Oscura")], env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            code = process.wait(START_SECONDS)
        except subprocess.TimeoutExpired:
            code = None  # ancora aperta: è quello che deve fare
        process.kill()
        output = process.communicate()[0]
        log = data / "error.log"
        errors = log.read_text(encoding="utf-8") if log.exists() else ""
        if code is not None or errors.strip() or not (data / "catalog.sqlite").exists():
            raise BuildError(f"L'app non è partita bene (codice {code}):\n{output[-3000:]}\n{errors[-3000:]}")


def make_dmg(app: Path, target: Path) -> None:
    """L'app e il collegamento ad Applicazioni in un'immagine disco compressa."""
    with tempfile.TemporaryDirectory() as folder:
        run("ditto", app, Path(folder) / app.name)
        (Path(folder) / "Applications").symlink_to("/Applications")
        for attempt in range(5):  # hdiutil a volte risponde "Resource busy": si riprova
            try:
                run("hdiutil", "create", "-volname", "Camera Oscura", "-srcfolder", folder, "-fs", "HFS+",
                    "-format", "UDZO", "-ov", target)
                break
            except BuildError:
                if attempt == 4:
                    raise
                time.sleep(5)
    run("hdiutil", "verify", target)


def main() -> None:
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise BuildError("Il pacchetto per Mac si costruisce solo su un Mac con Apple Silicon")
    signed = [p for name in ("release", "dist", "build") for p in (ROOT / name).rglob("*.minisig")]
    if signed:
        raise BuildError(f"Ci sono pacchetti firmati, da spostare prima di ricostruire: {signed}")
    if wrong := wrong_versions(REQUIREMENTS.read_text(encoding="utf-8")):
        raise BuildError("Librerie diverse da requirements-mac.txt:\n" + "\n".join(wrong))
    from camera_oscura.version import display_version
    target = ROOT / "release" / f"CameraOscura-{display_version()}-macOS-arm64.dmg"
    for folder in ("build", "dist"):
        shutil.rmtree(ROOT / folder, ignore_errors=True)
    target.parent.mkdir(exist_ok=True)
    subprocess.run([sys.executable, "-m", "PyInstaller", str(ROOT / "packaging" / "camera_oscura.spec"), "--noconfirm",
                    "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build")], check=True, cwd=ROOT)
    print("programmi e librerie controllati:", check_binaries(APP))
    print("librerie FFmpeg, tutte LGPL:", check_ffmpeg(APP))
    run("codesign", "--verify", "--deep", "--strict", APP)
    check_start(APP)
    make_dmg(APP, target)
    print(run("shasum", "-a", "256", target.name, cwd=target.parent), end="")


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["--start"]:  # solo l'avvio di prova di un'app già costruita
            check_start(Path(sys.argv[2]))
        else:
            main()
    except (BuildError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Pacchetto per Mac NON costruito. {error}") from None
