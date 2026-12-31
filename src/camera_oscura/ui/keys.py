"""I tasti scritti nei testi, con i segni del sistema (nei menu ci pensa già Qt)."""

from __future__ import annotations

import re
import sys


def native_keys(text: str) -> str:
    """Sul Mac "Ctrl" è il tasto Cmd (Qt li scambia): "Ctrl+Maiusc+C" → "⇧⌘C", "Ctrl + rotellina" →
    "⌘ + rotellina"; Shift da solo → "⇧". Altrove il testo resta com'è."""
    if sys.platform != "darwin":
        return text
    text = re.sub(r"\bCtrl\+(?:Shift|Maiusc)\+", "⇧⌘", text)
    text = re.sub(r"\bCtrl\b\+?", "⌘", text)
    return re.sub(r"\b(?:Shift|Maiusc)\b\+?", "⇧", text)
