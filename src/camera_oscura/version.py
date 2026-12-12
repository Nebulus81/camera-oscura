"""Numero di versione dell'app.

Una sola fonte: `version` in pyproject.toml, letta dai metadati del pacchetto installato. Da lì
questo modulo ricava:
- la forma MOSTRATA (Informazioni, installer, nomi dei file, XMP): 0.2.0b1 → "0.2.0-beta.1",
  0.2.0rc1 → "0.2.0-rc.1", una finale resta com'è;
- i quattro numeri dei file Windows: beta n → n, rc n → 50 + n, finale → 100, così la finale è
  sempre più alta delle sue beta (la 0.1.0 pubblicata ha 0.1.0.0, più bassa di tutto).

Si accettano solo queste tre forme PEP 440 (n da 1 a 49): una versione diversa è un errore
chiaro, mai un numero inventato. Dalla riga di comando (lo usa packaging/build.ps1):
    python -m camera_oscura.version display   → 0.2.0-beta.1
    python -m camera_oscura.version file      → 0.2.0.1
    python -m camera_oscura.version file 0.2.0rc1   (una versione data invece di quella installata)
"""

import re
import sys
from importlib.metadata import PackageNotFoundError, metadata, version

APP_PACKAGE = "camera-oscura"

_PEP440 = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:(b|rc)(\d+))?")
_WINDOWS_MAX = 65535  # ogni numero della versione di un file Windows sta in 16 bit
_LABELS = {"b": ("beta", 0), "rc": ("rc", 50)}


class VersionError(ValueError):
    pass


def _parse(raw: str) -> tuple[int, int, int, str | None, int]:
    match = _PEP440.fullmatch(raw)
    if match is None:
        raise VersionError(f"Versione non valida: {raw!r}. Forme accettate in pyproject.toml: "
                           "1.2.3, 1.2.3b1 … 1.2.3b49, 1.2.3rc1 … 1.2.3rc49")
    major, minor, patch = (int(part) for part in match.group(1, 2, 3))
    kind, n = match.group(4), int(match.group(5) or 0)
    if kind is not None and not 1 <= n <= 49:
        raise VersionError(f"Versione non valida: {raw!r}. Il numero della beta o della rc va da 1 a 49")
    if max(major, minor, patch) > _WINDOWS_MAX:
        raise VersionError(f"Versione non valida: {raw!r}. Ogni numero al massimo {_WINDOWS_MAX}")
    return major, minor, patch, kind, n


def installed_version() -> str:
    """La versione di pyproject.toml, dai metadati del pacchetto (PackageNotFoundError se manca)."""
    return version(APP_PACKAGE)


def display_version(raw: str | None = None) -> str:
    major, minor, patch, kind, n = _parse(installed_version() if raw is None else raw)
    base = f"{major}.{minor}.{patch}"
    return base if kind is None else f"{base}-{_LABELS[kind][0]}.{n}"


def file_version(raw: str | None = None) -> tuple[int, int, int, int]:
    major, minor, patch, kind, n = _parse(installed_version() if raw is None else raw)
    return major, minor, patch, 100 if kind is None else _LABELS[kind][1] + n


def app_version() -> str:
    """Per l'interfaccia: la versione mostrata, "?" se il pacchetto non è installato o la sua
    versione è fuori schema (l'export invece si ferma con l'errore: mai una versione falsa nei file)."""
    try:
        return display_version()
    except (PackageNotFoundError, VersionError):
        return "?"


REPOSITORY_URL = "https://github.com/Nebulus81/camera-oscura"
# Pagina delle versioni pubblicate ("Check for updates"): fissa nel codice, mai da dati o file
RELEASES_URL = REPOSITORY_URL + "/releases"


def releases_url(url: str = RELEASES_URL) -> str | None:
    """L'indirizzo della pagina delle versioni, solo se è https e dentro il repository del
    progetto (lettere, cifre, "-", "_" e "/" dopo l'indirizzo del repository); altrimenti None
    (pulsante spento). L'app non si collega: apre solo il browser."""
    return url if re.fullmatch(re.escape(REPOSITORY_URL) + r"(/[A-Za-z0-9_-]+)+", url) else None


def project_url(label: str, entries: list[str] | None = None) -> str | None:
    """Un indirizzo di [project.urls] in pyproject.toml ("Homepage", "Issues"), dai metadati del
    pacchetto. Solo https: vuoto, mancante o con un altro schema → None (pulsante spento)."""
    if entries is None:
        try:
            entries = metadata(APP_PACKAGE).get_all("Project-URL") or []
        except PackageNotFoundError:
            return None
    for entry in entries:
        name, _, url = entry.partition(",")
        url = url.strip()
        if name.strip() == label and re.fullmatch(r"https://[^\s/]+\.[^\s/]+(/\S*)?", url):
            return url
    return None


def main(argv: list[str]) -> int:
    if len(argv) not in (1, 2) or argv[0] not in ("display", "file"):
        print("Uso: python -m camera_oscura.version display|file [versione]", file=sys.stderr)
        return 2
    raw = argv[1] if len(argv) == 2 else None
    try:
        text = display_version(raw) if argv[0] == "display" else ".".join(map(str, file_version(raw)))
    except VersionError as error:
        print(error, file=sys.stderr)
        return 1
    except PackageNotFoundError:
        print(f"Il pacchetto {APP_PACKAGE} non è installato nel .venv (pip install -e .)", file=sys.stderr)
        return 1
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
