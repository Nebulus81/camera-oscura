"""La base comune degli errori dell'app: un codice (l'interfaccia lo traduce) e dove è successo."""

from __future__ import annotations


class CodedError(ValueError):
    """`code` è uno dei codici ERR_* del modulo che solleva l'errore, `detail` dice dove."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
