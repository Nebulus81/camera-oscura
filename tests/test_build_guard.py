"""packaging/build.ps1 non cancella mai pacchetti firmati: con un .minisig in release\\,
dist\\ o build\\ si ferma PRIMA di toccare qualunque file. Si lancia una COPIA dello script in un
progetto finto (cartella temporanea): il progetto vero e i suoi pacchetti non si toccano."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MESSAGE = "Ci sono pacchetti firmati in release\\: spostali fuori dal progetto prima di ricostruire"

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="build.ps1 è uno script di Windows PowerShell")


def _fake_project(tmp_path: Path, signed_in: str | None) -> list[Path]:
    (tmp_path / "packaging").mkdir()
    shutil.copy2(ROOT / "packaging" / "build.ps1", tmp_path / "packaging" / "build.ps1")
    files = []
    for folder in ("release", "dist", "build"):
        (tmp_path / folder / "sotto").mkdir(parents=True)
        for name in ("CameraOscura-0.1.0-Setup.exe", "sotto/SHA256SUMS.txt"):
            path = tmp_path / folder / name
            path.write_bytes(b"pacchetto")
            files.append(path)
    if signed_in is not None:
        signature = tmp_path / signed_in / "sotto" / "CameraOscura-0.1.0-Setup.exe.minisig"
        signature.write_text("firma", encoding="utf-8")
        files.append(signature)
    return files


def _run(tmp_path: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                           str(tmp_path / "packaging" / "build.ps1")], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)


@pytest.mark.parametrize("folder", ["release", "dist", "build"])
def test_signed_package_stops_the_build_before_deleting(tmp_path, folder):
    files = _fake_project(tmp_path, folder)
    result = _run(tmp_path)
    assert result.returncode != 0
    assert MESSAGE in result.stdout + result.stderr
    assert all(f.is_file() and f.read_bytes() for f in files)  # nessun file cancellato o svuotato


def test_without_signatures_the_build_goes_on(tmp_path):
    """Senza .minisig si supera il controllo e si arriva al passo dopo: la versione, che nel
    progetto finto non si legge (manca il .venv), quindi l'errore è quello della versione."""
    _fake_project(tmp_path, None)
    result = _run(tmp_path)
    output = result.stdout + result.stderr
    assert MESSAGE not in output
    # python.exe del .venv non trovato (PowerShell accorcia i percorsi lunghi: si guarda il tipo d'errore)
    assert "CommandNotFoundException" in output or "Versione non valida" in output
