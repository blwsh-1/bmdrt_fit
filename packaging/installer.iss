; bmdrt_fit installer (Inno Setup 6) —— sidecar 分发版
; 编译：ISCC.exe packaging\installer.iss   或 packaging\build.bat installer
; 前提：先跑 packaging\build_sidecar.py，dist\bmdrt_fit_sidecar\ 存在。
;
; 为什么不是 bmdrt_fit.exe：PyInstaller 冻结 jax 会在 _MEIPASS 下
; DLL 初始化失败（见 docs/PACKAGING_PLAN.md §11），所以安装版同样用
; runtime\pythonw.exe + app\launcher.py 的 sidecar 形态。

#define AppName "bmdrt_fit"
#define AppVersion "0.1.0"
#define AppPublisher "blwsh-1"
#define AppLauncher "app\launcher.py"

[Setup]
; 升级靠 AppId 识别，永远不要改这个 GUID。
AppId={{B7E4C1D2-9A3F-4E68-8B57-2C0D9A6E4F31}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion={#AppVersion}

; 装到用户目录，免 UAC；允许命令行显式要管理员安装。
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
AllowNoIcons=yes

OutputDir=..\dist
OutputBaseFilename=bmdrt_fit_setup
; 放好图标后取消注释（ISCC 找不到文件会直接编译失败）：
; SetupIconFile=bmdrt_fit.ico
UninstallDisplayIcon={app}\runtime\pythonw.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
MinVersion=10.0

[Languages]
; Inno 6 默认不带简体中文 .isl；把 ChineseSimplified.isl 放进 Inno 的
; Languages\ 目录后再取消注释，并保留 english 作兜底。
; Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; 整个 sidecar 目录原样打包；portable.flag / data 不进安装包
; （安装模式由 installed.flag 切到 %LOCALAPPDATA%\bmdrt_fit）。
Source: "..\dist\bmdrt_fit_sidecar\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "portable.flag,data\*,installed.flag"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\{#AppLauncher}"""; WorkingDir: "{app}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\{#AppLauncher}"""; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\{#AppLauncher}"""; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 只清安装目录里的运行时残留；用户数据在 {localappdata}\bmdrt_fit，默认保留。
Type: filesandordirs; Name: "{app}\data"
Type: filesandordirs; Name: "{app}\logs"
Type: files; Name: "{app}\installed.flag"

[Code]
// 安装完成后写 installed.flag：launcher 据此把数据根切到 %LOCALAPPDATA%\bmdrt_fit，
// 与安装目录分离（升级/卸载不碰谱和拟合结果）。
procedure CurStepChanged(CurStep: TSetupStep);
var
  Lines: TStringList;
begin
  if CurStep = ssPostInstall then
  begin
    Lines := TStringList.Create;
    try
      Lines.Add('installed');
      Lines.SaveToFile(ExpandConstant('{app}\installed.flag'));
    finally
      Lines.Free;
    end;
  end;
end;

// 卸载时询问是否删除用户数据（谱、拟合结果、会话快照）。默认不删。
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{localappdata}\bmdrt_fit');
    if DirExists(DataDir) then
      if MsgBox('是否同时删除用户数据（导入的谱、拟合结果、会话快照）？' + #13#10 + DataDir,
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
