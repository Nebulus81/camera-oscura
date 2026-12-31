# Camera Oscura

**Dalle scansioni dei negativi fatte con la fotocamera a foto finite: un JPEG da condividere
o un DNG per Lightroom.**

*Mettici le scansioni dei tuoi negativi: ne esce un file pronto — un JPEG da condividere, o un
DNG da lavorare come un RAW della tua mirrorless.*

[Read in English](README.md)

![Sviluppo: un fotogramma con i pannelli dei dati del rullino, della conversione e delle regolazioni e la striscia](docs/screenshots/develop-dark.png)

Camera Oscura è un'app gratuita per Windows e Mac, che funziona senza internet, per chi scansiona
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

## Novità della 0.2

- **Versione per Mac**: per i Mac con Apple Silicon e macOS 15 o successivo.
- **Ritaglio a mano** (R): sulla scansione intera, con proporzioni fisse, linee per comporre e righello.
- **Due pellicole in un rullino**: l'app se ne accorge, ti mostra i due gruppi e divide il rullino in due.
- **Scartati nascosti**: un pulsante nella Libreria, e il provino mostra solo gli altri fotogrammi.
- **Più fotogrammi girati insieme**: li selezioni e li ruoti o li rifletti in un colpo solo.
- **Scansioni spostate**: indichi all'app la cartella nuova; scelte e modifiche restano.

![Ritaglio a mano: la scansione intera con il riquadro, una griglia per comporre la foto e la barra per scegliere proporzioni e linee](docs/screenshots/crop-by-hand.png)

![Finestra Split the Roll: i fotogrammi in due gruppi, con i pulsanti per spostare un fotogramma nell'altro gruppo](docs/screenshots/split-roll.png)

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

- Il **campo piatto**, il tuo scatto del pannello senza pellicola, corregge la luce non uniforme e la
  vignettatura del tuo banco.
- La maschera arancione della **base della pellicola** si misura da sola sulla pellicola non
  esposta intorno ai fotogrammi, oppure dal tuo scatto di pellicola non esposta, e si toglie.
- Con i **livelli del rullino**, i punti di nero e di bianco sono comuni a tutto il rullino, così ogni
  fotogramma ha la stessa conversione e i colori restano coerenti; le differenze di
  esposizione restano come erano, come in un RAW.
- Ci sono due **profili pellicola**, Generic C-41 e Kodak Gold 200 (tutti e due ancora stime, non tarati
  su una tavola dei colori). Usa il profilo della pellicola che hai davvero usato.
- Il **profilo di resa** *Neutro* è incorporato nel DNG; *Standard* e *Vivido* arriveranno in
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
<img src="docs/screenshots/panel-geometry-light.png" width="290" alt="Pannello Geometry nel tema chiaro: ritaglio automatico, raddrizzamento, margine, prospettiva e curvatura, poi ritaglio a mano, copia e incolla del ritaglio, angolo, righello, rotazione e Rifletti">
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

- In un **DNG lineare** (il formato principale) tutte le impostazioni di sviluppo restano
  modificabili in Lightroom.
- **TIFF 16 bit** (ProPhoto RGB) e **JPEG** (sRGB o Adobe RGB, quattro livelli di qualità),
  anche come JPEG in più accanto al DNG, con il lato lungo a scelta (2160 o 1080 px).
- Una **cornice pellicola** facoltativa per i JPEG: una striscia 35 mm per le foto 3:2 e
  panoramiche, una cornice da medio formato per le altre forme.
- Nomi dei file da un modello, e mai sovrascritti senza chiedere.

## Scaricare e installare

### Requisiti

| Computer | Che cosa serve |
|---|---|
| Windows | Un PC a 64 bit con Windows 10 o 11 |
| Mac | Un Mac con Apple Silicon (M1 o successivo) e macOS 15 o successivo. I Mac con processore Intel non sono supportati |

Non serve Python né altri programmi.

### Quale file scaricare

Tutti i file sono nella pagina [Releases](https://github.com/Nebulus81/camera-oscura/releases).

| File | Che cos'è | Istruzioni |
|---|---|---|
| `CameraOscura-<versione>-Setup.exe` | Windows, programma di installazione | [Windows](#windows) |
| `CameraOscura-<versione>-Portable.zip` | Windows, versione portatile: funziona senza installazione, anche da una chiavetta | [Windows](#windows) |
| `CameraOscura-<versione>-macOS-arm64.dmg` | Mac | [Mac](#mac) |

Nei nomi dei file e nei comandi qui sotto, al posto di `<versione>` va la versione che hai
scaricato, per esempio `0.2.0`.

### Dimensioni dello schermo

Con i due pannelli laterali della Libreria aperti la finestra chiede almeno circa 1364 px di
larghezza in italiano (1290 in inglese). Sugli schermi più stretti la Libreria tiene aperto un
pannello laterale alla volta (aprendone uno si chiude l'altro), mentre lo Sviluppo li tiene
tutti e due; funziona fino a 1366 × 768 al 125%, e le finestre Importa, Esporta e Impostazioni
scorrono.

## Windows

Se vuoi essere sicuro che il file sia quello originale prima di aprirlo, comincia da
[Verificare il file su Windows](#verificare-il-file-su-windows).

### Installare su Windows

Con il programma di installazione:

1. Apri `CameraOscura-<versione>-Setup.exe`.
2. Windows mostra uno o due avvisi, normali per i programmi senza una firma a pagamento:
   1. Se una finestra blu dice "Windows ha protetto il PC", fai clic su **Ulteriori informazioni**,
      poi su **Esegui comunque**. Compare solo a volte, per i file scaricati da internet.
   2. Quando Windows chiede "Consentire a questa app di un autore sconosciuto di apportare modifiche
      al dispositivo?", con **Autore: Sconosciuto**, fai clic su **Sì**. Questa finestra compare
      sempre, perché l'installazione chiede i diritti di amministratore; Windows può chiedere la
      password di un amministratore.
3. Segui l'installazione. Il programma va in `C:\Program Files\Camera Oscura`, per tutti gli utenti,
   con un collegamento nel menu Start.

Con la versione portatile:

1. Estrai `CameraOscura-<versione>-Portable.zip` dove vuoi, anche su una chiavetta.

La versione portatile non chiede i diritti di amministratore.

### Primo avvio su Windows

1. Apri l'app:
   - se hai usato il programma di installazione, apri **Camera Oscura** dal menu Start;
   - se usi la versione portatile, apri `Camera Oscura.exe` nella cartella che hai estratto.
2. Con la versione portatile, la prima volta può comparire la finestra blu "Windows ha protetto il
   PC". Fai clic su **Ulteriori informazioni**, poi su **Esegui comunque**.

Gli avvisi compaiono perché Camera Oscura è un progetto open source indipendente e i suoi file non
hanno la firma a pagamento di Windows.

### Aggiornare su Windows

1. Chiudi Camera Oscura.
2. Installa la nuova versione:
   - con il programma di installazione, apri il nuovo `Setup.exe`: sostituisce la versione di prima;
   - con la versione portatile, estrai il nuovo file in una cartella nuova e cancella quella vecchia.

Rullini, modifiche e impostazioni restano.

### Disinstallare da Windows

1. Chiudi Camera Oscura.
2. Togli il programma:
   - se hai usato il programma di installazione, apri **Disinstalla Camera Oscura** dal menu Start;
   - se usi la versione portatile, cancella la sua cartella.
3. Se vuoi togliere tutto, cancella anche la cartella `%APPDATA%\CameraOscura`: contiene le
   impostazioni e il catalogo di tutte e due le versioni.

Le tue scansioni non si toccano mai.

### Verificare il file su Windows

Ogni versione ha un file `SHA256SUMS.txt` e una firma (`.minisig`) per ogni file. Il primo controllo
dice che il file è arrivato intero, il secondo che viene dall'autore.

1. Scarica `SHA256SUMS.txt` e i file `.minisig` nella stessa cartella del file scaricato.
2. Apri PowerShell in quella cartella e calcola il valore SHA-256:

   ```powershell
   Get-FileHash .\CameraOscura-<versione>-Setup.exe -Algorithm SHA256
   ```

3. Confrontalo con quello scritto per quel file in `SHA256SUMS.txt`: devono essere uguali.
4. Installa [minisign](https://jedisct1.github.io/minisign/) e controlla le firme dei file che hai
   scaricato:

   ```powershell
   minisign -Vm CameraOscura-<versione>-Setup.exe -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
   minisign -Vm CameraOscura-<versione>-Portable.zip -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
   minisign -Vm SHA256SUMS.txt -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
   ```

5. "Signature and comment signature verified" vuol dire che il file è originale.

Per la versione 0.1.0 usa la [chiave precedente](#chiave-pubblica).

## Mac

La versione per Mac fa le stesse cose di quella per Windows. Manca solo il motore di calcolo Rust,
facoltativo: i calcoli li fa Python.

Se vuoi essere sicuro che il file sia quello originale prima di aprirlo, comincia da
[Verificare il file sul Mac](#verificare-il-file-sul-mac).

### Installare sul Mac

1. Apri il file `.dmg` scaricato.
2. Trascina **Camera Oscura** su **Applicazioni**. Fallo prima di aprire l'app: non avviarla dalla
   finestra del `.dmg`.

### Primo avvio sul Mac

1. Apri **Camera Oscura** da Applicazioni. La prima volta macOS la ferma con l'avviso "Camera
   Oscura.app non è stata aperta" e scrive che Apple non è in grado di verificare che non contenga
   malware.
2. Fai clic su **Fine**, non su **Sposta nel Cestino**.
3. Apri **Impostazioni di Sistema › Privacy e sicurezza** e scorri fino al messaggio su Camera
   Oscura.
4. Fai clic su **Apri comunque**, poi conferma con la password.
   - Il pulsante resta lì per circa un'ora dopo l'avviso.
   - Se non lo vedi, apri di nuovo l'app.

Da quel momento l'app si apre normalmente.

L'avviso compare perché Camera Oscura è un progetto open source indipendente, senza l'account
sviluppatore a pagamento che serve per far controllare le app ad Apple: non vuol dire che nel file
sia stato trovato qualcosa.

### Aggiornare sul Mac

1. Chiudi Camera Oscura.
2. Apri il nuovo file `.dmg`, trascina **Camera Oscura** su **Applicazioni** e scegli
   **Sostituisci**.
3. Apri **Camera Oscura** da Applicazioni. Per la nuova copia l'avviso del primo avvio può tornare:
   se compare, ripeti i punti da 2 a 4 di [Primo avvio sul Mac](#primo-avvio-sul-mac).

Rullini, modifiche e impostazioni restano.

### Disinstallare dal Mac

1. Chiudi Camera Oscura.
2. Spostala da Applicazioni al Cestino.
3. Se vuoi togliere tutto, cancella anche la cartella `.config/CameraOscura` dentro la tua cartella
   Inizio: contiene le impostazioni e il catalogo. È nascosta: nel Finder premi ⌘⇧. per vederla.

Le tue scansioni non si toccano mai.

### Verificare il file sul Mac

Ogni versione ha un file `SHA256SUMS.txt` e una firma (`.minisig`) per ogni file. Il primo controllo
dice che il file è arrivato intero, il secondo che viene dall'autore.

1. Scarica `SHA256SUMS.txt` e i file `.minisig` nella stessa cartella del file scaricato.
2. Apri il Terminale in quella cartella e calcola il valore SHA-256:

   ```sh
   shasum -a 256 CameraOscura-<versione>-macOS-arm64.dmg
   ```

3. Confrontalo con quello scritto per quel file in `SHA256SUMS.txt`: devono essere uguali.
4. Installa [minisign](https://jedisct1.github.io/minisign/) e controlla le firme:

   ```sh
   minisign -Vm CameraOscura-<versione>-macOS-arm64.dmg -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
   minisign -Vm SHA256SUMS.txt -P RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
   ```

5. "Signature and comment signature verified" vuol dire che il file è originale.

## Chiave pubblica

La chiave pubblica del progetto, già scritta nei comandi qui sopra, firma i file dalla 0.2.0-beta.1
in poi:

```
RWRbvhXBF/doNAGX5MF+CXSRJURBX7p05R5QqTlRjKfSWBsrbSaVofTk
```

I file della 0.1.0 sono firmati con la chiave precedente. Per controllarli usa questa nei comandi:

```
RWTYh1AmQ9J8vHdgALS9dg7pZIBN324vsOHKLu618js8rL3pCThSRRI9
```

## Avviare dal codice sorgente

Serve Python 3.11 o successivo. Come si creano i pacchetti: `packaging/README.md`.

### Codice sorgente su Windows

1. Scarica il codice e installa le librerie:

   ```powershell
   git clone https://github.com/Nebulus81/camera-oscura.git
   cd camera-oscura
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install -e .[dev]
   ```

2. Avvia l'app:

   ```powershell
   .venv\Scripts\python.exe -m camera_oscura.ui
   ```

3. Per eseguire i test (quelli che usano scansioni vere si saltano se le scansioni non ci sono):

   ```powershell
   .venv\Scripts\python.exe -m pytest -m "not slow"
   ```

4. Facoltativo: costruisci il nuovo motore di calcolo Rust (Impostazioni › Avanzate, spento di
   partenza). Richiede Rust e maturin; senza, si usa Python.

   ```powershell
   .venv\Scripts\python.exe scripts\build_rust.py
   ```

### Codice sorgente sul Mac

1. Scarica il codice e installa le librerie:

   ```sh
   git clone https://github.com/Nebulus81/camera-oscura.git
   cd camera-oscura
   python3 -m venv .venv
   .venv/bin/python -m pip install -e ".[dev]"
   ```

2. Avvia l'app:

   ```sh
   .venv/bin/python -m camera_oscura.ui
   ```

3. Per eseguire i test (quelli che usano scansioni vere si saltano se le scansioni non ci sono):

   ```sh
   .venv/bin/python -m pytest -m "not slow"
   ```

## Alternative

Se vuoi più controllo sulla conversione, guarda **NegPy** e **FreeCCR**: sono strumenti open
source più tecnici per convertire i negativi.

## Licenza

- Il codice del programma ha la licenza **GNU GPL v3.0 o successive** (`LICENSE`). Copyright © 2026
  Marco Duranti.
- Il design (token dei colori dei temi in `docs/design/`, icona dell'app, immagine della cornice) e le
  schermate in `docs/screenshots` (foto di Marco Duranti) hanno la licenza **CC BY-NC-ND 4.0**, vedi `LICENSE-DESIGN.md`.
- I caratteri tipografici hanno la SIL Open Font License 1.1. Per le altre librerie vedi
  `THIRD_PARTY_NOTICES.md`.

Chi distribuisce una versione modificata deve dire chiaramente che è modificata e che non è
la Camera Oscura originale.

Kodak, Adobe, Lightroom e DNG sono marchi dei rispettivi proprietari, citati solo per
descrivere la compatibilità. Camera Oscura non è affiliata, approvata o sponsorizzata da loro.

Contributi, e soprattutto tarature di pellicole, sono benvenuti: vedi `CONTRIBUTING.md`.
