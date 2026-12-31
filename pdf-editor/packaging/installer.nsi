; Installs for the current user only: no administrator password needed.
Unicode true
!if /FileExists "${NSISDIR}\Stubs\lzma_solid-amd64-unicode"
  Target amd64-unicode                ; the program is 64-bit anyway
!endif
!include "MUI2.nsh"
!include "FileFunc.nsh"

Name "Qalam"
OutFile "..\dist\Qalam-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\Qalam"
InstallDirRegKey HKCU "Software\Qalam" "Folder"
RequestExecutionLevel user
SetCompressor /SOLID lzma
ManifestDPIAware true

!define UNINST "Software\Microsoft\Windows\CurrentVersion\Uninstall\Qalam"
!define MUI_ICON "..\assets\app.ico"
!define MUI_UNICON "..\assets\app.ico"
!define MUI_FINISHPAGE_RUN "$INSTDIR\Qalam.exe"

!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Arabic"
!insertmacro MUI_LANGUAGE "English"

LangString APPNAME ${LANG_ARABIC} "قلم"
LangString APPNAME ${LANG_ENGLISH} "Qalam"
LangString RUNNING ${LANG_ARABIC} "البرنامج مفتوح دلوقتي. اقفله وجرّب تاني."
LangString RUNNING ${LANG_ENGLISH} "Qalam is running. Close it and try again."

Function .onInit
  ; Arabic where Windows is Arabic, English elsewhere
  IntOp $0 $LANGUAGE & 0x3FF
  ${If} $0 == 1
    StrCpy $LANGUAGE ${LANG_ARABIC}
  ${EndIf}
FunctionEnd

!macro CLOSED
  ${If} ${FileExists} "$INSTDIR\Qalam.exe"
    ClearErrors
    FileOpen $0 "$INSTDIR\Qalam.exe" a
    ${If} ${Errors}
      MessageBox MB_OK|MB_ICONEXCLAMATION "$(RUNNING)" /SD IDOK
      Abort
    ${EndIf}
    FileClose $0
  ${EndIf}
!macroend

Section
  !insertmacro CLOSED
  RMDir /r "$INSTDIR\_internal"        ; leftovers of an older version
  SetOutPath "$INSTDIR"
  File /r "..\dist\Qalam\*.*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortCut "$SMPROGRAMS\$(APPNAME).lnk" "$INSTDIR\Qalam.exe"
  CreateShortCut "$DESKTOP\$(APPNAME).lnk" "$INSTDIR\Qalam.exe"

  WriteRegStr HKCU "Software\Qalam" "Folder" "$INSTDIR"
  WriteRegStr HKCU "Software\Qalam" "Shortcut" "$(APPNAME)"
  ; offered under "Open with" for PDF; the default program is the person's own choice
  WriteRegStr HKCU "Software\Classes\Qalam.pdf" "" "PDF"
  WriteRegStr HKCU "Software\Classes\Qalam.pdf\DefaultIcon" "" "$INSTDIR\Qalam.exe,0"
  WriteRegStr HKCU "Software\Classes\Qalam.pdf\shell\open\command" "" '"$INSTDIR\Qalam.exe" "%1"'
  WriteRegStr HKCU "Software\Classes\.pdf\OpenWithProgids" "Qalam.pdf" ""
  WriteRegStr HKCU "Software\Classes\Applications\Qalam.exe\shell\open\command" "" '"$INSTDIR\Qalam.exe" "%1"'
  System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'

  WriteRegStr HKCU "${UNINST}" "DisplayName" "Qalam PDF"
  WriteRegStr HKCU "${UNINST}" "DisplayIcon" "$INSTDIR\Qalam.exe"
  WriteRegStr HKCU "${UNINST}" "DisplayVersion" "1.6.1"
  WriteRegStr HKCU "${UNINST}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINST}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINST}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  WriteRegDWORD HKCU "${UNINST}" "EstimatedSize" "$0"
SectionEnd

Section "Uninstall"
  !insertmacro CLOSED
  ReadRegStr $1 HKCU "Software\Qalam" "Shortcut"
  ${If} $1 != ""
    Delete "$SMPROGRAMS\$1.lnk"
    Delete "$DESKTOP\$1.lnk"
  ${EndIf}
  RMDir /r "$INSTDIR\_internal"
  Delete "$INSTDIR\Qalam.exe"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "Software\Classes\Qalam.pdf"
  DeleteRegValue HKCU "Software\Classes\.pdf\OpenWithProgids" "Qalam.pdf"
  DeleteRegKey HKCU "Software\Classes\Applications\Qalam.exe"
  DeleteRegKey HKCU "${UNINST}"
  DeleteRegKey HKCU "Software\Qalam"
SectionEnd
