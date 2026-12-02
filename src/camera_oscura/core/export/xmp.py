"""Il pacchetto XMP del DNG: le impostazioni di sviluppo come metadati.

Cos'è
-----
XMP è un piccolo testo XML che Adobe usa per i metadati. Nel DNG sta nel tag 700.
Lightroom (e Camera Raw) ci leggono le "impostazioni di sviluppo" della foto nei
campi con il prefisso `crs:` (Camera Raw Settings): temperatura, tinta, esposizione...
Se il DNG ha già questi campi quando lo si importa, Lightroom parte da quei valori
invece che dai suoi, e restano modificabili come per un RAW.

Cosa scrive
-----------
Temperatura e tinta:
- cursori al valore di partenza (5002 K, +10) -> crs:WhiteBalance="As Shot", cioè
  "Come scattato": Lightroom ricava temperatura e tinta dal tag AsShotNeutral;
- altrimenti crs:WhiteBalance="Custom" con crs:Temperature (kelvin, intero) e
  crs:Tint (con il segno, es. "+10"), lo stesso numero del cursore.
Tutti gli altri cursori di sviluppo del registro (esposizione, contrasto, luci,
ombre, bianchi, neri, vividezza, saturazione), SEMPRE, anche a 0, così Lightroom non mette
valori suoi: campo e formato del numero sono dati del cursore nel registro
(`Parameter.xmp`, `Parameter.xmp_format`), quindi un cursore nuovo non tocca questo file.
Il numero è quello del cursore, arrotondato alla precisione del campo (interi; due decimali
per l'esposizione), come fa Lightroom.
Più due campi fissi: crs:HasSettings="True" (il file ha impostazioni) e
crs:ProcessVersion (la versione del "motore" di Lightroom: senza, Lightroom potrebbe
trattare il file con un motore vecchio).

Formati CONFERMATI in Lightroom Classic 15.6: è stato
salvato con Ctrl+S un nostro DNG e uno portato a mano a 6500 K / +10; Lightroom ha
scritto gli stessi nomi e lo stesso formato di questi campi (WhiteBalance="Custom",
Temperature="6500", Tint="+10", ProcessVersion="15.4", HasSettings="True"), senza
toccare AsShotNeutral né i pixel.

Anche crs:CameraProfile = il nome del profilo di resa incorporato nel DNG
(tag ProfileName), così Lightroom lo sceglie subito.

Anche la geometria (ritaglio "solo fotogramma" e raddrizzamento):
crs:CropTop, crs:CropLeft, crs:CropBottom, crs:CropRight, crs:CropAngle e crs:HasCrop,
dai valori di core/geometry/framing.py (che ne dichiara anche il formato). Rotazione e
Rifletti non sono qui: vanno nel tag Orientation del DNG.

Anche i campi fissi di resources/export_defaults.json (core/export/defaults.py):
crs:LuminanceSmoothing="0" e crs:ColorNoiseReduction="0", la riduzione rumore a 0 (senza,
Lightroom mette 25 sul colore come per ogni RAW). La nitidezza (crs:Sharpness) NON si
scrive: resta quella predefinita di Lightroom.

Anche i metadati del rullino (core/export/metadata.py: data, ISO, obiettivo,
coordinate, città, parole chiave e il nostro spazio camoscura:), con altri spazi di nomi
(NAMESPACES) e liste (rdf:Seq, rdf:Bag). Lo stesso pacchetto, senza i campi crs:, va nei
TIFF e nei JPEG (`metadata_xmp`).

Di proposito NON scriviamo crs:Version: è la versione di Camera Raw che ha scritto le
impostazioni (Lightroom mette la sua quando salva), non serve per leggerle.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from xml.sax.saxutils import escape, quoteattr

from camera_oscura.core import adjustments
from camera_oscura.core.adjustments import (
    XMP_BOOLEAN,
    XMP_INTEGER,
    XMP_REAL,
    XMP_SIGNED_2_DECIMALS,
    XMP_SIGNED_INTEGER,
)
from camera_oscura.core.export import metadata as metadata_module
from camera_oscura.core.export.defaults import builtin_export_defaults
from camera_oscura.core.export.metadata import CAMOSCURA_NAMESPACE, RollMetadata
from camera_oscura.core.geometry import framing as framing_module
from camera_oscura.core.geometry.framing import Framing
from camera_oscura.core.white_balance import DEFAULT_KELVIN, DEFAULT_TINT

CRS_NAMESPACE = "http://ns.adobe.com/camera-raw-settings/1.0/"
# Gli spazi di nomi ammessi, in ordine di dichiarazione (crs per primo: pacchetti di soli
# crs: identici a quelli senza metadati). Gli altri servono ai metadati del rullino.
NAMESPACES = {
    "crs": CRS_NAMESPACE,
    "tiff": "http://ns.adobe.com/tiff/1.0/",  # Make/Model della fotocamera a pellicola
    "exif": "http://ns.adobe.com/exif/1.0/",
    "exifEX": "http://cipa.jp/exif/1.0/",
    "aux": "http://ns.adobe.com/exif/1.0/aux/",
    "photoshop": "http://ns.adobe.com/photoshop/1.0/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "camoscura": CAMOSCURA_NAMESPACE,
}

# "Versione di elaborazione" 6, quella attuale di Lightroom Classic ("Versione 6
# (corrente)" nel pannello Calibrazione), scritta così da Lightroom stesso.
PROCESS_VERSION = "15.4"

# I campi con una regola propria (gli stessi del registro, core/adjustments/basic.py);
# tutti gli altri cursori sono scritti in modo generico da `slider_fields`.
XMP_TEMPERATURE = "crs:Temperature"
XMP_TINT = "crs:Tint"
XMP_WHITE_BALANCE = "crs:WhiteBalance"
XMP_CAMERA_PROFILE = "crs:CameraProfile"
WB_AS_SHOT = "As Shot"
WB_CUSTOM = "Custom"

# Spazio vuoto in fondo al pacchetto, come fanno i programmi Adobe: permette di
# riscrivere l'XMP senza spostare il resto del file. Non cambia nulla nei dati.
_PADDING_LINES = 20


def signed(value: int) -> str:
    """Un intero con il segno davanti se positivo, come Lightroom scrive la tinta: +10, -5, 0."""
    return f"+{value}" if value > 0 else str(value)


def _round_half_up(value: float, decimals: int = 0) -> float:
    """Arrotonda "a metà in su" (lontano dallo zero): 2,5 -> 3 e -2,5 -> -3. Il round()
    di Python arrotonda al pari (2,5 -> 2), che per un cursore sarebbe una sorpresa."""
    scale = 10.0**decimals
    return math.copysign(math.floor(abs(value) * scale + 0.5) / scale, value)


def format_value(value: float, xmp_format: str) -> str:
    """Il numero di un cursore come testo del suo campo XMP, nel formato di Lightroom."""
    if xmp_format == XMP_INTEGER:
        return str(int(_round_half_up(value)))
    if xmp_format == XMP_SIGNED_INTEGER:
        return signed(int(_round_half_up(value)))
    if xmp_format == XMP_SIGNED_2_DECIMALS:
        rounded = _round_half_up(value, 2)
        # A zero Lightroom scrive "0.00" (senza segno), anche per un -0,001
        return "0.00" if rounded == 0 else f"{rounded:+.2f}"
    if xmp_format == XMP_REAL:
        rounded = _round_half_up(value, 6)
        return "0.000000" if rounded == 0 else f"{rounded:.6f}"  # niente "-0.000000"
    if xmp_format == XMP_BOOLEAN:
        return "True" if value else "False"
    raise ValueError(f"Formato XMP sconosciuto: {xmp_format!r}")


def white_balance_fields(xmp_values: Mapping[str, float]) -> dict[str, str]:
    """I campi crs: di temperatura e tinta, dai valori XMP del motore
    (`Rendered.xmp` / `adjustments.xmp_values`). Gli altri campi si ignorano (li scrive
    `slider_fields`)."""
    kelvin = float(xmp_values[XMP_TEMPERATURE])
    tint = float(xmp_values[XMP_TINT])
    if kelvin == DEFAULT_KELVIN and tint == DEFAULT_TINT:
        # Alla partenza: "Come scattato". Lightroom lo ricava da AsShotNeutral.
        return {XMP_WHITE_BALANCE: WB_AS_SHOT}
    return {
        XMP_WHITE_BALANCE: WB_CUSTOM,
        XMP_TEMPERATURE: format_value(kelvin, adjustments.xmp_format(XMP_TEMPERATURE)),
        XMP_TINT: format_value(tint, adjustments.xmp_format(XMP_TINT)),
    }


def slider_fields(xmp_values: Mapping[str, float]) -> dict[str, str]:
    """I campi crs: di tutti gli altri cursori, nell'ordine ricevuto (quello del
    registro, lo stesso del pannello di Lightroom), con il formato dichiarato nel registro.
    Temperatura e tinta si saltano: hanno la regola "Come scattato" di `white_balance_fields`."""
    return {
        name: format_value(value, adjustments.xmp_format(name))
        for name, value in xmp_values.items()
        if name not in (XMP_TEMPERATURE, XMP_TINT)
    }


def framing_fields(framing: Framing) -> dict[str, str]:
    """I campi crs: del ritaglio e del raddrizzamento, con il formato dichiarato
    in core/geometry/framing.py."""
    return {name: format_value(value, framing_module.XMP_FIELDS[name])
            for name, value in framing.xmp_values().items()}


def development_xmp(xmp_values: Mapping[str, float], profile_name: str | None = None,
                    framing: Framing | None = None, metadata: RollMetadata | None = None) -> bytes:
    """Il pacchetto XMP dello sviluppo da mettere nel DNG: temperatura e tinta, tutti gli
    altri cursori di sviluppo presenti in `xmp_values`, il nome del profilo di resa
    incorporato se c'è, il ritaglio (`Rendered.framing`) se c'è e i metadati del rullino
    se ci sono."""
    fields = {"crs:HasSettings": "True", "crs:ProcessVersion": PROCESS_VERSION}
    fields.update(white_balance_fields(xmp_values))
    fields.update(slider_fields(xmp_values))
    # Campi fissi dai dati: riduzione rumore a 0, nessuna nitidezza nostra
    fields.update(builtin_export_defaults().dng_xmp)
    if profile_name is not None:
        fields[XMP_CAMERA_PROFILE] = profile_name
    if framing is not None:
        fields.update(framing_fields(framing))
    if metadata is None:
        return xmp_packet(fields)
    simple, lists = metadata_module.xmp_fields(metadata)
    return xmp_packet({**fields, **simple}, lists)


def metadata_xmp(metadata: RollMetadata) -> bytes:
    """Il pacchetto XMP dei soli metadati del rullino, per TIFF e JPEG (lo sviluppo è già
    nei pixel: nessun campo crs:)."""
    return xmp_packet(*metadata_module.xmp_fields(metadata))


def xmp_packet(fields: Mapping[str, str],
               lists: Mapping[str, tuple[str, Sequence[str]]] | None = None) -> bytes:
    """Un pacchetto XMP completo (UTF-8) con i campi dati, in ordine.

    I campi semplici sono attributi di un'unica rdf:Description, la forma che usano anche
    Lightroom e Camera Raw per i valori semplici; le liste (ISO, parole chiave)
    sono elementi figli con rdf:Seq o rdf:Bag. Prefissi ammessi: quelli di NAMESPACES (si
    dichiarano solo quelli usati, così un pacchetto di soli crs: è uguale a prima)."""
    lists = lists or {}
    used = set()
    for name in [*fields, *lists]:
        prefix, _, local = name.partition(":")
        if prefix not in NAMESPACES or not local.isalnum():
            raise ValueError(f"Campo XMP non valido: {name!r}")
        used.add(prefix)
    for name, (kind, _values) in lists.items():
        if kind not in ("Seq", "Bag"):
            raise ValueError(f"Lista XMP non valida: {name!r} {kind!r}")
    declarations = "".join(f'\n    xmlns:{p}="{uri}"' for p, uri in NAMESPACES.items() if p in used)
    attributes = "".join(f"\n   {name}={quoteattr(str(value))}" for name, value in fields.items())
    if lists:
        children = "".join(
            f"\n   <{name}>\n    <rdf:{kind}>"
            + "".join(f"\n     <rdf:li>{escape(str(v))}</rdf:li>" for v in values)
            + f"\n    </rdf:{kind}>\n   </{name}>"
            for name, (kind, values) in lists.items())
        description = f"{declarations}{attributes}>{children}\n  </rdf:Description>\n"
    else:
        description = f"{declarations}{attributes}/>\n"
    padding = "\n".join([" " * 99] * _PADDING_LINES)
    text = (
        # "﻿" è il segno di inizio richiesto dallo standard XMP
        '<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        f'  <rdf:Description rdf:about=""{description}'
        ' </rdf:RDF>\n'
        '</x:xmpmeta>\n'
        f'{padding}\n'
        '<?xpacket end="w"?>'
    )
    return text.encode("utf-8")
