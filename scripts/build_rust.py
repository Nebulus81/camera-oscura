"""Compila il motore in Rust (cartella rust/) e lo installa nel Python che esegue lo script.

Uso, dalla radice del progetto, dopo ogni modifica al codice Rust:
  .venv\\Scripts\\python.exe scripts\\build_rust.py
packaging\\build.ps1 lo chiama prima di PyInstaller. Serve Rust (rustup, toolchain MSVC) e
maturin (gruppo "build" di pyproject.toml). Alla fine controlla, in un processo nuovo, che il
modulo installato si carichi e abbia la versione dell'interfaccia che core/native.py si aspetta:
se no esce con un errore (una build di rilascio senza il motore Rust non deve uscire per sbaglio).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CRATE = ROOT / "rust"
WHEELS = ROOT / "build" / "rust"


def fail(text: str) -> None:
    print(f"build_rust: {text}", file=sys.stderr)
    raise SystemExit(1)


def personal_paths(data: bytes, folders: list[Path]) -> list[str]:
    """Le cartelle di questo PC (utente, Cargo, progetto) scritte dentro un file compilato, con
    barre di Windows o normali, senza badare alle maiuscole."""
    low = data.lower()
    found = []
    for folder in folders:
        for form in {str(folder), folder.as_posix()}:
            if form.lower().encode("utf-8") in low or form.lower().encode("utf-16-le") in low:
                found.append(form)
    return sorted(set(found))


def main() -> None:
    env = dict(os.environ)
    if shutil.which("cargo", path=env.get("PATH")) is None:  # terminale aperto prima di rustup
        env["PATH"] = str(Path.home() / ".cargo" / "bin") + os.pathsep + env.get("PATH", "")
        if shutil.which("cargo", path=env["PATH"]) is None:
            fail("cargo non trovato: installare Rust (rustup, toolchain stable MSVC)")
    shutil.rmtree(WHEELS, ignore_errors=True)
    # i messaggi di panic portano il percorso dei sorgenti: quelli dei crate stanno nella cartella
    # dell'utente (~\.cargo), quindi si riscrivono in percorsi neutri prima che finiscano nel file
    cargo_home = Path(env.get("CARGO_HOME") or Path.home() / ".cargo")
    # CARGO_ENCODED_RUSTFLAGS (separatore \x1f): con RUSTFLAGS uno spazio nel percorso
    # del progetto spezzerebbe l'opzione in due
    flags = env.pop("CARGO_ENCODED_RUSTFLAGS", "").split("\x1f") + env.pop("RUSTFLAGS", "").split()
    flags += [f"--remap-path-prefix={cargo_home}=cargo", f"--remap-path-prefix={ROOT}=camera_oscura"]
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(f for f in flags if f)
    if subprocess.run([sys.executable, "-m", "maturin", "build", "--release", "-m", str(CRATE / "Cargo.toml"),
                       "--out", str(WHEELS)], env=env).returncode != 0:
        fail("maturin non è riuscito (pip install maturin, oppure errore nel codice Rust)")
    wheels = sorted(WHEELS.glob("camera_oscura_rs-*.whl"))
    if len(wheels) != 1:
        fail(f"atteso un solo pacchetto in {WHEELS}, trovati {len(wheels)}")
    with zipfile.ZipFile(wheels[0]) as wheel:
        found = [f"{n}: {p}" for n in wheel.namelist() if n.endswith(".pyd")
                 for p in personal_paths(wheel.read(n), [Path.home(), cargo_home, ROOT])]
    if found:
        fail("il modulo compilato contiene percorsi di questo PC: " + "; ".join(found))
    if subprocess.run([sys.executable, "-m", "pip", "install", "--force-reinstall", "--no-deps", "--quiet",
                       str(wheels[0])]).returncode != 0:
        fail("installazione del modulo non riuscita")
    check = ("from camera_oscura.core import native; s = native.probe(); "
             "print(s.error or 'ok', s.interface); raise SystemExit(0 if s.available else 1)")
    result = subprocess.run([sys.executable, "-c", check], capture_output=True, text=True)
    if result.returncode != 0:
        fail(f"modulo installato ma non utilizzabile: {result.stdout.strip()} {result.stderr.strip()[-400:]}")
    print(f"build_rust: camera_oscura_rs installato, interfaccia {result.stdout.split()[-1]}")


if __name__ == "__main__":
    main()
