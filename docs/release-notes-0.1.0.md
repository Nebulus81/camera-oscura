# Camera Oscura 0.1.0

First public version. Camera Oscura turns film negative scans made with a digital camera into
files ready for Lightroom: a linear DNG that behaves like a RAW file, or TIFF and JPEG.

## Files

- `CameraOscura-0.1.0-Setup.exe` — installer for Windows 10 and 11 (64-bit); needs administrator
  rights and installs for all users in `C:\Program Files\Camera Oscura`.
- `CameraOscura-0.1.0-Portable.zip` — portable version: unzip and start `Camera Oscura.exe`.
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
minisign -Vm CameraOscura-0.1.0-Setup.exe -P RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9
```

Public key: `RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9`

## Known limits

- Windows only for now.
- The window needs at least about 1223 px of width in English (1269 in Italian) with the
  Library side panels open. On narrower screens (for example 1366 px at 125% scale) close a
  side panel. To be improved in version 0.2.
- Film profiles included: Generic C-41 and Kodak Gold 200 (not yet calibrated with a grey card).
- Some sliders (contrast, highlights, shadows, whites, blacks, vibrance) are matched to
  Lightroom with a fixed formula: the result in Lightroom can differ slightly from the preview.

---

# Camera Oscura 0.1.0 (italiano)

Prima versione pubblica. Camera Oscura converte le scansioni dei negativi fatte con una
fotocamera digitale in file pronti per Lightroom: un DNG lineare che si comporta come un RAW,
oppure TIFF e JPEG.

## File

- `CameraOscura-0.1.0-Setup.exe` — programma di installazione per Windows 10 e 11 (64 bit);
  chiede i diritti di amministratore e installa per tutti gli utenti in
  `C:\Program Files\Camera Oscura`.
- `CameraOscura-0.1.0-Portable.zip` — versione portatile: estrai e avvia `Camera Oscura.exe`.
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
minisign -Vm CameraOscura-0.1.0-Setup.exe -P RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9
```

Chiave pubblica: `RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9`

## Limiti noti

- Per ora solo Windows.
- La finestra chiede almeno circa 1269 px di larghezza in italiano (1223 in inglese) con i
  pannelli laterali della Libreria aperti. Sugli schermi più stretti (per esempio 1366 px al
  125%) chiudi un pannello laterale. Da migliorare nella versione 0.2.
- Profili pellicola inclusi: Generic C-41 e Kodak Gold 200 (non ancora tarato con il cartoncino
  grigio).
- Alcuni cursori (contrasto, luci, ombre, bianchi, neri, vividezza) sono allineati a Lightroom con
  una formula fissa: in Lightroom il risultato può differire leggermente dall'anteprima.
