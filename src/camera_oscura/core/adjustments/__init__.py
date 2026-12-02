"""Le regolazioni come moduli registrati: l'interfaccia genera i cursori da questo elenco.

Uso tipico:

    from camera_oscura.core import adjustments

    for module in adjustments.modules(adjustments.PANEL_BASIC):
        for parameter in module.parameters:
            ...  # l'interfaccia disegna un cursore

    result = adjustments.apply(positive, {"exposure": 0.5, "contrast": 20})
    fields = adjustments.xmp_values({"exposure": 0.5})  # {"crs:Exposure2012": 0.5, ...}

`positive` è il positivo lineare in ProPhoto RGB (dopo inversione e
matrice colore). L'originale non viene mai modificato.

Per produrre un file (DNG, JPEG...) non si chiama apply direttamente ma
core/render.py, che sa quali fasi vanno nei pixel e quali nei metadati.
"""

from camera_oscura.core.adjustments import basic, channel_balance, grain
from camera_oscura.core.adjustments.registry import (
    ERR_DUPLICATE_ID,
    ERR_INVALID_RULE,
    ERR_INVALID_VALUE,
    ERR_STAGE_ORDER,
    ERR_UNKNOWN_PARAMETER,
    PANEL_BASIC,
    PANEL_CHANNEL_BALANCE,
    PANEL_EFFECTS,
    PANEL_LABELS,
    REGISTRY,
    STAGE_CONVERSION,
    STAGE_DEVELOPMENT,
    STAGES,
    XMP_BOOLEAN,
    XMP_FORMATS,
    XMP_INTEGER,
    XMP_REAL,
    XMP_SIGNED_2_DECIMALS,
    XMP_SIGNED_INTEGER,
    AdjustmentError,
    Module,
    Parameter,
    Registry,
)

# Registrazione dei moduli inclusi nell'app. Un modulo nuovo = una riga qui.
REGISTRY.register(channel_balance.MODULE)
for _module in basic.MODULES:
    REGISTRY.register(_module)
REGISTRY.register(grain.MODULE)

# Scorciatoie verso il registro dell'app
modules = REGISTRY.modules
parameter = REGISTRY.parameter
defaults = REGISTRY.defaults
check = REGISTRY.check
apply = REGISTRY.apply
xmp_values = REGISTRY.xmp_values
xmp_format = REGISTRY.xmp_format

__all__ = [
    "ERR_DUPLICATE_ID",
    "ERR_INVALID_RULE",
    "ERR_INVALID_VALUE",
    "ERR_STAGE_ORDER",
    "ERR_UNKNOWN_PARAMETER",
    "PANEL_BASIC",
    "PANEL_CHANNEL_BALANCE",
    "PANEL_EFFECTS",
    "PANEL_LABELS",
    "REGISTRY",
    "STAGES",
    "STAGE_CONVERSION",
    "STAGE_DEVELOPMENT",
    "XMP_BOOLEAN",
    "XMP_FORMATS",
    "XMP_INTEGER",
    "XMP_REAL",
    "XMP_SIGNED_2_DECIMALS",
    "XMP_SIGNED_INTEGER",
    "AdjustmentError",
    "Module",
    "Parameter",
    "Registry",
    "apply",
    "check",
    "defaults",
    "modules",
    "parameter",
    "xmp_format",
    "xmp_values",
]
