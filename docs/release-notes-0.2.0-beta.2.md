# Camera Oscura 0.2.0-beta.2

This is a beta: it is for trying the new calculation engine. Rolls imported with 0.2.0-beta.1
open as they are; rolls imported with 0.1.0 ask to be re-measured once. Picks, rotations and
settings are kept.

## What's new

The calculation engine written in Rust now does most of the work on the pixels: conversion,
development, grain, measuring a roll and preparing the files to export. The results are the same
as with Python, byte for byte, on the one PC it was checked on. It is still off by default:
turn it on in Settings › Advanced and restart the app. You can go back to Python in the same place.

Times measured on one PC (AMD Ryzen 7 3700X, 8 cores, 16 GB of memory); yours will differ:

| | Python | Rust |
|---|---|---|
| Import of 36 frames, 35 mm, about 0.9× | 99 s | 23 s |
| Import of 36 frames, 35 mm, about 1:1 | 131 s | 27 s |
| Full-size JPEG of one frame, about 0.9× (without reading the scan) | 4.1 s | 0.8 s |
| Full-size JPEG of one frame, about 1:1 (without reading the scan) | 8.2 s | 1.7 s |

If you try it, please report anything that looks different between the two engines, in the app
or in the exported files.

Also in this version: the next scan is read in advance while a roll is imported, Develop drops
work you are no longer waiting for sooner, and `error.log` stays readable when a screen reader
is on.

The full list of changes is in `CHANGELOG.md`.

## Files

- `CameraOscura-0.2.0-beta.2-Setup.exe` — installer for Windows 10 and 11 (64-bit); needs
  administrator rights and installs for all users in `C:\Program Files\Camera Oscura`.
- `CameraOscura-0.2.0-beta.2-Portable.zip` — portable version: unzip and start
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
minisign -Vm CameraOscura-0.2.0-beta.2-Setup.exe -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
```

Public key: `RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk`

The files of 0.1.0 are checked with the previous key:
`RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9`.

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
- The Rust engine in Settings › Advanced is off by default: Python stays the usual engine.
- On some processors the two engines may differ in the last digit of a pixel value: those without
  AVX2 and FMA3 (only with grain), and those where NumPy uses its own AVX-512 code (development
  and the values written to JPEG, TIFF and DNG files). Nothing crashes, and the app cannot tell
  you when it happens.

---

# Camera Oscura 0.2.0-beta.2 (italiano)

Questa è una beta: serve a provare il nuovo motore di calcolo. I rullini importati con la
0.2.0-beta.1 si aprono come sono; quelli importati con la 0.1.0 chiedono una rimisura, una volta
sola. Scelte, rotazioni e regolazioni restano.

## Novità

Il motore di calcolo scritto in Rust ora fa la maggior parte del lavoro sui pixel: conversione,
sviluppo, grana, misura del rullino e preparazione dei file da esportare. I risultati sono uguali
a quelli di Python, byte per byte, sull'unico PC su cui è stato controllato. È ancora spento di
partenza: si attiva in Impostazioni › Avanzate, poi si riavvia l'app. Nello stesso posto si torna
a Python.

Tempi misurati su un solo PC (AMD Ryzen 7 3700X, 8 core, 16 GB di memoria); i tuoi saranno diversi:

| | Python | Rust |
|---|---|---|
| Importazione di 36 fotogrammi, 35 mm, circa 0,9× | 99 s | 23 s |
| Importazione di 36 fotogrammi, 35 mm, circa 1:1 | 131 s | 27 s |
| JPEG a piena misura di un fotogramma, circa 0,9× (senza la lettura della scansione) | 4,1 s | 0,8 s |
| JPEG a piena misura di un fotogramma, circa 1:1 (senza la lettura della scansione) | 8,2 s | 1,7 s |

Se lo provi, segnala qualsiasi differenza tra i due motori, nell'app o nei file esportati.

In questa versione anche: durante l'importazione la scansione successiva si legge in anticipo, lo
Sviluppo lascia prima i lavori che non aspetti più, e `error.log` resta leggibile con un lettore
di schermo acceso.

L'elenco completo delle modifiche (in inglese) è in `CHANGELOG.md`.

## File

- `CameraOscura-0.2.0-beta.2-Setup.exe` — programma di installazione per Windows 10 e 11
  (64 bit); chiede i diritti di amministratore e installa per tutti gli utenti in
  `C:\Program Files\Camera Oscura`.
- `CameraOscura-0.2.0-beta.2-Portable.zip` — versione portatile: estrai e avvia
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
minisign -Vm CameraOscura-0.2.0-beta.2-Setup.exe -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
```

Chiave pubblica: `RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk`

I file della 0.1.0 si controllano con la chiave precedente:
`RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9`.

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
- Il motore Rust in Impostazioni › Avanzate è spento di partenza: il motore abituale resta Python.
- Su alcuni processori i due motori possono differire nell'ultima cifra del valore di un pixel:
  quelli senza AVX2 e FMA3 (solo con la grana) e quelli su cui NumPy usa un suo codice AVX-512
  (sviluppo e valori scritti nei file JPEG, TIFF e DNG). Non si blocca nulla, e l'app non può
  avvisarti quando succede.
