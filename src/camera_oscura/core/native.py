"""Scelta tra il motore in Python e quello in Rust. Niente Qt: l'interfaccia passa la
preferenza e una funzione per il registro, il resto del motore chiama `run`.

Regole:
- la versione Python di ogni funzione resta SEMPRE e ogni chiamata ricade su di lei;
- una funzione usa Rust solo se: il motore scelto è Rust, il modulo `camera_oscura_rs` si carica
  e ha la versione dell'interfaccia attesa, la funzione è in `RUST_FUNCTIONS` (accesa solo dopo
  aver confermato che dà un risultato identico al byte alla gemella Python) e non è caduta in
  questo avvio;
- scelta: variabile d'ambiente `CAMERA_OSCURA_ENGINE` (per i test), poi la preferenza, poi
  Python. Un valore non valido vale Python, con una riga nel registro;
- un problema non ferma mai l'app: si usa Python e lo si scrive UNA volta nel registro con il
  suo codice (`native_missing`, `native_load_failed`, `native_interface_mismatch`,
  `native_call_failed`, `invalid_engine`);
- le funzioni Rust non modificano gli ingressi (restituiscono dati nuovi): così, se cadono a
  metà, Python rifà il calcolo sugli stessi ingressi.
La scelta si legge all'avvio (`configure`): cambiarla vale dal riavvio successivo, così le
anteprime in memoria non mescolano i risultati dei due motori.
"""

from __future__ import annotations

import importlib
import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import ModuleType

MODULE_NAME = "camera_oscura_rs"
# Sale insieme a INTERFACE_VERSION in rust/src/lib.rs a ogni firma o significato cambiato
INTERFACE_VERSION = 2
ENGINE_ENV = "CAMERA_OSCURA_ENGINE"
ENGINE_PYTHON, ENGINE_RUST = "python", "rust"
ENGINES = (ENGINE_PYTHON, ENGINE_RUST)
# Funzioni che possono usare Rust (ognuna identica al byte alla sua gemella Python)
RUST_FUNCTIONS: frozenset[str] = frozenset({
    "area_resize",  # riduzione per area a 3 canali (core/export/files.resize_long_side)
})

ERR_MISSING = "native_missing"  # il modulo non c'è (PC di sviluppo senza Rust, file tolto)
ERR_LOAD_FAILED = "native_load_failed"  # c'è ma non si carica (file rovinato, parte mancante)
ERR_INTERFACE = "native_interface_mismatch"  # di un'altra versione dell'app
ERR_CALL_FAILED = "native_call_failed"  # una funzione Rust ha dato errore durante il lavoro
ERR_INVALID_ENGINE = "invalid_engine"  # variabile d'ambiente o preferenza con un valore sbagliato


@dataclass(frozen=True)
class Probe:
    """Il modulo Rust trovato (o perché no). `error` vuoto = utilizzabile."""
    module: ModuleType | None
    error: str = ""
    detail: str = ""
    interface: int | None = None

    @property
    def available(self) -> bool:
        return not self.error


@dataclass(frozen=True)
class Engine:
    chosen: str  # il motore scelto (dopo le regole), python o rust
    probe: Probe

    @property
    def active(self) -> str:
        """Il motore in uso: Rust solo se scelto e utilizzabile."""
        return ENGINE_RUST if self.chosen == ENGINE_RUST and self.probe.available else ENGINE_PYTHON


_NOT_PROBED = Probe(None, ERR_MISSING, "non cercato (configure non chiamato)")
_engine = Engine(ENGINE_PYTHON, _NOT_PROBED)
_failed: set[str] = set()  # funzioni cadute in questo avvio: restano su Python
_lock = threading.Lock()
_report: Callable[[str], None] | None = None


def probe() -> Probe:
    """Cerca il modulo Rust e ne controlla la versione dell'interfaccia. Non solleva mai."""
    try:
        module = importlib.import_module(MODULE_NAME)
    except ModuleNotFoundError as error:
        code = ERR_MISSING if error.name == MODULE_NAME else ERR_LOAD_FAILED
        return Probe(None, code, str(error))
    except Exception as error:  # DLL rovinata o di un'altra architettura, errore nell'__init__
        return Probe(None, ERR_LOAD_FAILED, f"{type(error).__name__}: {error}")
    version = getattr(module, "INTERFACE_VERSION", None)
    if version != INTERFACE_VERSION:
        return Probe(None, ERR_INTERFACE, f"modulo {version!r}, atteso {INTERFACE_VERSION}", version)
    return Probe(module, interface=version)


def choose(env_value: str | None, preference: object) -> tuple[str, list[tuple[str, str]]]:
    """Il motore scelto e i problemi trovati (codice, dettaglio). Variabile d'ambiente prima
    della preferenza; un valore non valido vale Python."""
    if env_value is not None and env_value != "":
        if env_value in ENGINES:
            return env_value, []
        return ENGINE_PYTHON, [(ERR_INVALID_ENGINE, f"{ENGINE_ENV}={env_value!r}")]
    if preference is None or preference in ENGINES:
        return preference or ENGINE_PYTHON, []
    return ENGINE_PYTHON, [(ERR_INVALID_ENGINE, f"preferenza {preference!r}")]


def configure(preference: object = None, env: Mapping[str, str] | None = None,
              report: Callable[[str], None] | None = None) -> Engine:
    """Da chiamare all'avvio. `report` riceve le righe per il registro (l'interfaccia passa
    `crash.note`); senza, i problemi non si scrivono da nessuna parte."""
    global _engine, _report
    env = os.environ if env is None else env
    chosen, problems = choose(env.get(ENGINE_ENV), preference)
    found = probe()
    with _lock:
        _engine, _report = Engine(chosen, found), report
        _failed.clear()
    if chosen == ENGINE_RUST and not found.available:
        problems.append((found.error, found.detail))
    for code, detail in problems:
        _note(code, detail)
    return _engine


def current() -> Engine:
    return _engine


def run(name: str, python_function: Callable, *args, **kwargs):
    """`name` in Rust se si può, altrimenti (o se Rust dà errore) `python_function`."""
    rust_function = _rust_function(name)
    if rust_function is None:
        return python_function(*args, **kwargs)
    try:
        return rust_function(*args, **kwargs)
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as error:  # anche il panic di Rust (PanicException deriva da BaseException)
        with _lock:
            first = name not in _failed
            _failed.add(name)
        if first:
            _note(ERR_CALL_FAILED, f"{name}: {type(error).__name__}: {error}")
        return python_function(*args, **kwargs)


def _rust_function(name: str) -> Callable | None:
    engine = _engine
    if engine.active != ENGINE_RUST or name not in RUST_FUNCTIONS or name in _failed:
        return None
    return getattr(engine.probe.module, name, None)


def _note(code: str, detail: str) -> None:
    if _report is not None:
        _report(f"Rust engine: {code}: {detail}. Python is used.")
