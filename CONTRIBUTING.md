# Contributing to Camera Oscura

Thank you for helping. Camera Oscura is a small independent project: issues and pull
requests are welcome, answers may take a few days.

## Reporting a problem

Open an issue at https://github.com/Nebulus81/camera-oscura/issues with: what you did,
what you expected, what happened, your Windows or macOS version, your camera and RAW format. If
the app showed an error, attach `%APPDATA%\CameraOscura\error.log` (on a Mac
`~/.config/CameraOscura/error.log`). Please do not attach
photos you do not want to make public.

## Code

- The program needs Python 3.11 or later. Create a virtual environment, then
  `pip install -e .[dev]` and run the tests with `python -m pytest -m "not slow"`.
- Tests that need real scans are skipped when the files are missing: that is normal.
- Keep changes small and tested. Interface texts are written in English inside
  `tr()`; after changing them run `python scripts/i18n_update.py` and add the
  Italian translation in `src/camera_oscura/resources/translations/camera_oscura_it.ts`.
- Do not copy code from projects with other licenses (for example NegPy or FreeCCR):
  ideas are welcome, code must be written from scratch.

## Film profiles and calibrations

Measurements of a film stock (curves, densities, scans of a grey card or a colour
chart) are especially welcome. Send them as an issue or pull request, with how you
made them (camera, light, film, development).

**Consent:** by sending a calibration or a film profile to the project you give it to
Camera Oscura, to be included and distributed under the project's licenses, and you
will be credited by name in the app's Credits (Settings › About) unless you ask
otherwise.

## Licenses of contributions

Code contributions are accepted under the project's license, GPL-3.0-or-later.
The design files (see `LICENSE-DESIGN.md`) are not open to modified versions:
please open an issue to discuss design changes first.

---

# Contribuire a Camera Oscura (in breve, in italiano)

Segnalazioni e proposte sono benvenute (issue e pull request su GitHub:
https://github.com/Nebulus81/camera-oscura/issues). Per un
problema: cosa hai fatto, cosa ti aspettavi, cosa è successo, versione di Windows o
macOS, fotocamera e formato RAW, e se c'è il file `%APPDATA%\CameraOscura\error.log` (sul Mac
`~/.config/CameraOscura/error.log`).

**Tarature e profili pellicola:** chi manda una taratura o un profilo pellicola lo
cede al progetto, che lo include e lo distribuisce con le sue licenze, con il credito
a suo nome nei Crediti dell'app (Impostazioni › Informazioni), salvo richiesta
diversa. Il codice si accetta con la licenza del progetto (GPL-3.0 o successive).
