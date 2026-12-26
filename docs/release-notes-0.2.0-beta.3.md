# Camera Oscura 0.2.0-beta.3

This is a beta: it is for trying the manual crop and the new Library tools. Rolls imported with
the earlier 0.2.0 betas open as they are; rolls imported with 0.1.0 ask to be re-measured once.
Picks, rotations and settings are kept.

## What's new

- **Crop by hand** (R in Develop): move, resize and turn the frame on the whole scan, with fixed or
  free proportions, lines to compose the photo and a ruler to straighten it. Copy the crop and paste
  it on other frames. In the DNG it is still a setting you can change in Lightroom.
- **Two films in one roll**: after measuring a roll, the app compares the colour of the film base of
  its frames. If it finds two groups it offers to split the roll in two; edits, picks and crops stay.
  Rolls you already imported are checked the next time you re-measure them.
- **Moved scans**: if you move or rename the folder of the scans, "Find the folder…" links them again.
- **Library**: rotate and flip several frames at once, hide the rejected ones, open the folder of a
  frame or a roll.

Also fixed: missing thumbnails after re-measuring a roll whose scans were moved, flipped photos
that rotated the wrong way, and buttons that overlapped while a section of Develop was opening.

The full list of changes is in `CHANGELOG.md`.

## Files

- `CameraOscura-0.2.0-beta.3-Setup.exe` — installer for Windows 10 and 11 (64-bit); needs
  administrator rights and installs for all users in `C:\Program Files\Camera Oscura`.
- `CameraOscura-0.2.0-beta.3-Portable.zip` — portable version: unzip and start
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
minisign -Vm CameraOscura-0.2.0-beta.3-Setup.exe -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
```

Public key: `RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk`

The files of 0.1.0 are checked with the previous key:
`RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9`.

## Known limits

- Windows only for now.
- With both side panels of the Library open the window needs at least about 1290 px of width
  (1364 in Italian). On narrower screens the Library keeps one side panel open at a time
  (opening one closes the other), while Develop keeps both; screens down to 1366 × 768 at 125%
  scale are supported, and the Import, Export and Settings windows scroll.
- Film profiles: Generic C-41 and Kodak Gold 200, both still estimates (not yet calibrated).
- Contrast, highlights, shadows, whites, blacks and vibrance follow Lightroom with a fixed
  formula: in Lightroom the result can differ slightly from the preview.
- When the automatic crop is not applied, the whole scan is used until you crop it by hand.
- Two films in the same roll are not recognised when their film bases have a very similar colour, or
  when they are in different scanning sessions. A split roll cannot be joined again.
- In some rolls with more than one scanning session, frames can come out green or almost black, because
  the roll levels come only from frames of another session. As a workaround, turn off "Roll levels"
  (Develop) on those frames only: on the others the colours can get worse. In the roll where we
  saw this, all the green and black frames became readable: five of seven had believable colours,
  two (one green, one black) kept a strong blue cast. This will be corrected in a later version.
- A compressed DNG (an Export option, off by default) may not open in some programs based on
  LibRaw.
- The Rust engine in Settings › Advanced is off by default: Python stays the usual engine.
- On some processors the two engines may differ in the last digit of a pixel value: those without
  AVX2 and FMA3 (only with grain), and those where NumPy uses its own AVX-512 code (development
  and the values written to JPEG, TIFF and DNG files). Nothing crashes, and the app cannot tell
  you when it happens.

---

# Camera Oscura 0.2.0-beta.3 (italiano)

Questa è una beta: serve a provare il ritaglio a mano e i nuovi strumenti della Libreria. I rullini
importati con le beta precedenti della 0.2.0 si aprono come sono; quelli importati con la 0.1.0
chiedono una rimisura, una volta sola. Scelte, rotazioni e regolazioni restano.

## Novità

- **Ritaglio a mano** (R nello Sviluppo): sposti, ridimensioni e giri il riquadro sulla scansione
  intera, con proporzioni fisse o libere, linee per comporre la foto e un righello per raddrizzarla.
  Il ritaglio si copia e si incolla su altri fotogrammi. Nel DNG resta un'impostazione che puoi
  cambiare in Lightroom.
- **Due pellicole in un rullino**: dopo la misura l'app confronta il colore della base delle foto. Se
  trova due gruppi propone di dividere il rullino in due; modifiche, scelte e ritagli restano. I
  rullini già importati si controllano la prossima volta che li rimisuri.
- **Scansioni spostate**: se sposti o rinomini la cartella delle scansioni, "Trova la cartella…" le
  ricollega.
- **Libreria**: ruoti e rifletti più fotogrammi insieme, nascondi gli scartati, apri la cartella di
  un fotogramma o di un rullino.

Corretti anche: le miniature che sparivano rimisurando un rullino con le scansioni spostate, le foto
riflesse che giravano al contrario e i pulsanti sovrapposti mentre si apriva una sezione dello Sviluppo.

L'elenco completo delle modifiche (in inglese) è in `CHANGELOG.md`.

## File

- `CameraOscura-0.2.0-beta.3-Setup.exe` — programma di installazione per Windows 10 e 11
  (64 bit); chiede i diritti di amministratore e installa per tutti gli utenti in
  `C:\Program Files\Camera Oscura`.
- `CameraOscura-0.2.0-beta.3-Portable.zip` — versione portatile: estrai e avvia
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
minisign -Vm CameraOscura-0.2.0-beta.3-Setup.exe -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
```

Chiave pubblica: `RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk`

I file della 0.1.0 si controllano con la chiave precedente:
`RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9`.

## Limiti noti

- Per ora solo Windows.
- Con i due pannelli laterali della Libreria aperti la finestra chiede almeno circa 1364 px di
  larghezza in italiano (1290 in inglese). Sugli schermi più stretti la Libreria tiene aperto
  un pannello laterale alla volta (aprendone uno si chiude l'altro), mentre lo Sviluppo li
  tiene tutti e due; funziona fino a 1366 × 768 al 125%, e le finestre Importa, Esporta e
  Impostazioni scorrono.
- Profili pellicola: Generic C-41 e Kodak Gold 200, tutti e due ancora stime (non tarati).
- Contrasto, luci, ombre, bianchi, neri e vividezza seguono Lightroom con una formula fissa: in
  Lightroom il risultato può differire leggermente dall'anteprima.
- Quando il ritaglio automatico non si applica, si usa tutta la scansione finché non la ritagli a mano.
- Due pellicole nello stesso rullino non si riconoscono se le loro basi hanno un colore molto simile,
  o se sono in sessioni di scansione diverse. Un rullino diviso non si può riunire.
- In alcuni rullini con più sessioni di scansione i fotogrammi possono uscire verdi o quasi neri, perché
  i livelli del rullino vengono solo da fotogrammi di un'altra sessione. Per aggirarlo spegni
  "Livelli del rullino" (Sviluppo) solo su quei fotogrammi: sugli altri i colori possono peggiorare.
  Nel rullino in cui l'abbiamo visto, tutti i fotogrammi verdi e neri sono tornati leggibili: cinque
  su sette con colori credibili, due (uno verde e uno nero) con una forte dominante blu. Sarà
  corretto in una prossima versione.
- Un DNG compresso (opzione di Esporta, spenta di partenza) potrebbe non aprirsi in alcuni
  programmi basati su LibRaw.
- Il motore Rust in Impostazioni › Avanzate è spento di partenza: il motore abituale resta Python.
- Su alcuni processori i due motori possono differire nell'ultima cifra del valore di un pixel:
  quelli senza AVX2 e FMA3 (solo con la grana) e quelli su cui NumPy usa un suo codice AVX-512
  (sviluppo e valori scritti nei file JPEG, TIFF e DNG). Non si blocca nulla, e l'app non può
  avvisarti quando succede.
