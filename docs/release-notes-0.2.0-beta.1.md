# Camera Oscura 0.2.0-beta.1

This is a beta: it is for trying the new features. Rolls imported with 0.1.0 ask to be
re-measured once; picks, rotations and settings are kept.

## What's new

Safer automatic crop, frames you can remove from a roll, a film border that also fits square
and medium format photos, and a window that fits smaller screens. Plus faster windows, many
small fixes and a new calculation engine in Rust, still being built: for now it only resizes
images, with results identical to Python, and you can turn it on in Settings › Advanced.

The full list of changes is in `CHANGELOG.md`.

## Files

- `CameraOscura-0.2.0-beta.1-Setup.exe` — installer for Windows 10 and 11 (64-bit); needs
  administrator rights and installs for all users in `C:\Program Files\Camera Oscura`.
- `CameraOscura-0.2.0-beta.1-Portable.zip` — portable version: unzip and start
  `Camera Oscura.exe`.
- `SHA256SUMS.txt` and the `.minisig` signatures — to check the files.

## Windows warnings

The files are not signed with a paid Windows certificate, so Windows shows one or two warnings:

- **User Account Control, always with the installer**: "Do you want to allow this app from an
  unknown publisher to make changes to your device?", **Publisher: Unknown**. Click **Yes**.
  The portable version does not need administrator rights.
- **SmartScreen, sometimes, for files downloaded from the internet**: "Windows protected your
  PC". Click **More info**, then **Run anyway**.

To be sure the file is the original one, check its SHA256 with `Get-FileHash` (it must match
`SHA256SUMS.txt`) and its minisign signature:

```
minisign -Vm CameraOscura-0.2.0-beta.1-Setup.exe -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
```

Public key: `RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk`

The signing key has changed with this release. The files of 0.1.0 are checked with the previous
key: `RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9`.

## Known limits

- Windows only for now.
- With both side panels of the Library open the window needs at least about 1246 px of width
  (1320 in Italian). On narrower screens the Library keeps one side panel open at a time
  (opening one closes the other), while Develop keeps both; screens down to 1366 × 768 at 125%
  scale are supported, and the Import, Export and Settings windows scroll.
- Film profiles: Generic C-41 and Kodak Gold 200, both still estimates (not yet calibrated).
- Contrast, highlights, shadows, whites, blacks and vibrance follow Lightroom with a fixed
  formula: in Lightroom the result can differ slightly from the preview.
- There is no manual crop yet: when the automatic crop is not applied, the whole scan is used
  (in the DNG you can crop in Lightroom).
- A compressed DNG (an Export option, off by default) may not open in some programs based on
  LibRaw.
- The Rust engine in Settings › Advanced is still being built and is off by default: Python
  stays the usual engine.

---

# Camera Oscura 0.2.0-beta.1 (italiano)

Questa è una beta: serve a provare le novità. I rullini importati con la 0.1.0 chiedono una
rimisura, una volta sola; scelte, rotazioni e regolazioni restano.

## Novità

Ritaglio automatico più sicuro, fotogrammi che si possono togliere da un rullino, una cornice
che va bene anche per le foto quadrate e di medio formato, e una finestra che sta negli schermi
più piccoli. In più finestre più rapide, tante piccole correzioni e un nuovo motore di calcolo
in Rust, ancora in costruzione: per ora riduce solo le immagini, con risultati identici a quelli
di Python, e si attiva in Impostazioni › Avanzate.

L'elenco completo delle modifiche (in inglese) è in `CHANGELOG.md`.

## File

- `CameraOscura-0.2.0-beta.1-Setup.exe` — programma di installazione per Windows 10 e 11
  (64 bit); chiede i diritti di amministratore e installa per tutti gli utenti in
  `C:\Program Files\Camera Oscura`.
- `CameraOscura-0.2.0-beta.1-Portable.zip` — versione portatile: estrai e avvia
  `Camera Oscura.exe`.
- `SHA256SUMS.txt` e le firme `.minisig` — per controllare i file.

## Gli avvisi di Windows

I file non hanno la firma a pagamento di Windows, quindi Windows mostra uno o due avvisi:

- **Controllo dell'account utente, sempre con il programma di installazione**: "Consentire a
  questa app di un autore sconosciuto di apportare modifiche al dispositivo?", **Autore:
  Sconosciuto**. Fai clic su **Sì**. La versione portatile non chiede i diritti di
  amministratore.
- **SmartScreen, a volte, per i file scaricati da internet**: "Windows ha protetto il PC". Fai
  clic su **Ulteriori informazioni**, poi su **Esegui comunque**.

Per essere sicuro che il file sia originale, controlla l'impronta SHA256 con `Get-FileHash`
(deve coincidere con `SHA256SUMS.txt`) e la firma minisign:

```
minisign -Vm CameraOscura-0.2.0-beta.1-Setup.exe -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
```

Chiave pubblica: `RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk`

Con questa versione la chiave di firma è cambiata. I file della 0.1.0 si controllano con la chiave
precedente: `RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9`.

## Limiti noti

- Per ora solo Windows.
- Con i due pannelli laterali della Libreria aperti la finestra chiede almeno circa 1320 px di
  larghezza in italiano (1246 in inglese). Sugli schermi più stretti la Libreria tiene aperto
  un pannello laterale alla volta (aprendone uno si chiude l'altro), mentre lo Sviluppo li
  tiene tutti e due; funziona fino a 1366 × 768 al 125%, e le finestre Importa, Esporta e
  Impostazioni scorrono.
- Profili pellicola: Generic C-41 e Kodak Gold 200, tutti e due ancora stime (non tarati).
- Contrasto, luci, ombre, bianchi, neri e vividezza seguono Lightroom con una formula fissa: in
  Lightroom il risultato può differire leggermente dall'anteprima.
- Non c'è ancora il ritaglio a mano: quando il ritaglio automatico non si applica, si usa tutta
  la scansione (nel DNG puoi ritagliare in Lightroom).
- Un DNG compresso (opzione di Esporta, spenta di partenza) potrebbe non aprirsi in alcuni
  programmi basati su LibRaw.
- Il motore Rust in Impostazioni › Avanzate è ancora in costruzione ed è spento di partenza: il
  motore abituale resta Python.
