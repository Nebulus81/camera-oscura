"""Errori del catalogo e delle anteprime (codici che l'interfaccia traduce)."""

from camera_oscura.core.errors import CodedError

ERR_INVALID_CATALOG = "invalid_catalog"  # non è un catalogo di Camera Oscura (o è rovinato)
ERR_UNSUPPORTED_VERSION = "unsupported_version"  # catalogo creato da un'app più recente
ERR_NOT_FOUND = "not_found"  # rullino o fotogramma che il catalogo non ha
ERR_MISSING_ORIGINAL = "missing_original"  # la scansione non è più dove era
ERR_INVALID_VALUE = "invalid_value"
ERR_BACKUP_FAILED = "backup_failed"  # la copia di sicurezza del rullino non si è scritta: nulla cambia


class CatalogError(CodedError):
    """`code` è uno dei codici ERR_*, `detail` dice dove."""
