"""packaging/build_mac.py (pacchetto per Mac): i controlli che fermano la build, provati ovunque con
risposte finte; il pacchetto vero si costruisce solo su un Mac."""

from __future__ import annotations

import importlib.util
import re
import sys
from importlib.metadata import PackageNotFoundError
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_mac", ROOT / "packaging" / "build_mac.py")
build_mac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_mac)


def _installed(**found):
    def version(name):
        if name not in found:
            raise PackageNotFoundError(name)
        return found[name]
    return version


def test_missing_or_different_library_stops_the_build():
    """ERRORE VOLUTO: libreria mancante, di un'altra versione, o senza versione fissata nell'elenco."""
    wanted = "# commento\nnumpy==2.5.4\nrawpy==0.28.0  # LibRaw\n\n"
    assert build_mac.wrong_versions(wanted, _installed(numpy="2.5.4", rawpy="0.28.0")) == []
    assert build_mac.wrong_versions(wanted, _installed(numpy="2.5.5")) == [
        "numpy: serve 2.5.4, trovata 2.5.5", "rawpy: serve 0.28.0, trovata manca"]
    assert len(build_mac.wrong_versions("numpy", _installed(numpy="2.5.4"))) == 1


def test_every_library_of_the_app_is_pinned():
    lines = [l.split("#")[0].strip() for l in build_mac.REQUIREMENTS.read_text(encoding="utf-8").splitlines()]
    pinned = {l.split("==")[0].lower() for l in lines if l}
    assert all(re.fullmatch(r"[\w-]+==[\w.]+", l) for l in lines if l)
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    block = re.search(r"^dependencies = \[(.*?)^\]", project, re.S | re.M).group(1)
    needed = {n.lower() for n in re.findall(r'^\s*"([A-Za-z][\w-]*)', block, re.M)}
    assert needed and needed <= pinned


@pytest.mark.parametrize("text, expected", [
    (" platform MACOS\n    minos 14.0\n      sdk 15.5\n", None),
    ("    minos 15.0\n", None),
    ("    minos 15.1\n", "15.1"),  # ERRORE VOLUTO: partirebbe solo su un macOS più recente
    ("    minos 26.0\n      sdk 26.0\n", "26.0"),
    ("cmd LC_VERSION_MIN_MACOSX\n  version 10.13\n      sdk 10.15\n", None),
    ("cmd LC_VERSION_MIN_MACOSX\n  version 15.2\n      sdk 15.2\n", "15.2"),
    ("cmd LC_BUILD_VERSION\n    minos 11.0\n   ntools 1\n     tool LD\n  version 1230.1\n", None),  # versione di ld
    ("", None),
])
def test_library_for_a_newer_macos_is_found(text, expected):
    assert build_mac.too_recent(text) == expected


def test_only_the_pyside_bindings_are_excused():
    """ERRORE VOLUTO: Qt, il programma e le altre librerie restano controllati."""
    inside = "/x/Camera Oscura.app/Contents/Frameworks/"
    for name in ("PySide6/QtCore.abi3.so", "PySide6/libpyside6.abi3.6.12.dylib", "shiboken6/Shiboken.abi3.so"):
        assert build_mac.BINDINGS.search(inside + name)
    for name in ("PySide6/Qt/lib/QtCore.framework/Versions/A/QtCore", "PySide6/Qt/plugins/platforms/libqcocoa.dylib",
                 "cv2/cv2.abi3.so", "libzstd.1.dylib"):
        assert not build_mac.BINDINGS.search(inside + name)


def test_gpl_ffmpeg_stops_the_build(tmp_path):
    """ERRORE VOLUTO: un OpenCV con FFmpeg GPL (come il 5.0) non entra nel pacchetto per sbaglio."""
    folder = tmp_path / "Contents" / "Frameworks" / "cv2"
    folder.mkdir(parents=True)
    (folder / "libavcodec.63.dylib").write_bytes(b"\0--prefix=/x --enable-shared\0")
    (folder / "libavif.16.dylib").write_bytes(b"non e' FFmpeg")
    assert build_mac.check_ffmpeg(tmp_path) == 1
    (folder / "libswscale.10.dylib").write_bytes(b"\0--prefix=/x --enable-gpl --enable-libx264\0")
    with pytest.raises(build_mac.BuildError, match="libswscale"):
        build_mac.check_ffmpeg(tmp_path)


def test_same_minimum_macos_everywhere():
    """Il minimo promesso è uno solo: controllo della build, pacchetto, prova di avvio e README."""
    major, _minor = build_mac.MINIMUM_MACOS
    workflow = (ROOT / ".github" / "workflows" / "build-mac.yml").read_text(encoding="utf-8")
    assert f"runs-on: macos-{major}\n" in workflow
    for name in ("README.md", "README.it.md"):
        assert f"macOS {major}" in (ROOT / name).read_text(encoding="utf-8")


def test_app_that_closes_at_once_stops_the_build(tmp_path, monkeypatch):
    """ERRORE VOLUTO: un programma che esce subito (una libreria che non si carica) non passa."""
    class Closed:
        def __init__(self, *_args, **_kwargs):
            pass

        def wait(self, _seconds):
            return 1

        def kill(self):
            pass

        def communicate(self):
            return "ImportError: libraw", None
    monkeypatch.setattr(build_mac.subprocess, "Popen", Closed)
    with pytest.raises(build_mac.BuildError, match="ImportError: libraw"):
        build_mac.check_start(tmp_path)


@pytest.mark.skipif(sys.platform == "darwin", reason="su un Mac la build parte davvero")
def test_refused_outside_the_mac():
    with pytest.raises(build_mac.BuildError, match="solo su un Mac"):
        build_mac.main()


def test_minimum_macos_is_the_same_in_the_recipe():
    recipe = (ROOT / "packaging" / "camera_oscura.spec").read_text(encoding="utf-8")
    assert '"LSMinimumSystemVersion": "{}.{}"'.format(*build_mac.MINIMUM_MACOS) in recipe


def test_workflow_is_manual_read_only_and_pinned():
    """Il flusso pubblico: solo a mano, sola lettura, nessun segreto, azioni fissate a un commit."""
    text = (ROOT / ".github" / "workflows" / "build-mac.yml").read_text(encoding="utf-8")
    assert "workflow_dispatch:" in text and not re.search(r"^\s*(push|pull_request|schedule)\w*:", text, re.M)
    assert re.search(r"^permissions:\n  contents: read\n", text, re.M) and "write" not in text
    assert "secrets." not in text and "github.token" not in text
    uses = re.findall(r"uses: (\S+)", text)
    assert uses and all(re.fullmatch(r"actions/[\w-]+@[0-9a-f]{40}", u) for u in uses)
