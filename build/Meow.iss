#define Meow "喵喵小助手"
#define Version "1.2.3"
[Setup]
#ifdef SANDBOX
AppId=MeowAssistant.Desktop.Sandbox.0D36DE76
AppName={#Meow}（安装测试）
DefaultDirName={#SourcePath}\..\qa\app-test
OutputBaseFilename=QA-setup
#else
AppId=MeowAssistant.Reader.A5B2F82C
AppName={#Meow}（独立版）
DefaultDirName={localappdata}\Programs\MeowAssistantReader
OutputBaseFilename=MeowAssistant-1.2.3-Setup-x64
#endif
AppVersion={#Version}
VersionInfoVersion={#Version}
AppVerName={#Meow} {#Version}（独立版）
VersionInfoDescription={#Meow}独立安装程序
#ifndef SANDBOX
AppMutex=Local\MeowAssistant.Running.5EA8266D
#endif
SetupMutex=Local\MeowAssistant.Setup.5EA8266D
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\install
InfoBeforeFile=安装前请读.txt
SetupIconFile=payload\yylogs\resources\yylogs.ico
UninstallDisplayIcon={app}\{#Meow}.exe
#ifdef SANDBOX
Uninstallable=no
CreateUninstallRegKey=no
#else
Uninstallable=yes
CreateUninstallRegKey=yes
#endif
DisableProgramGroupPage=yes
DisableDirPage=yes
DisableReadyPage=no
UsePreviousTasks=no
CloseApplications=no
RestartApplications=no
AllowNoIcons=yes
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no
DisableWelcomePage=no
UsePreviousAppDir=yes
UsePreviousGroup=no
[Languages]
Name: "zh_cn"; MessagesFile: "compiler:Default.isl,ChineseSimplified.isl"
[Messages]
WelcomeLabel1=欢迎安装喵喵小助手
WelcomeLabel2=实时采集正在等待 YYLOGS 更新。%n%n当前 Win64rh 版本可以先导入已有战报和竞速榜单。实时统计、Buff 和双猫转镜需要兼容的 YYLOGS 本机输出。%n%n安装包不含采集引擎。只为当前用户安装，卸载时保留个人数据。
FinishedLabel=安装完成。打开「数据来源」可以查看导入结果和收件夹位置。%n%n在「战斗助手」查看战斗统计、Buff 和妙算镜位是否收到。
[Tasks]
#ifndef SANDBOX
Name: "desktopicon"; Description: "在桌面创建喵喵小助手快捷方式"; GroupDescription: "快捷方式"
#endif
#ifndef SANDBOX
Name: "migrate"; Description: "复制本机已有的战报、榜单和可用设置，保留原件"; GroupDescription: "历史数据"; Check: HasHistory
#endif
[InstallDelete]
; Only exact matches from the previous desktop release, never user settings or reports.
Type: files; Name: "{app}\Build-Shield.cmd"; Check: PreviousFile('Build-Shield.cmd', '53d5bd4e3fc60e02c09bc023efb270a6d67410a3c6d490de17a6b3c5408b44ac')
Type: files; Name: "{app}\Build-Text.cmd"; Check: PreviousFile('Build-Text.cmd', '4512b87e3b4fa692fdf8d4b94fdf8106edcf8a0f07bde7db5dca2c27e63f44f6')
Type: files; Name: "{app}\MeowText.cpp"; Check: PreviousFile('MeowText.cpp', '44c1696dd1098036c6ac1c867c33c85c935139ff14f9182b0c6a409a357baf04')
Type: files; Name: "{app}\MeowText.exe"; Check: PreviousFile('MeowText.exe', '7aac050007f9d824b60b99340851b02ac597630893f67d7cbcb0ec75c2eecaca')
Type: files; Name: "{app}\ShieldReader.cpp"; Check: PreviousFile('ShieldReader.cpp', '219a3f76b1d656f353038d8f263878632be7377728f0aa268434c46498b72854')
Type: files; Name: "{app}\ShieldReader.exe"; Check: PreviousFile('ShieldReader.exe', '1c9d07e4f0751bf4354740d901179b388e193a0ad9e964401a0dddcda2e6e76a')
Type: files; Name: "{app}\yylogs\damage_journal.py"; Check: PreviousFile('yylogs\damage_journal.py', '220a9d0a6d18c42a5e8722adde530ce4714f906106e4615a2662b15b9ea8aa35')
Type: files; Name: "{app}\yylogs\gear.py"; Check: PreviousFile('yylogs\gear.py', '5aa7b7adad16408894baf00ece4ba5574f485ee770d7b29d8ace376786454e31')
Type: files; Name: "{app}\yylogs\gear_auto.py"; Check: PreviousFile('yylogs\gear_auto.py', 'd18cb528c71b0db6cdebd07577c54e13c625a920e7eebc31c1582fcde3e65446')
Type: files; Name: "{app}\yylogs\gear_capture.py"; Check: PreviousFile('yylogs\gear_capture.py', 'e88ebf92ab4212d7ee51186e8e7727ff4b393f5992e8eec8e483a83535bd3bf9')
Type: files; Name: "{app}\yylogs\gear_ocr.py"; Check: PreviousFile('yylogs\gear_ocr.py', '0e18f5f16456b3e44d27ebc0df9bacdf428f3ed1c8e95dc803e51312f8784929')
Type: files; Name: "{app}\yylogs\gear_score.py"; Check: PreviousFile('yylogs\gear_score.py', '277896ef4680484b618aa0821aea7407dcd6c81d5e6bd469271a3489fc47e463')
Type: files; Name: "{app}\yylogs\gear_view.py"; Check: PreviousFile('yylogs\gear_view.py', 'fe4b02171efe3706eeb619d984d32bf55b38c5d378ece258854f6db8bc7e4bec')
Type: files; Name: "{app}\yylogs\journal_views.py"; Check: PreviousFile('yylogs\journal_views.py', 'd7b4e818477562439caa0af6fb55b377b72990b90e02d74cb56097575b45198a')
Type: files; Name: "{app}\yylogs\local_text.py"; Check: PreviousFile('yylogs\local_text.py', 'f5f26d57fa6f2cf41461244fdb051e6cd52e642c525793470952ab306f336be0')
Type: files; Name: "{app}\yylogs\ocr_session.py"; Check: PreviousFile('yylogs\ocr_session.py', 'ee40b7042419236861349339bc3090aa5ee36c0044552503551587b7f0fe4d84')
Type: files; Name: "{app}\yylogs\screen_read.py"; Check: PreviousFile('yylogs\screen_read.py', '9382dc8d816aa8a040400bef605269c9e9c3ee3b6fa3da77f86bd29adbda90f6')
Type: files; Name: "{app}\yylogs\shield_reader.py"; Check: PreviousFile('yylogs\shield_reader.py', 'bbd8b77633a79df12edb217c5008deb1ee9ba849e7337869e0f32bb378df676b')
Type: files; Name: "{app}\yylogs\shield_setup.py"; Check: PreviousFile('yylogs\shield_setup.py', '832b159c8b17f2c08a7beb6192f45fee1f4e7e3eb35a5d4dbe2bc7871ddda03f')
Type: files; Name: "{app}\yylogs\shield_window.py"; Check: PreviousFile('yylogs\shield_window.py', 'b9933ae6185bb77f4ba01ad64c2f96ad0ffcc6b010e4ff43d737b8a66f8f83c7')
Type: files; Name: "{app}\yylogs\tier120\牵丝玉.json.gz"; Check: PreviousFile('yylogs\tier120\牵丝玉.json.gz', 'f1f6f739927da7fb15d95da7ebffe3365b7304fab8054d9f64246bc3513ca563')
Type: files; Name: "{app}\yylogs\tier120\牵丝翊.json.gz"; Check: PreviousFile('yylogs\tier120\牵丝翊.json.gz', '950851542c859f6b01a8ae4e2fd25c64814da3818b05940310616ca3f4b3ae06')
Type: files; Name: "{app}\yylogs\tier120\牵丝霖.json.gz"; Check: PreviousFile('yylogs\tier120\牵丝霖.json.gz', '599ec249019406034372600f98d03108bf69927a6b84aee998f76fea6eb8c09e')
Type: files; Name: "{app}\yylogs\tier120\破竹尘.json.gz"; Check: PreviousFile('yylogs\tier120\破竹尘.json.gz', '3660fddc8f2f6b48cb79d0e4b8f5baa9e1e3a8a6247e5d3c197b34f5667239b1')
Type: files; Name: "{app}\yylogs\tier120\破竹樽.json.gz"; Check: PreviousFile('yylogs\tier120\破竹樽.json.gz', '29ac6c14b0ba4f3229365ad31bbd18978eec07eaa394f56efdf19b3a6ca31b75')
Type: files; Name: "{app}\yylogs\tier120\破竹风.json.gz"; Check: PreviousFile('yylogs\tier120\破竹风.json.gz', 'c6bd549d04e42f535c7d6d4bc22693614d0b61392b3bbec640101e99919622c3')
Type: files; Name: "{app}\yylogs\tier120\破竹鸢.json.gz"; Check: PreviousFile('yylogs\tier120\破竹鸢.json.gz', 'c6d586703ac63a640725426e729335e6cae622ac97570da2652684395bfa5124')
Type: files; Name: "{app}\yylogs\tier120\裂石威.json.gz"; Check: PreviousFile('yylogs\tier120\裂石威.json.gz', 'fa057fc245360389e31fe02234649d8e17f7242fb91676f64ee10032de449124')
Type: files; Name: "{app}\yylogs\tier120\裂石钧.json.gz"; Check: PreviousFile('yylogs\tier120\裂石钧.json.gz', 'd95e0a10947dc6bf4dfe90929e6707c2d47531a1685561a7d03cf00f7f39755c')
Type: files; Name: "{app}\yylogs\tier120\裂石霄.json.gz"; Check: PreviousFile('yylogs\tier120\裂石霄.json.gz', 'fe1684dc967126ac1cdffc377039806522257873a4df72f3697b68566161c586')
Type: files; Name: "{app}\yylogs\tier120\鸣金霆.json.gz"; Check: PreviousFile('yylogs\tier120\鸣金霆.json.gz', '57266dacd87e971abea427d3d07b20fd76f99c150c27cab741a4f9b88648100f')
Type: files; Name: "{app}\yylogs\visible_stats.py"; Check: PreviousFile('yylogs\visible_stats.py', 'e388c2397ed1064c8bd5d4decb3f37cd834cada709e2f4f27a29cc48c0f9007b')
Type: files; Name: "{app}\yylogs\visible_view.py"; Check: PreviousFile('yylogs\visible_view.py', 'db3f4750d1d3dc7e6c23f646dd6f0f07c8c2dabd58e2198ed8b8eec803759343')
Type: dirifempty; Name: "{app}\yylogs\tier120"

[Files]
Source: "payload\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#ifndef SANDBOX
[Icons]
Name: "{userprograms}\{#Meow}（独立版）"; Filename: "{app}\{#Meow}.exe"; WorkingDir: "{app}"; AppUserModelID: MeowAssistant.Desktop
Name: "{userdesktop}\{#Meow}（独立版）"; Filename: "{app}\{#Meow}.exe"; WorkingDir: "{app}"; Tasks: desktopicon; AppUserModelID: MeowAssistant.Desktop
[Run]
Filename: "{app}\{#Meow}.exe"; Description: "打开喵喵小助手"; Flags: postinstall nowait skipifsilent
#endif
[Code]
function PreviousFile(relative: String; expected: String): Boolean;
var name: String;
begin
  Result := False;
  name := ExpandConstant('{app}\') + relative;
  if not FileExists(name) then Exit;
  try
    Result := CompareText(GetSHA256OfFile(name), expected) = 0;
  except
    Result := False;
  end;
end;

#ifndef SANDBOX
function HasHistory: Boolean;
var local: String;
begin
  local := GetEnv('LOCALAPPDATA');
  Result := (not FileExists(local + '\MeowAssistant\migration.json')) and
    (DirExists(local + '\战鉴\logs_research') or FileExists(local + '\战鉴\storage.json') or
     DirExists(local + '\YYLOGS\logs_research') or FileExists(local + '\YYLOGS\storage.json') or
     DirExists(local + '\ZhanJian\logs_research') or FileExists(local + '\ZhanJian\storage.json') or
     FileExists(local + '\YanyunRankBoard2\cache.json') or FileExists(local + '\YanyunRankBoard2\dps_board.json') or
     (ExpandConstant('{param:PREVPREFS|}') <> ''));
end;
procedure CurStepChanged(CurStep: TSetupStep);
var previous, args: String;
    code: Integer;
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('migrate') and HasHistory then begin
    WizardForm.StatusLabel.Caption := '正在校验并复制历史战报和榜单…';
    args := '--migrate';
    previous := ExpandConstant('{param:PREVPREFS|}');
    if (previous <> '') and (Pos('"', previous) = 0) and (Copy(previous, 2, 2) = ':\') and DirExists(previous) then
      args := args + ' --previous-settings "' + RemoveBackslashUnlessRoot(previous) + '"';
    if not Exec(ExpandConstant('{app}\{#Meow}.exe'),args,ExpandConstant('{app}'),SW_HIDE,ewWaitUntilTerminated,code) then code := 101;
    Log('Import exit code ' + IntToStr(code));
    if (code <> 0) and (not WizardSilent) then
      MsgBox('历史数据未全部导入，原始文件已保留。打开「数据来源」可以重新扫描。',mbInformation,MB_OK);
  end;
end;

#endif
