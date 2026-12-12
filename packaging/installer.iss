; Inno Setup 6: programma di installazione di Camera Oscura.
; Si compila da packaging\build.ps1 (che passa versione e cartelle), oppure a mano:
;   ISCC.exe /DAppVersion=0.2.0-beta.1 /DFileVersion=0.2.0.1 /DSourceDir="..\dist\Camera Oscura" /DOutputDir="..\release" packaging\installer.iss
; Le due versioni vengono da src\camera_oscura\version.py (python -m camera_oscura.version display|file).
; Senza firma a pagamento: all'avvio dell'installer Windows mostra sempre la finestra Controllo
; account utente con "Autore: sconosciuto" e, se il file viene da internet, può mostrare prima
; l'avviso SmartScreen (vedi README).

#ifndef AppVersion
  #error AppVersion mancante: compilare da packaging\build.ps1 o passare /DAppVersion e /DFileVersion
#endif
#ifndef FileVersion
  #error FileVersion mancante: compilare da packaging\build.ps1 o passare /DAppVersion e /DFileVersion
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\Camera Oscura"
#endif
#ifndef OutputDir
  #define OutputDir "..\release"
#endif

[Setup]
; AppId fisso: Windows riconosce gli aggiornamenti della stessa app (non cambiarlo mai)
AppId={{6F1C2B9E-4D3A-4E8B-9C71-2A5F0D8E3B47}
AppName=Camera Oscura
AppVersion={#AppVersion}
AppVerName=Camera Oscura {#AppVersion}
VersionInfoVersion={#FileVersion}
VersionInfoProductTextVersion={#AppVersion}
AppPublisher=Marco Duranti
AppCopyright=© 2026 Marco Duranti · GPL-3.0-or-later
DefaultDirName={autopf}\Camera Oscura
DefaultGroupName=Camera Oscura
DisableProgramGroupPage=yes
; sempre con l'amministratore, per tutti gli utenti, in Program Files
; (nessuna scelta "solo per me / per tutti")
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
LicenseFile=..\LICENSE
SetupIconFile=..\src\camera_oscura\resources\app_icon.ico
UninstallDisplayIcon={app}\Camera Oscura.exe
UninstallDisplayName=Camera Oscura {#AppVersion}
OutputDir={#OutputDir}
OutputBaseFilename=CameraOscura-{#AppVersion}-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; installazione e disinstallazione avvisano se Camera Oscura è aperta (mutex creato dall'app,
; ui/single_instance.py: INSTALLER_MUTEX; Global\ = anche nelle altre sessioni di Windows)
AppMutex=CameraOscuraRunning,Global\CameraOscuraRunning

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "italian"; MessagesFile: "compiler:Languages\Italian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; prima della copia: via i file del programma che la versione nuova non ha più (librerie tolte,
; moduli rinominati). _internal contiene solo il programma: preferenze e catalogo sono in %APPDATA%.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Camera Oscura"; Filename: "{app}\Camera Oscura.exe"
Name: "{group}\{cm:UninstallProgram,Camera Oscura}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Camera Oscura"; Filename: "{app}\Camera Oscura.exe"; Tasks: desktopicon

[Run]
; l'app parte con l'utente che ha avviato l'installer, NON come amministratore: preferenze e
; catalogo vanno nel suo %APPDATA%
Filename: "{app}\Camera Oscura.exe"; Description: "{cm:LaunchProgram,Camera Oscura}"; Flags: nowait postinstall skipifsilent runasoriginaluser

; La disinstallazione toglie solo il programma: preferenze e catalogo in %APPDATA%\CameraOscura
; restano (le foto e le modifiche dell'utente non si perdono mai).
