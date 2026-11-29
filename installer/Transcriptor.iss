; Instalador de Transcriptor (Inno Setup 6)
; Se compila con installer\build.ps1 (que define AppVersion, StageDir y OutDir).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef StageDir
  #define StageDir "build\stage"
#endif
#ifndef OutDir
  #define OutDir "..\dist"
#endif

#define AppName "Transcriptor"

[Setup]
AppId={{3F8B2C71-5D4A-4E9B-A1C6-7E2D9B0F4A58}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Transcriptor
; PrivilegesRequired=lowest → se instala sin admin, en la carpeta del usuario
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutDir}
OutputBaseFilename=Transcriptor-Setup-{#AppVersion}
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\app\assets\icon.ico
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; Actualizaciones: reutilizar carpeta anterior y cerrar la app si está abierta
UsePreviousAppDir=yes
DisableDirPage=auto
CloseApplications=yes
; No reiniciar por Restart Manager: lo abre la sección [Run] (también en /SILENT)
RestartApplications=no
; El primer arranque descarga varios GB (PyTorch, modelos): avisar si hay poco espacio
ExtraDiskSpaceRequired=6000000000
MinVersion=10.0

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Messages]
spanish.WelcomeLabel2=Este asistente instalará [name/ver] en tu equipo.%n%nTranscriptor convierte audio y video en texto e identifica quién habla en cada momento. Todo se procesa en tu propio equipo.%n%nLa primera vez que lo abras descargará por sí mismo los componentes de inteligencia artificial (entre 1 y 4 GB según tu equipo). Solo ocurre una vez y necesitas internet.

[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el &Escritorio"; GroupDescription: "Accesos directos:"

[Files]
; Código de la app: siempre se actualiza
Source: "{#StageDir}\app\*"; DestDir: "{app}\app"; Flags: recursesubdirs createallsubdirs ignoreversion
; Python embebido: en una actualización no se pisa lo ya instalado (PyTorch, whisperx…)
; En la primera instalación (carpeta vacía) se copia todo con normalidad
Source: "{#StageDir}\python\*"; DestDir: "{app}\python"; Flags: recursesubdirs createallsubdirs onlyifdoesntexist

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app\app.py"""; WorkingDir: "{app}\app"; IconFilename: "{app}\app\assets\icon.ico"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app\app.py"""; WorkingDir: "{app}\app"; IconFilename: "{app}\app\assets\icon.ico"; Tasks: desktopicon

[Run]
; Sin skipifsilent → también se reabre tras actualizar en silencio desde la app
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app\app.py"""; WorkingDir: "{app}\app"; Description: "Abrir {#AppName} ahora"; Flags: nowait postinstall

[UninstallDelete]
; Lo que la app instala por su cuenta después (PyTorch, FFmpeg...) no lo conoce el instalador
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\ffmpeg"
Type: filesandordirs; Name: "{app}\app"
Type: dirifempty; Name: "{app}"

[Code]
const
  WEBVIEW2_URL = 'https://go.microsoft.com/fwlink/p/?LinkId=2124703';
  VCREDIST_URL = 'https://aka.ms/vs/17/release/vc_redist.x64.exe';
  WEBVIEW2_KEY = 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

var
  DownloadPage: TDownloadWizardPage;
  NeedWebView2, NeedVCRedist: Boolean;

function WebView2Installed(): Boolean;
var
  V: String;
begin
  Result :=
    (RegQueryStringValue(HKLM32, WEBVIEW2_KEY, 'pv', V) and (V <> '') and (V <> '0.0.0.0')) or
    (RegQueryStringValue(HKCU, WEBVIEW2_KEY, 'pv', V) and (V <> '') and (V <> '0.0.0.0'));
end;

function VCRedistInstalled(): Boolean;
var
  Installed: Cardinal;
begin
  Result := RegQueryDWordValue(HKLM64, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Installed', Installed)
            and (Installed = 1);
end;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage('Preparando tu equipo', 'Descargando componentes de Windows necesarios…', nil);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = wpReady then
  begin
    NeedWebView2 := not WebView2Installed();
    NeedVCRedist := not VCRedistInstalled();
    if NeedWebView2 or NeedVCRedist then
    begin
      DownloadPage.Clear;
      if NeedWebView2 then DownloadPage.Add(WEBVIEW2_URL, 'MicrosoftEdgeWebview2Setup.exe', '');
      if NeedVCRedist then DownloadPage.Add(VCREDIST_URL, 'vc_redist.x64.exe', '');
      DownloadPage.Show;
      try
        try
          DownloadPage.Download;
        except
          // Sin internet o bloqueado: se continúa, la app avisará si algo falta
          NeedWebView2 := False;
          NeedVCRedist := False;
          MsgBox('No se pudieron descargar algunos componentes de Windows (' + GetExceptionMessage + ').' + #13#10 +
                 'La instalación continuará; si la aplicación no abre, instala "Microsoft Edge WebView2 Runtime".',
                 mbInformation, MB_OK);
        end;
      finally
        DownloadPage.Hide;
      end;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  RC: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    if NeedWebView2 and FileExists(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe')) then
    begin
      WizardForm.StatusLabel.Caption := 'Instalando WebView2 (ventana de la aplicación)…';
      Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'), '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, RC);
    end;
    if NeedVCRedist and FileExists(ExpandConstant('{tmp}\vc_redist.x64.exe')) then
    begin
      WizardForm.StatusLabel.Caption := 'Instalando Visual C++ Runtime (pedirá permiso de administrador)…';
      ShellExec('runas', ExpandConstant('{tmp}\vc_redist.x64.exe'), '/install /quiet /norestart', '', SW_SHOW, ewWaitUntilTerminated, RC);
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{localappdata}\Transcriptor');
    if DirExists(DataDir) then
      if MsgBox('¿Quieres borrar también tu configuración y tu token de HuggingFace?' + #13#10 +
                '(Elige "No" si piensas volver a instalar Transcriptor.)', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
