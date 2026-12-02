# Camera Oscura

**Converte le scansioni dei negativi fatte con una fotocamera digitale in file pronti per
Lightroom.**

*Mettici le scansioni dei tuoi negativi: ne esce un file pronto, come se l'avessi scattato in
RAW con la tua mirrorless.*

[Read in English](README.md)

![Sviluppo: un fotogramma con i pannelli dei dati del rullino, della conversione e delle regolazioni e la striscia](docs/screenshots/develop-dark.png)

Camera Oscura è un'app gratuita per Windows pensata per chi scansiona la pellicola con la
propria fotocamera digitale. Legge i RAW delle scansioni, corregge la luce del tuo banco,
toglie la maschera arancione e inverte il negativo, poi scrive un **DNG lineare** che in
Lightroom si comporta come un RAW: temperatura, tinta, esposizione, luci e gli altri cursori
funzionano anche lì.

È un'app di conversione, non un editor: ti dà un punto di partenza pulito e coerente per
tutto il rullino, e il ritocco creativo si fa dopo, in Lightroom (o in qualunque programma
che legge i DNG). Se ti servono solo i JPEG, le regolazioni di base ci sono comunque.

Tutto resta sul tuo computer: nessun account, nessun cloud, nessuna connessione.
L'interfaccia è in italiano e in inglese, con un tema scuro e uno chiaro.

*Le schermate mostrano l'interfaccia in inglese.*

## Come funziona

1. **Scansiona** i negativi con la fotocamera su un pannello luminoso, in RAW. Se puoi, fai
   anche uno scatto del pannello senza pellicola (il *campo piatto*) e uno di un pezzo di
   pellicola non esposta (la *base della pellicola*).
2. **Importa** la cartella delle scansioni: scegli la pellicola e, per ogni sessione di
   scansione, gli scatti del campo piatto e della base, se li hai.
3. Camera Oscura **misura il rullino**: trova ogni fotogramma nella scansione, il colore della
   base e livelli comuni a tutto il rullino, e mostra il rullino come un provino a contatto.
4. **Controlla ogni fotogramma nello Sviluppo**: la conversione è già fatta; ritocca ritaglio,
   rotazione o i cursori di base solo dove vuoi.
5. **Esporta** i DNG lineari e importali in Lightroom, oppure esporta TIFF o JPEG.

## Funzioni principali

### Libreria: il rullino come provino a contatto

![Libreria: un rullino intero come provino a contatto, con scelti, scartati e la scheda del fotogramma](docs/screenshots/library-dark.png)

Ogni rullino si vede a strisce da sei fotogrammi, come un provino a contatto. Segna i
fotogrammi da tenere (P) o da scartare (X), filtrali e vedi subito quali hanno un avviso (per
esempio un fotogramma non trovato nella scansione).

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
- **Profilo di resa** *Neutro*, incorporato nel DNG; *Standard* e *Vivido* sono previsti per
  la versione 0.2.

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
- Una **cornice pellicola** facoltativa per i JPEG.
- Nomi dei file da un modello, e mai sovrascritti senza chiedere.

## Scaricare e installare

Requisiti: un PC a 64 bit con **Windows 10 o 11**. Non serve Python né altri programmi.

Limite noto della versione 0.1: la finestra chiede almeno circa 1269 px di larghezza in
italiano (1223 in inglese) con i pannelli laterali della Libreria aperti. Sugli schermi più
stretti (per esempio 1366 px al 125%) chiudi un pannello laterale. Da migliorare nella versione
0.2.

Dalla pagina [Releases](https://github.com/Nebulus81/camera-oscura/releases) scarica uno dei due:

- `CameraOscura-0.1.0-Setup.exe` — il programma di installazione: chiede i diritti di
  amministratore e installa il programma per tutti gli utenti in
  `C:\Program Files\Camera Oscura` (collegamento nel menu Start, disinstallazione).
- `CameraOscura-0.1.0-Portable.zip` — la versione portatile: estrai lo zip dove vuoi (anche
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
Get-FileHash .\CameraOscura-0.1.0-Setup.exe -Algorithm SHA256
```

Il valore deve essere uguale a quello scritto per quel file in `SHA256SUMS.txt`.

**minisign** (dimostra che i file vengono dall'autore): installa
[minisign](https://jedisct1.github.io/minisign/), metti i file `.minisig` accanto a quelli
scaricati e scrivi:

```powershell
minisign -Vm CameraOscura-0.1.0-Setup.exe -P RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9
minisign -Vm CameraOscura-0.1.0-Portable.zip -P RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9
minisign -Vm SHA256SUMS.txt -P RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9
```

La chiave pubblica del progetto è:

```
RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9
```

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
