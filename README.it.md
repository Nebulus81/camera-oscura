# Camera Oscura

**Dalle scansioni dei negativi fatte con la fotocamera a foto finite: un JPEG da condividere
o un DNG per Lightroom.**

*Mettici le scansioni dei tuoi negativi: ne esce un file pronto — un JPEG da condividere, o un
DNG da lavorare come un RAW della tua mirrorless.*

[Read in English](README.md)

![Sviluppo: un fotogramma con i pannelli dei dati del rullino, della conversione e delle regolazioni e la striscia](docs/screenshots/develop-dark.png)

Camera Oscura è un'app gratuita per Windows, che funziona senza internet, per chi scansiona
i negativi con la propria fotocamera digitale. Importi un rullino e la conversione la fa lei:
uniforma la luce del tuo banco (se aggiungi uno scatto del pannello luminoso vuoto), toglie la
maschera arancione e inverte ogni fotogramma con livelli comuni a tutto il rullino, così i
colori restano coerenti. Poi la usi come preferisci: esporti subito senza toccare un cursore;
ritocchi le regolazioni di base ed esporti un JPEG, anche con la cornice della pellicola;
oppure esporti un DNG lineare che in Lightroom si apre come un RAW, con tutte le regolazioni
ancora modificabili. Tutto resta sul tuo computer: nessun account, nessun cloud, nessuna
connessione.

Lavora sulla foto intera (toni, colore, geometria, grana): niente maschere, pennelli o ritocchi
locali. Per quelli esporti il DNG e continui in Lightroom o in un altro programma.

L'interfaccia è in italiano e in inglese, con un tema scuro e uno chiaro.

*Le schermate mostrano l'interfaccia in inglese.*

## Tre modi di usarla

1. **Converti ed esporta.** Importi, controlli il provino, esporti: la conversione da sola ti
   dà già un file finito.
2. **Direttamente il JPEG.** Ritocchi i cursori di base e la grana, poi esporti un JPEG (sRGB
   o Adobe RGB), anche con la cornice della pellicola.
3. **DNG per Lightroom.** Esporti un DNG lineare: ogni regolazione è un'impostazione di
   Lightroom, così lo lavori come un RAW della tua mirrorless.

## Come funziona

1. **Scansiona** i negativi con la fotocamera su un pannello luminoso, in RAW. Se puoi, fai
   anche uno scatto del pannello senza pellicola (il *campo piatto*) e uno di un pezzo di
   pellicola non esposta (la *base della pellicola*).
2. **Importa** la cartella delle scansioni: scegli la pellicola e, per ogni sessione di
   scansione, gli scatti del campo piatto e della base, se li hai.
3. Camera Oscura **misura il rullino**: trova ogni fotogramma nella scansione, il colore della
   base e livelli comuni a tutto il rullino, e mostra il rullino come un provino a contatto.
4. **Controlla ogni fotogramma nello Sviluppo**: la conversione è già fatta; ritocca geometria,
   rotazione o i cursori di base solo dove vuoi.
5. **Esporta** i DNG lineari e importali in Lightroom, oppure esporta TIFF o JPEG.

## Funzioni principali

### Libreria: il rullino come provino a contatto

![Libreria: un rullino intero come provino a contatto, con scelti, scartati e la scheda del fotogramma](docs/screenshots/library-dark.png)

Ogni rullino si vede a strisce da sei fotogrammi, come un provino a contatto. Segna i
fotogrammi da tenere (P) o da scartare (X), filtrali e vedi subito quali hanno un avviso (per
esempio un fotogramma non trovato nella scansione). Puoi togliere i fotogrammi importati per
sbaglio e rimisurare il rullino quando vuoi. Se in un rullino sembrano esserci due pellicole
diverse, l'app te lo dice e ti propone di dividerlo in due rullini.

### Dal negativo al positivo

![Confronto Negativo | Positivo sullo stesso fotogramma](docs/screenshots/preview-negative-positive.png)

<table>
<tr>
<td width="55%" valign="top">

La conversione lavora sui dati lineari del RAW, prima di ogni curva:

- **Campo piatto**: lo scatto del pannello senza pellicola corregge la luce non uniforme e la
  vignettatura del tuo banco.
- **Base della pellicola**: la maschera arancione si misura da sola sulla pellicola non
  esposta intorno ai fotogrammi, oppure dal tuo scatto di pellicola non esposta, e si toglie.
- **Livelli del rullino**: punti di nero e di bianco comuni a tutto il rullino, così ogni
  fotogramma ha la stessa conversione e i colori restano coerenti; le differenze di
  esposizione restano come erano, come in un RAW.
- **Profili pellicola**: Generic C-41 e Kodak Gold 200 (tutti e due ancora stime, non tarati
  su una tavola dei colori). Usa il profilo della pellicola che hai davvero usato.
- **Profilo di resa** *Neutro*, incorporato nel DNG; *Standard* e *Vivido* arriveranno in
  una prossima versione.

L'istogramma mostra quanta parte del fotogramma è sopra il bianco ma ancora **recuperabile**
nel DNG, e quanta è **persa**.

</td>
<td width="45%" valign="top">
<img src="docs/screenshots/panel-histogram-conversion.png" width="300" alt="Istogramma con le luci recuperabili e perse, e il pannello Conversion: profilo di resa, base della pellicola, campo piatto e livelli del rullino">
</td>
</tr>
</table>

### Geometria

<table>
<tr>
<td width="55%" valign="top">

Camera Oscura trova il fotogramma nella scansione e propone ritaglio, raddrizzamento,
prospettiva e curvatura; ogni correzione automatica ha la sua spunta per spegnerla. Puoi
anche ruotare, riflettere, impostare un angolo a mano e il margine dal bordo del fotogramma.

Oppure **ritagli a mano** (R): sposti, ridimensioni e giri il riquadro sulla scansione intera,
con proporzioni fisse, linee per comporre la foto e un righello per raddrizzarla. Il ritaglio
si può copiare su altri fotogrammi.

Nel DNG ritaglio, raddrizzamento, rotazione e riflessione sono **impostazioni, non pixel**:
nel file c'è tutta la scansione, bordi della pellicola compresi, e il ritaglio si cambia in
Lightroom. Togliendo la spunta *Solo fotogramma* nella finestra Esporta, anche JPEG e TIFF tengono i bordi.

</td>
<td width="45%" valign="top">
<img src="docs/screenshots/panel-geometry-light.png" width="290" alt="Pannello Geometry nel tema chiaro: ritaglio automatico, raddrizzamento, prospettiva, curvatura, rotazione, rifletti, angolo a mano e margine">
</td>
</tr>
</table>

### Regolazioni di base e grana

<table>
<tr>
<td width="50%" valign="top">
<img src="docs/screenshots/panel-basic.png" width="290" alt="Pannello Basic: bilanciamento del bianco, temperatura, tinta, esposizione, contrasto, luci, ombre, bianchi, neri, vividezza e saturazione">
</td>
<td width="50%" valign="top">

Il pannello **Base** ha gli stessi dieci cursori di Lightroom: temperatura, tinta,
esposizione, contrasto, luci, ombre, bianchi, neri, vividezza e saturazione, più un
bilanciamento dei canali per la conversione.

Nel DNG si scrivono come impostazioni di Lightroom con gli stessi numeri: in Lightroom
riparti da dove eri e puoi cambiare tutto. L'anteprima è stata misurata su Lightroom e ci si
avvicina, ma su alcune foto restano piccole differenze. Nei JPEG e nei TIFF le regolazioni si
applicano ai pixel.

L'unico effetto è la **grana** (quantità, dimensione, ruvidezza): nel DNG è un'impostazione
della grana di Lightroom, nei JPEG e nei TIFF si aggiunge ai pixel.

<img src="docs/screenshots/panel-effects.png" width="290" alt="Pannello Effects con i cursori della grana: quantità, dimensione e ruvidezza">

</td>
</tr>
</table>

### Prima e dopo

![Sviluppo nel tema chiaro "Tavolo Luminoso", con il confronto Prima | Dopo](docs/screenshots/develop-light.png)

*Prima | Dopo* confronta il fotogramma come importato con le tue regolazioni; *Negativo |
Positivo* mette la scansione accanto alla conversione. Cinque sfondi neutri non falsano i
colori, in tutti e due i temi.

### Dati del rullino e dei fotogrammi

<table>
<tr>
<td width="55%" valign="top">

Fotocamera, obiettivo, pellicola e ISO sono del rullino; data, ora, tempo di posa, diaframma,
focale, luogo e coordinate si possono dare a tutto il rullino o a un solo fotogramma. Si
scrivono nei file esportati (EXIF e XMP), così Lightroom li mostra e li fa cercare. I campi
vuoti non si scrivono.

</td>
<td width="45%" valign="top">
<img src="docs/screenshots/panel-roll-data.png" width="270" alt="Pannello Roll envelope con fotocamera, obiettivo, pellicola e ISO, e i dati del fotogramma: data, ora, tempo di posa e diaframma">
</td>
</tr>
</table>

### Esportazione

![Finestra Esporta: JPEG con la cornice pellicola, un'anteprima per fotogramma](docs/screenshots/export.png)

- **DNG lineare** (il formato principale): tutte le impostazioni di sviluppo restano
  modificabili in Lightroom.
- **TIFF 16 bit** (ProPhoto RGB) e **JPEG** (sRGB o Adobe RGB, quattro livelli di qualità),
  anche come JPEG in più accanto al DNG, con il lato lungo a scelta (2160 o 1080 px).
- Una **cornice pellicola** facoltativa per i JPEG: una striscia 35 mm per le foto 3:2 e
  panoramiche, una cornice da medio formato per le altre forme.
- Nomi dei file da un modello, e mai sovrascritti senza chiedere.

## Scaricare e installare

Requisiti: un PC a 64 bit con **Windows 10 o 11**. Non serve Python né altri programmi.

Con i due pannelli laterali della Libreria aperti la finestra chiede almeno circa 1364 px di
larghezza in italiano (1290 in inglese). Sugli schermi più stretti la Libreria tiene aperto un
pannello laterale alla volta (aprendone uno si chiude l'altro), mentre lo Sviluppo li tiene
tutti e due; funziona fino a 1366 × 768 al 125%, e le finestre Importa, Esporta e Impostazioni
scorrono.

Dalla pagina [Releases](https://github.com/Nebulus81/camera-oscura/releases) scarica uno dei due:

- `CameraOscura-<versione>-Setup.exe` — il programma di installazione: chiede i diritti di
  amministratore e installa il programma per tutti gli utenti in
  `C:\Program Files\Camera Oscura` (collegamento nel menu Start, disinstallazione).
- `CameraOscura-<versione>-Portable.zip` — la versione portatile: estrai lo zip dove vuoi (anche
  su una chiavetta) e avvia `Camera Oscura.exe`. Impostazioni e catalogo stanno in
  `%APPDATA%\CameraOscura` in tutte e due le versioni.

### Gli avvisi di Windows

Camera Oscura è un progetto open source indipendente e i suoi file non hanno la firma a
pagamento di Windows. Per questo Windows mostra uno o due avvisi, normali per i programmi
senza quella firma:

- **Controllo dell'account utente (sempre, con il programma di installazione).**
  L'installazione chiede i diritti di amministratore, quindi Windows chiede sempre
  "Consentire a questa app di un autore sconosciuto di apportare modifiche al dispositivo?",
  con **Autore: Sconosciuto**. Fai clic su **Sì** (Windows può chiedere la password di un
  amministratore). La versione portatile non chiede i diritti di amministratore e non mostra
  questa finestra.
- **SmartScreen (a volte, per i file scaricati da internet).** Prima di quella, la prima volta
  che apri un file scaricato da internet (il programma di installazione, o
  `Camera Oscura.exe` dello zip portatile), Windows può mostrare una finestra blu "Windows ha
  protetto il PC". Fai clic su **Ulteriori informazioni**, poi su **Esegui comunque**. Può
  anche non comparire.

Se vuoi essere sicuro che il file sia quello originale prima di dire sì, controllalo come
spiegato qui sotto.

### Controllare che il file sia originale

Ogni versione ha un file `SHA256SUMS.txt` e una firma (`.minisig`) per ogni file.

**SHA256** (in PowerShell, nella cartella del file scaricato):

```powershell
Get-FileHash .\CameraOscura-<versione>-Setup.exe -Algorithm SHA256
```

Al posto di `<versione>` scrivi la versione che hai scaricato, per esempio `0.2.0-beta.3`, qui
e nei comandi qui sotto.

Il valore deve essere uguale a quello scritto per quel file in `SHA256SUMS.txt`.

**minisign** (dimostra che i file vengono dall'autore): installa
[minisign](https://jedisct1.github.io/minisign/), metti i file `.minisig` accanto a quelli
scaricati e scrivi:

```powershell
minisign -Vm CameraOscura-<versione>-Setup.exe -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
minisign -Vm CameraOscura-<versione>-Portable.zip -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
minisign -Vm SHA256SUMS.txt -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
```

La chiave pubblica del progetto è:

```
RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
```

Dalla 0.2.0-beta.1 i file sono firmati con questa chiave. I file della 0.1.0 sono firmati con la
chiave precedente, `RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9`: per controllarli usa quella.

"Signature and comment signature verified" vuol dire che il file è originale.

## Avviare dal codice sorgente

Serve Python 3.11 o successivo.

```powershell
git clone https://github.com/Nebulus81/camera-oscura.git
cd camera-oscura
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .[dev]
.venv\Scripts\python.exe -m camera_oscura.ui
```

Test: `.venv\Scripts\python.exe -m pytest -m "not slow"`. I test che usano scansioni vere si
saltano se le scansioni non ci sono. Come si crea l'installer: `packaging/README.md`.

Facoltativo: il nuovo motore di calcolo Rust (Impostazioni › Avanzate, spento di partenza) richiede Rust e maturin:
`.venv\Scripts\python.exe scripts\build_rust.py`. Senza, si usa Python.

## Alternative

Se vuoi più controllo sulla conversione, guarda **NegPy** e **FreeCCR**: sono strumenti open
source più tecnici per convertire i negativi.

## Licenza

- Codice del programma: **GNU GPL v3.0 o successive** (`LICENSE`). Copyright © 2026
  Marco Duranti.
- Design (token dei colori dei temi in `docs/design/`, icona dell'app, immagine della cornice) e le schermate in
  `docs/screenshots` (foto di Marco Duranti): **CC BY-NC-ND 4.0**, vedi `LICENSE-DESIGN.md`.
- Caratteri tipografici: SIL Open Font License 1.1. Altre librerie: vedi
  `THIRD_PARTY_NOTICES.md`.

Chi distribuisce una versione modificata deve dire chiaramente che è modificata e che non è
la Camera Oscura originale.

Kodak, Adobe, Lightroom e DNG sono marchi dei rispettivi proprietari, citati solo per
descrivere la compatibilità. Camera Oscura non è affiliata, approvata o sponsorizzata da loro.

Contributi, e soprattutto tarature di pellicole, sono benvenuti: vedi `CONTRIBUTING.md`.
