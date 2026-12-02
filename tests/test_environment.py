"""Test di verifica dell'ambiente: controlla che le librerie siano installate
e che rawpy riesca ad aprire il file RAW di prova.

Non è ancora un test del motore: serve solo a sapere che "gli attrezzi funzionano".
"""

from pathlib import Path

import pytest

# Il file di prova personale (escluso da Git: se manca, il test viene saltato)
TEST_RAW = Path(__file__).parent.parent / "test_data" / "sample_negative.RAF"


def test_libraries_import():
    """Tutte le librerie principali si caricano senza errori."""
    import numpy
    import PIL
    import PySide6
    import rawpy
    import tifffile

    import camera_oscura.core  # il nostro pacchetto è installato

    assert numpy and PIL and PySide6 and rawpy and tifffile


@pytest.mark.skipif(not TEST_RAW.exists(), reason="file di prova non presente")
def test_raw_file_opens():
    """rawpy legge il RAF di prova e ne ricava le dimensioni del sensore."""
    import rawpy

    with rawpy.imread(str(TEST_RAW)) as raw:
        height, width = raw.raw_image_visible.shape
        print(f"\nRAF: {width} x {height} pixel, colori: {raw.color_desc.decode()}")
        assert width > 1000 and height > 1000
