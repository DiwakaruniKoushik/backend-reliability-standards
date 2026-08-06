; SLIKWORKS Runner installer.
;
; Per-user by default (PrivilegesRequired=lowest) so an engineer can install it
; without an administrator. They can still elevate for an all-users install.
;
; Upgrade safety rests on one property: the installer only ever writes {app}.
; All user state -- the pairing token, logs, scratch decks -- lives under
; {localappdata}, so an upgrade physically cannot damage it.
;
; NOTE: LTspice is NOT bundled and never will be. It is Analog Devices' binary
; and not ours to redistribute; the runner finds the one already installed.

#define AppName        "SLIKWORKS Runner"
; Overridable so an upgrade can be built without editing this file:
;   ISCC /DAppVersion=1.0.1 packaging\runner_installer.iss
#ifndef AppVersion
  #define AppVersion   "1.0.0"
#endif
#define AppPublisher   "SafeLink Innovations"
#define AppExeName     "SlikworksRunner.exe"
#define DataDirName    "SlikworksRunner"

[Setup]
; NEVER change AppId -- it is the identity Windows uses to recognise an
; existing install and upgrade in place instead of adding a second entry.
AppId={{3F8A1D42-96C7-4B15-8E23-6A0D5C7B9E41}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\SlikworksRunner
DefaultGroupName=SLIKWORKS
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExeName}
OutputDir=Output
OutputBaseFilename=SlikworksRunner-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
; On upgrade, reuse the previous directory instead of asking again.
DisableDirPage=auto
DisableProgramGroupPage=yes
; Offer to close a running SlikworksRunner.exe rather than failing on a locked
; file -- the runner is meant to be running all day, so this is the normal case.
CloseApplications=yes
CloseApplicationsFilter=*.exe
RestartApplications=no
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

; No [Tasks] startup entry, deliberately. An "unchecked" task still got selected
; during a /VERYSILENT install of FaultLab's runner, registering autostart
; nobody agreed to. Autostart is opt-in through exactly one explicit path:
;   SlikworksRunner.exe --install-startup   (or the tray menu)

[Files]
Source: "..\dist\SlikworksRunner\*"; DestDir: "{app}"; \
    Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"

; NO [Run] SECTION, DELIBERATELY.
;
; A "Start it now" entry with `postinstall nowait skipifsilent` still launched
; the runner under /VERYSILENT -- measured twice, with the flags on one line and
; across continuations. A silent deployment would then start a tray app and pop
; a Tk pairing dialog onto an unattended machine, which is exactly what silent
; is supposed to prevent.
;
; The cost is one extra click: after installing, the user starts SLIKWORKS
; Runner from the Start Menu, and it opens the pairing window itself because it
; is not yet paired. That is a worse first ten seconds and a better installer.

[Code]
function InstalledVersion(): String;
var
  Key: String;
begin
  Result := '';
  Key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\' +
         '{3F8A1D42-96C7-4B15-8E23-6A0D5C7B9E41}_is1';
  if not RegQueryStringValue(HKCU, Key, 'DisplayVersion', Result) then
    if not RegQueryStringValue(HKLM, Key, 'DisplayVersion', Result) then
      Result := '';
end;

function InitializeSetup(): Boolean;
var
  Prev: String;
  PrevPacked, ThisPacked: Int64;
begin
  Result := True;
  Prev := InstalledVersion();
  if Prev = '' then
    Exit;                       { clean install }

  { Never prompt during an unattended run: /SILENT /SUPPRESSMSGBOXES answers a
    generic Yes/No box with No, which would silently abort every automated
    reinstall. A silent caller has already decided. }
  if WizardSilent() then
    Exit;

  { Compare as PACKED versions, never as strings: lexically '0.10.0' sorts
    BELOW '0.9.0', which would silently mistake an upgrade for a downgrade. }
  if not StrToVersion(Prev, PrevPacked) then
    Exit;                       { unparseable -- treat as an upgrade }
  StrToVersion('{#AppVersion}', ThisPacked);

  if ComparePackedVersion(PrevPacked, ThisPacked) = 0 then
    Result := MsgBox('{#AppName} {#AppVersion} is already installed.' + #13#10#13#10 +
                     'Reinstall it? Your pairing is kept either way.',
                     mbConfirmation, MB_YESNO) = IDYES
  else if ComparePackedVersion(PrevPacked, ThisPacked) > 0 then
    { NB: never start a line with #13 -- ISPP parses a leading '#' as a
      preprocessor directive, not as a Pascal character literal. }
    Result := MsgBox('A NEWER version of {#AppName} (' + Prev + ') is already ' +
                     'installed.' + #13#10#13#10 +
                     'Downgrading to {#AppVersion} is not recommended. Continue?',
                     mbError, MB_YESNO) = IDYES;
  { An older version present: upgrade in place, silently. }
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;

  // Remove an autostart shortcut created by --install-startup. It lives outside
  // the install directory, so nothing else would clean it up.
  // (Use // here, not a brace comment: a '}' inside one would end it early.)
  DeleteFile(ExpandConstant('{userstartup}\{#AppName}.lnk'));

  DataDir := ExpandConstant('{localappdata}\{#DataDirName}');
  if not DirExists(DataDir) then
    Exit;
  if MsgBox('Also delete {#AppName} data?' + #13#10#13#10 +
            DataDir + #13#10#13#10 +
            'This removes the pairing -- you would need a new pairing code from ' +
            'the SLIKWORKS web app -- along with logs and scratch files.' + #13#10#13#10 +
            'Choose No to keep it for a future reinstall.',
            mbConfirmation, MB_YESNO) = IDYES then
    DelTree(DataDir, True, True, True);
end;
