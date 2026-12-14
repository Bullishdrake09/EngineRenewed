Unicode true
RequestExecutionLevel user
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
!include "WinVer.nsh"

!define NAME "EngineRenewed"
!define VERSION "1.1.0"
!define MODEL "Opal-35B-A3B-GQ.kryonix"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\EngineRenewed"
!ifdef TEST_ROOT
  !define DEST "${TEST_ROOT}\Installed"
  !define DESK "${TEST_ROOT}\Shortcuts"
  !define MENU "${TEST_ROOT}\Start"
!else
  !define DEST "$LOCALAPPDATA\Programs\EngineRenewed"
  !define DESK "$DESKTOP"
  !define MENU "$SMPROGRAMS"
!endif

Name "${NAME}"
OutFile "${TARGET}"
InstallDir "${DEST}"
ManifestDPIAware true
SetCompressor zlib
SetDatablockOptimize on
BrandingText "EngineRenewed"
ShowInstDetails nevershow
ShowUninstDetails nevershow
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "EngineRenewed"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileDescription" "EngineRenewed Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "EngineRenewed and its contributors"
!ifdef ICO
  !define MUI_ICON "${ICO}"
  !define MUI_UNICON "${ICO}"
!endif

Var ModelInfo
!define MUI_WELCOMEPAGE_TITLE "Install EngineRenewed"
!define MUI_WELCOMEPAGE_TEXT "Run an Opal inference server on your PC and connect your apps to its API.$\r$\n$\r$\n$ModelInfo$\r$\n$\r$\nSetup will install the app for your account and add shortcuts to your desktop and Start menu."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "EngineRenewed is installed"
!define MUI_FINISHPAGE_TEXT "Open EngineRenewed to configure and start the server. Keep the model file in its current location."
!define MUI_FINISHPAGE_RUN "$INSTDIR\EngineRenewed.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Open EngineRenewed"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  SetShellVarContext current
  SetRegView 64
  StrCpy $INSTDIR "${DEST}"
  ${IfNot} ${RunningX64}
  ${OrIfNot} ${AtLeastWin10}
    MessageBox MB_OK|MB_ICONSTOP "EngineRenewed requires 64-bit Windows 10 or later." /SD IDOK
    Abort
  ${EndIf}
  StrCpy $ModelInfo "Select the Opal .kryonix file the first time you open the app."
  IfFileExists "$EXEDIR\${MODEL}" 0 +2
    StrCpy $ModelInfo "Setup found the Opal model in this folder. The model file will stay here."
  IfFileExists "$INSTDIR\EngineRenewed.exe" 0 +2
    StrCpy $ModelInfo "Setup will update EngineRenewed to ${VERSION}. Your model and settings will stay in place."
FunctionEnd

Function un.onInit
  SetShellVarContext current
  SetRegView 64
  StrCmp $INSTDIR "${DEST}" +2
    Abort
FunctionEnd

; NSIS FileWrite loses non-ASCII names. Write the path with Win32's UTF-8 conversion.
Function WriteModelPath
  StrCpy $0 "$EXEDIR\${MODEL}"
  System::Call 'kernel32::WideCharToMultiByte(i 65001, i 0, w r0, i -1, p 0, i 0, p 0, p 0) i .r1'
  IntCmp $1 1 done done
  System::Alloc $1
  Pop $2
  StrCmp $2 0 done
  System::Call 'kernel32::WideCharToMultiByte(i 65001, i 0, w r0, i -1, p r2, i r1, p 0, p 0) i .r3'
  IntCmp $3 $1 +1 free free
  IntOp $1 $1 - 1
  ClearErrors
  FileOpen $4 "$INSTDIR\model.txt" w
  IfErrors free
  System::Call 'kernel32::WriteFile(p r4, p r2, i r1, *i .r5, p 0) i .r6'
  FileClose $4
  IntCmp $5 $1 free
  Delete "$INSTDIR\model.txt"
free:
  System::Free $2
done:
FunctionEnd

!macro CheckAppClosed tag binary
  ; Check write access without changing the existing file or stopping any process.
  IfFileExists "$INSTDIR\${binary}" 0 ${tag}_ready
${tag}_retry:
  System::Call 'kernel32::CreateFileW(w "$INSTDIR\${binary}", i 0x40000000, i 0, p 0, i 3, i 0x80, p 0) p .r0'
  IntCmp $0 -1 ${tag}_locked
  System::Call 'kernel32::CloseHandle(p r0)'
  Goto ${tag}_ready
${tag}_locked:
  MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "${binary} is in use or unavailable. Close the app and try again." /SD IDCANCEL IDRETRY ${tag}_retry
  SetErrorLevel 1
  Abort
${tag}_ready:
!macroend

Section "EngineRenewed"
  !insertmacro CheckAppClosed gui "EngineRenewed.exe"
  !insertmacro CheckAppClosed cli "EngineRenewed-CLI.exe"
  SetOverwrite on
  ; _internal belongs entirely to the frozen app. Clear it so libraries dropped by a newer build
  ; do not linger after an upgrade. Settings and models live elsewhere and are untouched.
  RMDir /r "$INSTDIR\_internal"
  DetailPrint "Extracting EngineRenewed..."
  !include "${GENERATED}\install.nsh"
  !include "${GENERATED}\upgrade.nsh"
  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  ; Keep the existing link when upgrading, even when the new installer has a model beside it.
  IfFileExists "$INSTDIR\model.txt" keepmodel
  IfFileExists "$EXEDIR\${MODEL}" 0 keepmodel
  Call WriteModelPath
keepmodel:
  !ifdef TEST_ROOT
    CreateDirectory "${DESK}"
    CreateDirectory "${MENU}"
  !endif
  CreateShortcut "${DESK}\EngineRenewed.lnk" "$INSTDIR\EngineRenewed.exe" "" "$INSTDIR\EngineRenewed.exe" 0 SW_SHOWNORMAL "" "Manage the local Opal inference server"
  CreateShortcut "${MENU}\EngineRenewed.lnk" "$INSTDIR\EngineRenewed.exe" "" "$INSTDIR\EngineRenewed.exe" 0 SW_SHOWNORMAL "" "Manage the local Opal inference server"
  !ifndef TEST_ROOT
    WriteRegStr HKCU "${KEY}" "DisplayName" "EngineRenewed"
    WriteRegStr HKCU "${KEY}" "DisplayVersion" "${VERSION}"
    WriteRegStr HKCU "${KEY}" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\EngineRenewed.exe"
    WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegStr HKCU "${KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
    WriteRegDWORD HKCU "${KEY}" "EstimatedSize" ${SIZE_KIB}
    WriteRegDWORD HKCU "${KEY}" "NoModify" 1
    WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
  !endif
SectionEnd

Section "Uninstall"
  !insertmacro CheckAppClosed gui "EngineRenewed.exe"
  !insertmacro CheckAppClosed cli "EngineRenewed-CLI.exe"
  SetOutPath "$TEMP"
  ; Only delete files included in this build. Leave unrelated user data and models in place.
  ClearErrors
  Delete "$INSTDIR\EngineRenewed.exe"
  ${If} ${Errors}
    MessageBox MB_OK|MB_ICONEXCLAMATION "Close EngineRenewed and try again." /SD IDOK
    Abort
  ${EndIf}
  !include "${GENERATED}\uninstall.nsh"
  Delete "$INSTDIR\model.txt"
  Delete "${MENU}\EngineRenewed.lnk"
  Delete "${DESK}\EngineRenewed.lnk"
  !ifndef TEST_ROOT
    DeleteRegKey HKCU "${KEY}"
  !endif
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd

