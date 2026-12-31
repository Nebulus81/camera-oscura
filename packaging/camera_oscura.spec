# PyInstaller: Camera Oscura in una cartella (onedir), senza console.
# Uso (dalla radice del progetto): .venv\Scripts\python.exe -m PyInstaller packaging\camera_oscura.spec
# oppure tutto insieme con packaging\build.ps1 (cartella, zip portatile, installer, SHA256SUMS).
# Sul Mac la stessa ricetta fa "Camera Oscura.app", con il solo motore Python: packaging/build_mac.py.
#
# Una cartella e non un solo .exe: avvio più rapido (niente estrazione a ogni avvio) e le
# librerie LGPL (Qt, LibRaw) restano file separati, sostituibili come chiede la LGPL.

import sys
import sysconfig
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

MAC = sys.platform == "darwin"
if not MAC:
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
    )

ROOT = Path(SPECPATH).parent
SITE = Path(sysconfig.get_path("purelib"))
sys.path.insert(0, str(ROOT / "src"))
from importlib.metadata import distributions  # noqa: E402

from camera_oscura.version import VersionError, display_version, file_version  # noqa: E402

# Versione da pyproject.toml tramite version.py: mostrata "0.2.0-beta.1", file 0.2.0.1
try:
    VERSION, NUMBERS = display_version(), file_version()
except VersionError as error:
    raise SystemExit(str(error)) from None

# Testi delle licenze: quelli del progetto nella radice dell'app (la pagina Informazioni li
# cerca lì), quelli delle librerie in licenses\
datas = collect_data_files("camera_oscura", excludes=["**/*.ts", "**/__pycache__/**"])
# Dei dati del pacchetto basta METADATA (la versione dell'app nei file esportati): copiare tutta
# la cartella .dist-info porterebbe anche direct_url.json, che in un'installazione "editable"
# contiene il percorso locale del progetto.
# Solo in site-packages: con src in testa al percorso, distribution() troverebbe la cartella
# camera_oscura.egg-info di "pip install -e", che non ha METADATA.
_dist = next(iter(distributions(name="camera-oscura", path=[str(SITE)])), None)
if _dist is None:
    raise SystemExit(f"Pacchetto camera-oscura non installato in {SITE}: pip install -e . --no-deps")
_metadata = next((f for f in _dist.files if f.name == "METADATA"), None)
if _metadata is None:
    raise SystemExit(f"METADATA mancante per camera-oscura in {SITE}: reinstallare il pacchetto")
datas += [(str(_metadata.locate()), _metadata.parent.name)]
datas += [(str(ROOT / name), ".") for name in ("LICENSE", "LICENSE-DESIGN.md", "THIRD_PARTY_NOTICES.md")]
datas += [(str(ROOT / "packaging" / "licenses" / "LGPL-3.0.txt"), "licenses")]
# crate del motore Rust: testi delle licenze raccolti da cargo metadata (da rifare se cambia Cargo.lock)
if not MAC:
    datas += [(str(ROOT / "packaging" / "licenses" / "rust-crates.txt"), "licenses/rust")]
else:  # FFmpeg e le altre librerie che solo i pacchetti per Mac di OpenCV e rawpy contengono
    datas += [(str(ROOT / "packaging" / "licenses" / "mac-libraries.txt"), "licenses")]
datas += [(str(Path(sysconfig.get_path("stdlib") if MAC else sys.base_prefix) / "LICENSE.txt"), "licenses/python")]
for package, files in {
    "numpy-*.dist-info/licenses": ["LICENSE.txt"],
    "pillow-*.dist-info/licenses": ["LICENSE"],
    "rawpy-*.dist-info/licenses": ["LICENSE", "LICENSE.LibRaw"],
    "tifffile-*.dist-info/licenses": ["LICENSE"],
    "cv2": ["LICENSE.txt", "LICENSE-3RD-PARTY.txt"],
}.items():
    folder = next(SITE.glob(package), None)
    if folder is None:
        raise SystemExit(f"Licenze non trovate per {package} in {SITE}: la libreria ha cambiato forma?")
    name = package.split("-")[0].split("/")[0]
    datas += [(str(folder / f), f"licenses/{name}") for f in files]

# Motore in Rust: deve esserci ed essere della versione dell'interfaccia attesa, se no
# la build si ferma (build.ps1 lo compila prima con scripts/build_rust.py). Sul Mac non c'è.
from camera_oscura.core import native  # noqa: E402

_rust = native.probe()
if not MAC and not _rust.available:
    raise SystemExit(f"Motore Rust non utilizzabile ({_rust.error}: {_rust.detail}): "
                     r"compilarlo con .venv\Scripts\python.exe scripts\build_rust.py")

a = Analysis(
    [str(ROOT / "packaging" / "launch.py")],
    pathex=[str(ROOT / "src")],
    datas=datas,
    hiddenimports=[] if MAC else [native.MODULE_NAME],
    excludes=[
        # moduli di Qt che l'app non usa (WebEngine da solo pesa centinaia di MB)
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
        "PySide6.QtWebChannel", "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtQml",
        "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtMultimedia", "PySide6.QtNetwork",
        "PySide6.Qt3DCore", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtOpenGL",
        "tkinter", "pytest", "PyInstaller", *([native.MODULE_NAME] if MAC else []),
    ],
    noarchive=False,
)
# FFmpeg di OpenCV serve solo per i video: l'app non lo usa (e così niente FFmpeg nel pacchetto)
a.binaries = [b for b in a.binaries if "opencv_videoio_ffmpeg" not in b[0]]

pyz = PYZ(a.pure)

version_info = None if MAC else VSVersionInfo(
    ffi=FixedFileInfo(filevers=NUMBERS, prodvers=NUMBERS),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("CompanyName", "Marco Duranti"),
            StringStruct("FileDescription", "Camera Oscura"),
            StringStruct("FileVersion", VERSION),
            StringStruct("InternalName", "Camera Oscura"),
            StringStruct("LegalCopyright", "© 2026 Marco Duranti · GPL-3.0-or-later"),
            StringStruct("OriginalFilename", "Camera Oscura.exe"),
            StringStruct("ProductName", "Camera Oscura"),
            StringStruct("ProductVersion", VERSION),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x0409, 1200])]),
    ],
)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Camera Oscura",
    icon=None if MAC else str(ROOT / "src" / "camera_oscura" / "resources" / "app_icon.ico"),
    version=version_info,
    console=False,
    upx=False,
    target_arch="arm64" if MAC else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Camera Oscura", upx=False)
if MAC:
    # Firma "ad hoc" di PyInstaller: gratuita e senza identità, su Apple Silicon serve per partire
    app = BUNDLE(
        coll,
        name="Camera Oscura.app",
        icon=str(ROOT / "packaging" / "app_icon.icns"),
        bundle_identifier="io.github.nebulus81.camera-oscura",
        version=VERSION,
        info_plist={
            "CFBundleName": "Camera Oscura",
            "CFBundleDisplayName": "Camera Oscura",
            "CFBundleVersion": ".".join(map(str, NUMBERS)),
            "CFBundleDevelopmentRegion": "en",
            "CFBundleLocalizations": ["en", "it"],  # le finestre del Mac (Apri, Salva) nella lingua giusta
            "LSMinimumSystemVersion": "15.0",  # la stessa di MINIMUM_MACOS in build_mac.py
            "LSApplicationCategoryType": "public.app-category.photography",
            "NSHumanReadableCopyright": "© 2026 Marco Duranti · GPL-3.0-or-later",
            "NSHighResolutionCapable": True,
        },
    )
