"""Numero di versione: una sola fonte (pyproject.toml), da cui version.py ricava la forma
mostrata (Informazioni, installer, nomi dei file, XMP) e i quattro numeri dei file Windows."""

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from camera_oscura import version as v

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("raw, shown, numbers", [
    ("0.1.0", "0.1.0", (0, 1, 0, 100)),
    ("0.2.0b1", "0.2.0-beta.1", (0, 2, 0, 1)),
    ("0.2.0b3", "0.2.0-beta.3", (0, 2, 0, 3)),
    ("0.2.0rc1", "0.2.0-rc.1", (0, 2, 0, 51)),
    ("0.2.0", "0.2.0", (0, 2, 0, 100)),
    ("0.2.1", "0.2.1", (0, 2, 1, 100)),
    ("10.20.30b49", "10.20.30-beta.49", (10, 20, 30, 49)),
])
def test_scheme(raw, shown, numbers):
    assert v.display_version(raw) == shown
    assert v.file_version(raw) == numbers


def test_finals_are_higher_than_their_betas_and_rcs():
    order = ["0.2.0b1", "0.2.0b2", "0.2.0b3", "0.2.0rc1", "0.2.0rc2", "0.2.0", "0.2.1b1", "0.2.1", "0.3.0b1"]
    numbers = [v.file_version(raw) for raw in order]
    assert numbers == sorted(numbers) and len(set(numbers)) == len(numbers)
    # la 0.1.0 pubblicata ha 0.1.0.0 nel file: più bassa di tutto quello che viene dopo
    assert (0, 1, 0, 0) < numbers[0]


@pytest.mark.parametrize("bad", [
    "", "0.2", "0.2.0.1", "0.2.0-beta.1", "0.2.0a1", "0.2.0b0", "0.2.0b50", "0.2.0rc0", "0.2.0rc50",
    "0.2.0.dev1", "0.2.0.post1", "v0.2.0", "0.2.0 ", "0.2.x", "0.2.0b", "1.2.3+local", "70000.0.0",
])
def test_malformed_version_gives_a_clear_error(bad):
    with pytest.raises(v.VersionError) as error:
        v.file_version(bad)
    assert repr(bad) in str(error.value)


def test_installed_version_is_the_one_in_pyproject():
    declared = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert v.installed_version() == declared == "0.2.0b1"
    assert v.app_version() == "0.2.0-beta.1"


def test_bad_installed_version_shows_a_question_mark_but_stops_the_export(monkeypatch):
    """Una versione fuori schema non fa cadere Informazioni; nei file esportati non si scrive."""
    from camera_oscura.core.export import metadata

    monkeypatch.setattr(v, "installed_version", lambda: "0.3.0a1")
    assert v.app_version() == "?"
    with pytest.raises(v.VersionError):
        metadata.display_version()


def _cli(*args):
    return subprocess.run([sys.executable, "-m", "camera_oscura.version", *args],
                          capture_output=True, text=True, encoding="utf-8")


def test_command_for_the_build():
    assert _cli("display").stdout.strip() == "0.2.0-beta.1"
    assert _cli("file").stdout.strip() == "0.2.0.1"


@pytest.mark.parametrize("args", [("display", "0.2.0-beta1"), ("file", "0.2"), ("nonsense",), ()])
def test_command_errors_stop_the_build_with_a_message(args):
    run = _cli(*args)
    assert run.returncode != 0 and run.stdout == ""
    assert run.stderr.strip() and "Traceback" not in run.stderr
