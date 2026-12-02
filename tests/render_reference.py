"""Riferimenti della catena di conversione "a mano" per i test di core/render.py.

Perché esiste
-------------
La catena di conversione del motore (`core/render.py`) separa la conversione dallo
sviluppo. Questo file calcola gli stessi passi "a mano", uno dopo l'altro, e salva i
risultati in `data/render_reference.npz`; i test (`test_render.py`) rifanno i calcoli con
il motore e confrontano: a parità di impostazioni i pixel devono essere IDENTICI, bit per bit.

Gli ingressi sono sintetici e generati con un seme fisso (piccoli, nessun file di
fotocamera), così il riferimento sta nel repository.

NON rigenerare il riferimento per "far passare" un test: se un test fallisce, il
motore dà pixel diversi dal riferimento, ed è quello che va capito. Quando un cursore cambia
di proposito il suo effetto, si rigenerano SOLO i casi che lo usano (`--only`) e si controlla
che tutti gli altri restino identici bit per bit.

Uso (solo per rigenerarlo, consapevolmente):
    .venv\\Scripts\\python.exe tests\\render_reference.py                 (tutto)
    .venv\\Scripts\\python.exe tests\\render_reference.py --only CASO...  (solo quei
        casi dei cursori; gli altri restano come sono nel file)
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

REFERENCE_PATH = Path(__file__).parent / "data" / "render_reference.npz"

# La matrice colore di una fotocamera vera (Fujifilm X-T5)
XYZ_TO_CAMERA = np.array([
    [1.1809, -0.5358, -0.1141],
    [-0.4248, 1.2164, 0.2343],
    [-0.0514, 0.1097, 0.5848],
])

# Impostazioni dei cursori provate (nome del caso -> impostazioni)
ADJUSTMENT_CASES: dict[str, dict[str, float]] = {
    "defaults": {},
    "exposure": {"exposure": 0.75},
    # Temperatura in kelvin e tinta di Lightroom (partenza: 5002 K, +10)
    "white_balance": {"temperature": 6500, "tint": -20},
    "tone": {"contrast": 40, "highlights": -60, "shadows": 30, "whites": -25, "blacks": 15},
    "presence": {"vibrance": 40, "saturation": -30},
    "balance": {"balance_red": 30, "balance_green": -15, "balance_blue": 50},
    "everything": {
        "balance_red": -20, "balance_blue": 10,
        "temperature": 4200, "tint": 15, "exposure": -0.5,
        "contrast": 25, "highlights": -40, "shadows": 50, "whites": 10, "blacks": -10,
        "vibrance": 30, "saturation": 20,
    },
}


def positive_image() -> np.ndarray:
    """Un positivo lineare ProPhoto sintetico (con luci oltre il bianco)."""
    return np.random.default_rng(17).uniform(0.0, 1.5, (24, 36, 3)).astype(np.float32)


def synthetic_negative() -> np.ndarray:
    """Una piccola "scansione" di negativo: base arancione per una trasmissione che
    varia (sfumatura + rumore), con una vignettatura come quella del pannello."""
    rng = np.random.default_rng(1117)
    h, w = 40, 60
    base = np.array([0.62, 0.36, 0.16], dtype=np.float32)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    density = 0.15 + 1.6 * (xx / w) * (0.6 + 0.4 * yy / h)
    density = density[..., None] * np.array([0.84, 1.0, 1.18], dtype=np.float32)
    density = density + rng.normal(0.0, 0.02, (h, w, 3)).astype(np.float32)
    light = vignetting(h, w)
    return (base * light * 10.0 ** (-density)).astype(np.float32)


def vignetting(h: int, w: int) -> np.ndarray:
    """La forma della luce: più scura agli angoli, un po' diversa per canale."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    r2 = ((xx - w / 2) / w) ** 2 + ((yy - h / 2) / h) ** 2
    falloff = np.array([0.9, 1.0, 1.1], dtype=np.float32)
    return (1.0 - r2[..., None] * falloff).astype(np.float32)


def flat_frame() -> np.ndarray:
    """Lo scatto del campo piatto per la stessa inquadratura (senza pellicola)."""
    h, w = 40, 60
    return (0.5 * vignetting(h, w)).astype(np.float32)


def sample_profile():
    """Un profilo con contrasto e matrice colore diversi da quelli neutri, così la
    catena li usa davvero (i profili inclusi hanno ancora la matrice identità)."""
    from camera_oscura.core.film_profiles import profile_from_dict

    return profile_from_dict({
        "schema_version": 1, "id": "test-profile", "name": "Test", "process": "C-41",
        "calibrated": False, "inversion": {"film_gamma": 0.7},
        "color": {"matrix": [[1.05, -0.03, -0.02], [-0.02, 1.04, -0.02], [0.0, -0.06, 1.06]]},
    })


def roll_levels():
    """Un'analisi del rullino già fatta (solo i livelli servono alla conversione)."""
    from camera_oscura.core.inversion import Levels
    from camera_oscura.core.roll_analysis import RollAnalysis

    return RollAnalysis(
        levels=Levels(black=(0.08, 0.10, 0.12), white=(1.30, 1.55, 1.85)),
        axis=None, used=("a", "b"),
    )


def geometry_cases():
    """Impostazioni di geometria provate (senza fotogramma trovato: si usa tutta la
    scansione, ma rotazione, Rifletti e raddrizzamento a mano funzionano)."""
    from camera_oscura.core.geometry import GeometrySettings

    return {
        "plain": GeometrySettings(),
        "turned": GeometrySettings(rotation=1, flip=True),
        "angle": GeometrySettings(angle=3.0),
    }


def old_conversion(scan, flat, base, geometry, roll, use_roll_levels, profile,
                   detection=None, xyz_to_camera=XYZ_TO_CAMERA):
    """La catena di `scripts/convert_test.py` com'era prima del motore, riga per riga."""
    from camera_oscura.core.color import apply_matrix, balanced_camera_to_prophoto
    from camera_oscura.core.film_base import divide_by_base
    from camera_oscura.core.film_profiles import apply_film_color
    from camera_oscura.core.flat_field import apply_flat_field
    from camera_oscura.core.geometry import transform
    from camera_oscura.core.inversion import invert
    from camera_oscura.core.roll_analysis import choose_levels

    pixels = apply_flat_field(scan, flat) if flat is not None else scan
    divided = divide_by_base(transform(pixels, detection, geometry), base)
    levels = choose_levels(divided, roll, use_roll_levels=use_roll_levels)
    positive = apply_film_color(invert(divided, levels, film_gamma=profile.film_gamma), profile)
    prophoto = apply_matrix(positive, balanced_camera_to_prophoto(xyz_to_camera))
    np.maximum(prophoto, 0.0, out=prophoto)
    return prophoto


def synthetic_base():
    from camera_oscura.core.film_base import FilmBase

    return FilmBase(rgb=(0.60, 0.35, 0.155), variation=0.0, clipped_fraction=0.0, pixel_count=0)


def conversion_cases():
    """Casi della conversione: nome -> (campo piatto?, geometria, rullino?, spunta rullino)."""
    return {
        "frame_levels": (False, "plain", False, True),
        "flat_roll": (True, "plain", True, True),
        "flat_roll_unticked": (True, "turned", True, False),
        "angle_roll": (False, "angle", True, True),
    }


def generate() -> None:
    from camera_oscura.core import adjustments
    from camera_oscura.core.flat_field import build_flat_field

    out: dict[str, np.ndarray] = {}
    image = positive_image()
    for name, settings in ADJUSTMENT_CASES.items():
        out[f"adjust_{name}"] = adjustments.apply(image, settings)

    scan, flat = synthetic_negative(), build_flat_field(flat_frame())
    geometries, profile, roll = geometry_cases(), sample_profile(), roll_levels()
    for name, (use_flat, geometry, use_roll, ticked) in conversion_cases().items():
        out[f"convert_{name}"] = old_conversion(
            scan, flat if use_flat else None, synthetic_base(), geometries[geometry],
            roll if use_roll else None, ticked, profile)

    REFERENCE_PATH.parent.mkdir(exist_ok=True)
    np.savez_compressed(REFERENCE_PATH, **out)
    print(f"Salvato {REFERENCE_PATH} ({len(out)} casi)")


def regenerate_adjustments(cases: list[str]) -> None:
    """Rifà solo i casi dei cursori indicati; tutti gli altri si copiano dal file
    così come sono (stessi numeri, bit per bit)."""
    from camera_oscura.core import adjustments

    unknown = [c for c in cases if c not in ADJUSTMENT_CASES]
    if unknown:
        raise SystemExit(f"Casi sconosciuti: {unknown}")
    with np.load(REFERENCE_PATH) as old:
        out = {key: old[key] for key in old.files}
    image = positive_image()
    for name in cases:
        out[f"adjust_{name}"] = adjustments.apply(image, ADJUSTMENT_CASES[name])
    np.savez_compressed(REFERENCE_PATH, **out)
    print(f"Rigenerati in {REFERENCE_PATH}: {', '.join(cases)}")


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 2 and sys.argv[1] == "--only":
        regenerate_adjustments(sys.argv[2:])
    else:
        generate()
