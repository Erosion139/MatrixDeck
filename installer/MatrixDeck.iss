; MatrixDeck installer (Inno Setup 6). Built by build_installer.bat, which passes
; AppVersion, DistDir (the PyInstaller output) and SrcDir (the project folder).

#ifndef AppVersion
  #define AppVersion "1.7.0"
#endif
#ifndef SrcDir
  #define SrcDir ".."
#endif
#ifndef DistDir
  #define DistDir SrcDir + "\dist\MatrixDeck"
#endif

[Setup]
AppId={{8F3C2B71-5E4A-4C1B-9D57-2A6F0E3B9C14}
AppName=MatrixDeck
AppVersion={#AppVersion}
AppVerName=MatrixDeck {#AppVersion}
AppPublisher=MatrixDeck contributors
AppComments=LED Matrix and RGB keyboard control for the Framework Laptop 16
DefaultDirName={autopf}\MatrixDeck
DefaultGroupName=MatrixDeck
DisableProgramGroupPage=yes
PrivilegesRequired=admin
UsedUserAreasWarning=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputBaseFilename=MatrixDeck-Setup-{#AppVersion}
SetupIconFile={#SrcDir}\matrixdeck.ico
UninstallDisplayIcon={app}\MatrixDeck.exe
UninstallDisplayName=MatrixDeck
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; ask to close a running copy before installing / uninstalling
AppMutex=Local\MatrixDeckSingleInstance
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "autostart"; Description: "Start MatrixDeck with Windows (runs in the tray)"
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[InstallDelete]
; clear out the previous version's program files on upgrade (settings live in %APPDATA% and are kept)
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\MatrixDeck"; Filename: "{app}\MatrixDeck.exe"
Name: "{autodesktop}\MatrixDeck"; Filename: "{app}\MatrixDeck.exe"; Tasks: desktopicon

[Registry]
; same value the app's own "Start with Windows" checkbox uses, so the two stay in sync
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "MatrixDeck"; ValueData: """{app}\MatrixDeck.exe"" --minimized"; Tasks: autostart; Flags: uninsdeletevalue

[Run]
Filename: "{app}\MatrixDeck.exe"; Description: "Open MatrixDeck now"; Flags: nowait postinstall skipifsilent runasoriginaluser

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/IM MatrixDeck.exe /F"; Flags: runhidden; RunOnceId: "StopMatrixDeck"

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
begin
  { if autostart wasn't ticked, don't leave an older entry (e.g. from the run.bat version) pointing elsewhere }
  if (CurStep = ssPostInstall) and (not WizardIsTaskSelected('autostart')) then
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'MatrixDeck');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    { the app's own checkbox may have added this even if the installer didn't }
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'MatrixDeck');
    if (not UninstallSilent) and
       (MsgBox('Also delete your MatrixDeck settings (widget layout, display IDs, keyboard profiles)?',
               mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES) then
      DelTree(ExpandConstant('{userappdata}\MatrixDeck'), True, True, True);
  end;
end;
