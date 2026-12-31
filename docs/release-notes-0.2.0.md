# Camera Oscura 0.2.0 Rivelatore

The first stable release after 0.1.0. "Rivelatore" is Italian for the developer, the bath that makes
the picture appear on the film.

These notes cover everything that is new since 0.1.0. If you used the 0.2.0 betas, the new parts are
the Mac version and the corrections for rolls with more than one scanning session.

## What's new

- **Camera Oscura for Mac**: for Macs with Apple Silicon and macOS 15 or later. It does the same
  things as the Windows version.
- **Crop by hand** (R in Develop): move, resize and turn the frame on the whole scan, with fixed or
  free proportions, lines to compose the photo and a ruler to straighten it. Copy the crop and paste
  it on other frames. In the DNG it is still a setting you can change in Lightroom.
- **Safer automatic crop**: a crop that does not match any real film format is not applied, and a
  warning tells you why.
- **Two films in one roll**: after measuring a roll, the app compares the colour of the film base of
  its frames. If it finds two groups it offers to split the roll in two; edits, picks and crops stay.
- **Library**: remove frames from a roll, rotate and flip several frames at once, hide the rejected
  ones, link the scans again after moving their folder, re-measure a roll at any time.
- **Film border**: it follows the proportions of the photo, with a border without holes for square
  and medium format.
- **Smaller screens**: the app fits screens down to 1366 × 768 at 125% scale.
- **Optional Rust engine** (Windows only, Settings › Advanced, off by default): it does most of
  the work on the pixels. On the one PC it was measured on (AMD Ryzen 7 3700X, 16 GB), importing 36
  frames took 23 s instead of 99; yours will differ. Python stays the usual engine.

Also fixed: frames that came out green, almost black or with a strong blue cast in some rolls with
more than one scanning session, and flipped photos that rotated the wrong way.

The full list of changes is in `CHANGELOG.md`.

## Rolls you already imported

- **From 0.1.0**: when you open them in Develop they ask to be re-measured, once. Picks, rotations
  and settings are kept.
- **From the 0.2.0 betas**: they open as they are. To get the corrections for rolls with more than
  one scanning session, use "Re-measure the roll" in the Library.

## Files

| File | What it is |
|---|---|
| `CameraOscura-0.2.0-Setup.exe` | Windows 10 and 11 (64-bit), installer: it needs administrator rights |
| `CameraOscura-0.2.0-Portable.zip` | Windows 10 and 11 (64-bit), portable version: unzip and start `Camera Oscura.exe` |
| `CameraOscura-0.2.0-macOS-arm64.dmg` | Mac with Apple Silicon, macOS 15 or later |
| `SHA256SUMS.txt` and the `.minisig` files | to check the other files |

The files have no paid Windows or Apple signature, so the first time Windows or macOS shows a warning.
The README explains, step by step, how to install and open the app and how to check the files:

- [Windows](https://github.com/Nebulus81/camera-oscura/blob/main/README.md#windows)
- [Mac](https://github.com/Nebulus81/camera-oscura/blob/main/README.md#mac)

Public key for minisign: `RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk`

The files of 0.1.0 are checked with the previous key:
`RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9`.

## Known limits

- Macs with an Intel processor are not supported.
- With both side panels of the Library open the window needs at least about 1290 px of width
  (1364 in Italian). On narrower screens the Library keeps one side panel open at a time.
- Film profiles: Generic C-41 and Kodak Gold 200, both still estimates (not yet calibrated).
- Contrast, highlights, shadows, whites, blacks and vibrance follow Lightroom with a fixed
  formula: in Lightroom the result can differ slightly from the preview.
- When the automatic crop is not applied, the whole scan is used until you crop it by hand.
- When the frame is not found and the black film holder reaches the central part of the scan, the
  colours can be wrong: crop by hand, then re-measure the roll.
- Two films in the same roll are not recognised when their film bases have a very similar colour, or
  when they are in different scanning sessions. A split roll cannot be joined again.
- A compressed DNG (an Export option, off by default) may not open in some programs based on
  LibRaw.
- On some processors the two engines may differ in the last digit of a pixel value: those without
  AVX2 and FMA3 (only with grain), and those where NumPy uses its own AVX-512 code (development
  and the values written to JPEG, TIFF and DNG files). Nothing crashes, and the app cannot tell
  you when it happens.

---

# Camera Oscura 0.2.0 Rivelatore (italiano)

La prima versione stabile dopo la 0.1.0. Il rivelatore è il bagno che fa apparire l'immagine sulla
pellicola.

Queste note raccontano tutte le novità dalla 0.1.0. Se hai usato le beta della 0.2.0, le parti nuove
sono la versione per Mac e le correzioni per i rullini con più sessioni di scansione.

## Novità

- **Camera Oscura per Mac**: per i Mac con Apple Silicon e macOS 15 o successivo. Fa le stesse cose
  della versione per Windows.
- **Ritaglio a mano** (R nello Sviluppo): sposti, ridimensioni e giri il riquadro sulla scansione
  intera, con proporzioni fisse o libere, linee per comporre la foto e un righello per raddrizzarla.
  Il ritaglio si copia e si incolla su altri fotogrammi. Nel DNG resta un'impostazione che puoi
  cambiare in Lightroom.
- **Ritaglio automatico più sicuro**: un ritaglio che non corrisponde a nessun formato vero di
  pellicola non si applica, e un avviso dice perché.
- **Due pellicole in un rullino**: dopo la misura l'app confronta il colore della base delle foto. Se
  trova due gruppi propone di dividere il rullino in due; modifiche, scelte e ritagli restano.
- **Libreria**: togli fotogrammi da un rullino, ruoti e rifletti più fotogrammi insieme, nascondi gli
  scartati, ricolleghi le scansioni dopo averne spostato la cartella, rimisuri un rullino quando vuoi.
- **Cornice pellicola**: segue le proporzioni della foto, con una cornice senza fori per il quadrato
  e il medio formato.
- **Schermi più piccoli**: l'app funziona fino a 1366 × 768 al 125%.
- **Motore Rust facoltativo** (solo Windows, Impostazioni › Avanzate, spento di partenza): fa la
  maggior parte del lavoro sui pixel. Sull'unico PC su cui è stato misurato (AMD Ryzen 7 3700X,
  16 GB) importare 36 fotogrammi ha richiesto 23 s invece di 99; sul tuo cambierà. Il motore abituale
  resta Python.

Corretti anche: i fotogrammi che uscivano verdi, quasi neri o con una forte dominante blu in alcuni
rullini con più sessioni di scansione, e le foto riflesse che giravano al contrario.

L'elenco completo delle modifiche (in inglese) è in `CHANGELOG.md`.

## I rullini già importati

- **Dalla 0.1.0**: quando li apri nello Sviluppo chiedono una rimisura, una volta sola. Scelte,
  rotazioni e regolazioni restano.
- **Dalle beta della 0.2.0**: si aprono come sono. Per avere le correzioni dei rullini con più
  sessioni di scansione usa "Rimisura il rullino" nella Libreria.

## File

| File | Che cos'è |
|---|---|
| `CameraOscura-0.2.0-Setup.exe` | Windows 10 e 11 (64 bit), programma di installazione: chiede i diritti di amministratore |
| `CameraOscura-0.2.0-Portable.zip` | Windows 10 e 11 (64 bit), versione portatile: estrai e avvia `Camera Oscura.exe` |
| `CameraOscura-0.2.0-macOS-arm64.dmg` | Mac con Apple Silicon, macOS 15 o successivo |
| `SHA256SUMS.txt` e i file `.minisig` | per controllare gli altri file |

I file non hanno la firma a pagamento di Windows né quella di Apple, quindi la prima volta Windows o
macOS mostra un avviso. Il README spiega passo per passo come installare e aprire l'app e come
controllare i file:

- [Windows](https://github.com/Nebulus81/camera-oscura/blob/main/README.it.md#windows)
- [Mac](https://github.com/Nebulus81/camera-oscura/blob/main/README.it.md#mac)

Chiave pubblica per minisign: `RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk`

I file della 0.1.0 si controllano con la chiave precedente:
`RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9`.

## Limiti noti

- I Mac con processore Intel non sono supportati.
- Con i due pannelli laterali della Libreria aperti la finestra chiede almeno circa 1364 px di
  larghezza in italiano (1290 in inglese). Sugli schermi più stretti la Libreria tiene aperto un
  pannello laterale alla volta.
- Profili pellicola: Generic C-41 e Kodak Gold 200, tutti e due ancora stime (non tarati).
- Contrasto, luci, ombre, bianchi, neri e vividezza seguono Lightroom con una formula fissa: in
  Lightroom il risultato può differire leggermente dall'anteprima.
- Quando il ritaglio automatico non si applica, si usa tutta la scansione finché non la ritagli a mano.
- Quando il fotogramma non viene trovato e il supporto nero arriva alla parte centrale della
  scansione, i colori possono essere sbagliati: ritaglia a mano, poi rimisura il rullino.
- Due pellicole nello stesso rullino non si riconoscono se le loro basi hanno un colore molto simile,
  o se sono in sessioni di scansione diverse. Un rullino diviso non si può riunire.
- Un DNG compresso (opzione di Esporta, spenta di partenza) potrebbe non aprirsi in alcuni
  programmi basati su LibRaw.
- Su alcuni processori i due motori possono differire nell'ultima cifra del valore di un pixel:
  quelli senza AVX2 e FMA3 (solo con la grana) e quelli su cui NumPy usa un suo codice AVX-512
  (sviluppo e valori scritti nei file JPEG, TIFF e DNG). Non si blocca nulla, e l'app non può
  avvisarti quando succede.
