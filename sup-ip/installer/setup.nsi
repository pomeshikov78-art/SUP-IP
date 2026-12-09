; СУП-ИП — установщик Windows x64 (ТЗ §7)
; Сборка: makensis installer\setup.nsi  (ожидает sup-ip\dist\SUP-IP.exe)
;
; PostgreSQL: три сценария (страница «PostgreSQL»):
;   1) автоматическая загрузка и тихая установка СУБД (нужен интернет, ~350 МБ);
;   2) офлайн-установщик PostgreSQL с диска/флешки (или включённый в пакет);
;   3) уже установленный локальный либо внешний сервер PostgreSQL в ЛВС.
; Журнал установки пишется всегда: %TEMP%\SUP-IP-Setup.log → $INSTDIR\data\logs\installer.log
;
; Автоматизированная установка (развёртывание парком, CI-приёмка):
;   SUP-IP-Setup-full.exe /S /PGMODE=exist /PGSUPERPASS=*** /ADMINPASS=*** /PORT=8443 /HTTPS=1
;   /PGMODE=auto|file|exist   источник PostgreSQL (auto — загрузка из сети, file — офлайн-файл)
;   /PGFILE=<путь>            офлайн-установщик PostgreSQL (для /PGMODE=file)
;   /PGHOST= /PGPORT=         адрес существующей СУБД (для /PGMODE=exist)
;   /PGSUPERPASS=             пароль суперпользователя PostgreSQL
;   /PORT= /ADMINPASS=        порт веб-сервера и пароль администратора приложения (12+ символов)
;   /HTTPS=0|1                включить HTTPS с самоподписанным сертификатом (по умолчанию 1)
;   /REPAIR                   восстановить файлы программы, не трогая БД и данные
;   /ALLOWDOWNGRADE           разрешить установку версии ниже установленной
; В тихом режиме диалоги не показываются: причина отказа пишется в журнал и в код возврата
; (2 — неверные параметры/площадка, 3 — нет источника СУБД, 4 — недопустимый пароль
;  администратора, 5 — нет установки для восстановления, 6 — отказ мастера настройки
;  или сервер не поднят, 7 — понижение версии). Все отказы секций идут через FAILMSG.
; /REPAIR не требует /PGSUPERPASS и /ADMINPASS: восстановление не трогает БД и пароли.
; Секреты маскируются единой точкой MASK_SECRETS (журнал команды, вывод, fallback);
; install.ini и supip-cmd.bat удаляются сразу после использования, в т.ч. при отказе.
Unicode true
ManifestDPIAware true
!ifndef VERSION
  !define VERSION "1.41.0"
!endif
; Суффикс имени файла: makensis -DSUFFIX=-Arena даёт SUP-IP-Setup-full-1.39.0-Arena.exe
; (единый установщик «всё в одном», tools/build_full_installer.py собирает его без NSIS).
!ifndef SUFFIX
  !define SUFFIX ""
!endif
!define APPNAME "SUP-IP"
!define DISPLAY "СУП-ИП — управление проектами"
!define PG_URL "https://get.enterprisedb.com/postgresql/postgresql-16.4-1-windows-x64.exe"
!define PG_VER "16"
!if /FILEEXISTS "postgresql-setup.exe"
  !define PG_BUNDLED
!endif
Name "${DISPLAY} ${VERSION}"
!ifdef PG_BUNDLED
  OutFile "..\dist\SUP-IP-Setup-full-${VERSION}${SUFFIX}.exe"
  !define DISPLAY_FULL " (с PostgreSQL)"
!else
  OutFile "..\dist\SUP-IP-Setup-${VERSION}${SUFFIX}.exe"
  !define DISPLAY_FULL ""
!endif
InstallDir "$PROGRAMFILES64\SUP-IP"
InstallDirRegKey HKLM "Software\SUP-IP" "InstallDir"
RequestExecutionLevel admin
SetCompressor /SOLID lzma

!include "MUI2.nsh"
!include "nsDialogs.nsh"
!include "LogicLib.nsh"
!include "WinVer.nsh"
!include "x64.nsh"
!include "FileFunc.nsh"
!include "WordFunc.nsh"
!insertmacro GetTime
!insertmacro VersionCompare
!define MUI_ABORTWARNING
!insertmacro MUI_PAGE_DIRECTORY
Page custom PgPage PgPageLeave
Page custom ConfigPage ConfigPageLeave
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TEXT "Установка завершена.$\r$\n$\r$\nЖурнал установки: $INSTDIR\data\logs\installer.log$\r$\nОтчёт мастера настройки: $INSTDIR\data\install-report.txt$\r$\nЖурнал настройки: $INSTDIR\data\logs\setup.log$\r$\nЖурнал работы сервера: $INSTDIR\data\logs\supip.log"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Russian"

Var PgPass
Var Port
Var AdminPass
Var UseHttps
Var PgInstaller      ; путь к офлайн-установщику PostgreSQL (если выбран)
Var PgService        ; имя найденной/созданной службы
Var PgMode           ; auto | file | exist
Var PgHost
Var PgPort
Var PgFound          ; что обнаружено на ПК (для надписи)
Var LogFile
Var LogPath          ; путь журнала (в $LogFile — дескриптор, не путь)
Var PgDlg
Var RbAuto
Var RbFile
Var RbExist
Var TxtFile
Var TxtHost
Var TxtPort
Var Bundled
Var Repair           ; 1 — восстановление файлов без изменения данных
Var AllowDown        ; 1 — разрешено понижение версии
Var PgModeReq        ; режим СУБД, заданный ключом /PGMODE=
Var InstalledVer     ; версия установленной копии (HKLM)\n
; ---------- Журнал установки (ТЗ §15: контроль и разбор ошибок) ----------
!macro LOG MSG
  Push $R0
  Push $R1
  Push $R2
  Push $R3
  Push $R4
  Push $R5
  Push $R6
  ${GetTime} "" "L" $R0 $R1 $R2 $R3 $R4 $R5 $R6
  FileSeek $LogFile 0 END
  FileWriteUTF16LE $LogFile "$R2-$R1-$R0 $R4:$R5:$R6  ${MSG}$\r$\n"
  Pop $R6
  Pop $R5
  Pop $R4
  Pop $R3
  Pop $R2
  Pop $R1
  Pop $R0
!macroend

; ---------- Маскирование секретов: единая точка (P1 аудита v1.40.0) ----------
; Прежняя версия логировала сырую команду (CMD: ... --superpassword "<пароль>"),
; а маскирование PowerShell применялось только к выводу и обходилось fallback-путём.
; Теперь маска накладывается средствами NSIS на журнал команды, на вывод и на fallback.
; Замена подстроки: $R0 — текст (результат там же), $R1 — искомое, $R2 — замена.
; Сравнение регистрозависимое (S==): пароль — регистрозависимая строка.
!macro STR_REPLACE UN
Function ${UN}StrReplace
  Push $R3
  Push $R4
  Push $R5
  Push $R6
  Push $R7
  StrLen $R3 $R1
  StrLen $R4 $R0
  StrCpy $R5 0
  StrCpy $R6 ""
  ${If} $R3 == 0
    Goto sr_done
  ${EndIf}
  sr_loop:
  ${If} $R5 >= $R4
    Goto sr_done
  ${EndIf}
  StrCpy $R7 $R0 $R3 $R5
  ${If} $R7 S== $R1
    StrCpy $R6 "$R6$R2"
    IntOp $R5 $R5 + $R3
  ${Else}
    StrCpy $R7 $R0 1 $R5
    StrCpy $R6 "$R6$R7"
    IntOp $R5 $R5 + 1
  ${EndIf}
  Goto sr_loop
  sr_done:
  StrCpy $R0 $R6
  Pop $R7
  Pop $R6
  Pop $R5
  Pop $R4
  Pop $R3
FunctionEnd
!macroend
!insertmacro STR_REPLACE ""
!insertmacro STR_REPLACE "un."

; Маскирует регистр REG паролем PostgreSQL и администратора (непустые значения).
!macro MASK_SECRETS UN REG
  Push $R0
  Push $R1
  Push $R2
  ${If} $PgPass != ""
    StrCpy $R0 "${REG}"
    StrCpy $R1 "$PgPass"
    StrCpy $R2 "***"
    Call ${UN}StrReplace
    StrCpy ${REG} $R0
  ${EndIf}
  ${If} $AdminPass != ""
    StrCpy $R0 "${REG}"
    StrCpy $R1 "$AdminPass"
    StrCpy $R2 "***"
    Call ${UN}StrReplace
    StrCpy ${REG} $R0
  ${EndIf}
  Pop $R2
  Pop $R1
  Pop $R0
!macroend

; Выполнение команды с записью в журнал: результат (код возврата) остаётся в $0.
; Вывод команды пишется в файл и перекодируется в UTF-16LE: nsExec обрезает длинные
; строки и смешивает кодировки (CP1251 + UTF-8) — журнал становился нечитаемым.
!macro RUN MSG CMD
  DetailPrint "${MSG}"
  !insertmacro LOG "ШАГ: ${MSG}"
  Push $R9
  Push $R8
  StrCpy $R9 '${CMD}'
  ; Журнал команды — только маскированный; сырая команда остаётся лишь в bat.
  Push $R9
  !insertmacro MASK_SECRETS "" $R9
  !insertmacro LOG "  CMD: $R9"
  Pop $R9
  FileOpen $R8 "$TEMP\supip-cmd.bat" w
  ; bat пишется в системной кодовой странице: chcp 65001 сломал бы кириллические пути
  FileWrite $R8 "@echo off$\r$\nset PYTHONIOENCODING=utf-8$\r$\n"
  FileWrite $R8 "$R9 > $\"$TEMP\supip-out.txt$\" 2>&1$\r$\nexit /b %ERRORLEVEL%$\r$\n"
  FileClose $R8
  Delete "$TEMP\supip-out.txt"
  nsExec::ExecToStack '"$SYSDIR\cmd.exe" /d /c "$TEMP\supip-cmd.bat"'
  Pop $0
  Pop $R9
  !insertmacro LOG "  КОД: $0"
  Delete "$TEMP\supip-cmd.bat"   ; секрет не остаётся во временном файле после запуска
  !insertmacro LOG "  ВЫВОД:"
  Call AppendCmdOutput
  Pop $R8
  Pop $R9
!macroend

; Дописывание вывода команды в журнал в единой кодировке (UTF-8 либо OEM → UTF-16LE).
; P1 аудита v1.40.0: секреты больше не подставляются в выражение PowerShell (кавычка
; в пароле ломала маскирование, и fallback писал вывод без маски). PowerShell только
; перекодирует файл; маскирование — построчно средствами NSIS, на обоих путях.
!macro APPEND_OUT UN
Function ${UN}AppendCmdOutput
  Push $R7
  Push $R6
  Push $R5
  Push $R4
  Push $0
  ${If} ${FileExists} "$TEMP\supip-out.txt"
    ; журнал закрывается на время дописывания внешним процессом и открывается заново
    FileClose $LogFile
    StrCpy $R7 "$$b=[IO.File]::ReadAllBytes('$TEMP\supip-out.txt');try{$$t=(New-Object System.Text.UTF8Encoding($$false,$$true)).GetString($$b)}catch{$$t=[Text.Encoding]::GetEncoding(866).GetString($$b)};[IO.File]::WriteAllText('$TEMP\supip-out-utf16.txt',$$t,(New-Object System.Text.UnicodeEncoding($$false,$$false)))"
    nsExec::ExecToStack 'powershell -NoProfile -ExecutionPolicy Bypass -Command "$R7"'
    Pop $0
    Pop $R5
    ${If} $0 == 0
      ${AndIf} ${FileExists} "$TEMP\supip-out-utf16.txt"
      FileOpen $R4 "$TEMP\supip-out-utf16.txt" r
      ap_loop:
        FileReadUTF16LE $R4 $R5
        ${If} $R5 == ""
          Goto ap_done
        ${EndIf}
        !insertmacro MASK_SECRETS "${UN}" $R5
        FileSeek $LogFile 0 END
        FileWriteUTF16LE $LogFile "    $R5"
        Goto ap_loop
      ap_done:
      FileClose $R4
      Delete "$TEMP\supip-out-utf16.txt"
    ${Else}
      ; резервный путь: построчное чтение исходного файла — тоже с маскированием
      FileOpen $R4 "$TEMP\supip-out.txt" r
      ap_raw:
        FileRead $R4 $R5
        ${If} $R5 == ""
          Goto ap_rawdone
        ${EndIf}
        !insertmacro MASK_SECRETS "${UN}" $R5
        FileSeek $LogFile 0 END
        FileWriteUTF16LE $LogFile "    $R5"
        Goto ap_raw
      ap_rawdone:
      FileClose $R4
    ${EndIf}
    FileOpen $LogFile "$LogPath" a
  ${Else}
    FileSeek $LogFile 0 END
    FileWriteUTF16LE $LogFile "    (вывод отсутствует)$\r$\n"
  ${EndIf}
  Pop $0
  Pop $R4
  Pop $R5
  Pop $R6
  Pop $R7
FunctionEnd
!macroend
!insertmacro APPEND_OUT ""
!insertmacro APPEND_OUT "un."

; То же для деинсталлятора
!macro URUN MSG CMD
  DetailPrint "${MSG}"
  !insertmacro LOG "ШАГ: ${MSG}"
  Push $R9
  Push $R8
  StrCpy $R9 '${CMD}'
  ; Журнал команды — только маскированный (единая точка MASK_SECRETS).
  Push $R9
  !insertmacro MASK_SECRETS "un." $R9
  !insertmacro LOG "  CMD: $R9"
  Pop $R9
  FileOpen $R8 "$TEMP\supip-cmd.bat" w
  ; bat пишется в системной кодовой странице: chcp 65001 сломал бы кириллические пути
  FileWrite $R8 "@echo off$\r$\nset PYTHONIOENCODING=utf-8$\r$\n"
  FileWrite $R8 "$R9 > $\"$TEMP\supip-out.txt$\" 2>&1$\r$\nexit /b %ERRORLEVEL%$\r$\n"
  FileClose $R8
  Delete "$TEMP\supip-out.txt"
  nsExec::ExecToStack '"$SYSDIR\cmd.exe" /d /c "$TEMP\supip-cmd.bat"'
  Pop $0
  Pop $R9
  !insertmacro LOG "  КОД: $0"
  Delete "$TEMP\supip-cmd.bat"   ; секрет не остаётся во временном файле после запуска
  !insertmacro LOG "  ВЫВОД:"
  Call un.AppendCmdOutput
  Pop $R8
  Pop $R9
!macroend

; Отказ установки: причина всегда в журнале; в тихом режиме диалог не показывается,
; иначе автоматизированная установка «повиснет» на невидимом окне.
!macro FAILMSG MSG CODE
  !insertmacro LOG "ОТКАЗ: ${MSG}"
  SetErrorLevel ${CODE}
  ${IfNot} ${Silent}
    MessageBox MB_ICONSTOP "${MSG}$\r$\n$\r$\nЖурнал: $TEMP\SUP-IP-Setup.log"
  ${EndIf}
  Abort
!macroend

; Метка порядка байтов для нового журнала UTF-16LE
!macro LOG_BOM
  Push $9
  FileSeek $LogFile 0 END $9
  ${If} $9 == 0
    FileWriteWord $LogFile 0xFEFF
  ${EndIf}
  Pop $9
!macroend

; Каждый запуск пишет новый журнал в UTF-16LE с BOM; прежний сохраняется как *.prev.log.
; Дописывание UTF-16LE в журнал прежней версии (ANSI) делало файл нечитаемым — устранено.
!macro LOG_NEW PATH PREV
  Push $9
  ${If} ${FileExists} "${PATH}"
    Delete "${PREV}"
    Rename "${PATH}" "${PREV}"
  ${EndIf}
  FileOpen $LogFile "${PATH}" w
  FileWriteWord $LogFile 0xFEFF
  Pop $9
!macroend

Function .onInit
  SetRegView 64
  ; Программа ставится для всех пользователей (служба, общие ярлыки): без этого
  ; $SMPROGRAMS/$DESKTOP указывают в профиль администратора, и ярлыки «теряются».
  SetShellVarContext all
  StrCpy $LogPath "$TEMP\SUP-IP-Setup.log"
  !insertmacro LOG_NEW "$TEMP\SUP-IP-Setup.log" "$TEMP\SUP-IP-Setup.prev.log"
  !insertmacro LOG "==================================================="
  !insertmacro LOG "СУП-ИП ${VERSION}: запуск установщика (сборка ${__DATE__})"
  ReadRegStr $0 HKLM "SOFTWARE\Microsoft\Windows NT\CurrentVersion" "ProductName"
  ReadRegStr $1 HKLM "SOFTWARE\Microsoft\Windows NT\CurrentVersion" "CurrentBuild"
  !insertmacro LOG "ОС: $0 сборка $1; каталог запуска: $EXEDIR"
  StrCpy $PgMode "auto"
  StrCpy $PgHost "127.0.0.1"
  StrCpy $PgPort "5432"
  StrCpy $PgInstaller ""
  StrCpy $Bundled ""
  StrCpy $PgFound "не обнаружен"
  ; значения по умолчанию для тихого режима (в обычном их задаёт мастер)
  StrCpy $Repair "0"
  StrCpy $AllowDown "0"
  StrCpy $PgModeReq ""
  StrCpy $Port "8443"
  StrCpy $UseHttps "1"
  StrCpy $PgPass ""
  StrCpy $AdminPass ""
  ; офлайн-пакет: включён в установщик либо лежит рядом с ним
  !ifdef PG_BUNDLED
    StrCpy $PgInstaller "$INSTDIR\installer\postgresql-setup.exe"
    StrCpy $Bundled "1"
    !insertmacro LOG "Офлайн-пакет PostgreSQL включён в установщик"
  !endif
  ${If} ${FileExists} "$EXEDIR\postgresql-setup.exe"
    StrCpy $PgInstaller "$EXEDIR\postgresql-setup.exe"
    StrCpy $Bundled "1"
  ${EndIf}
  ; ключи командной строки разбираются после автоопределения: явные значения главнее
  Call ParseCommandLine
  Call DetectPostgres
  !insertmacro LOG "Обнаружен PostgreSQL: $PgFound (служба: $PgService)"
  ; ключ /PGMODE= главнее автоматического определения
  ${If} $PgModeReq != ""
    StrCpy $PgMode $PgModeReq
    !insertmacro LOG "Режим СУБД задан ключом установки: $PgMode"
  ${EndIf}

  ; Защита от понижения версии: откат файлов поверх более новой установки ломает схему БД.
  ReadRegStr $InstalledVer HKLM "Software\SUP-IP" "Version"
  ${If} $InstalledVer != ""
    ${VersionCompare} "$InstalledVer" "${VERSION}" $0
    !insertmacro LOG "Установленная версия: $InstalledVer (сравнение с ${VERSION}: $0)"
    ${If} $0 == 1
      ${AndIf} $AllowDown != "1"
      !insertmacro FAILMSG "На этом компьютере установлена более новая версия ($InstalledVer). Установка ${VERSION} понизит версию; если это действительно нужно, запустите установщик с ключом /ALLOWDOWNGRADE." 7
    ${EndIf}
  ${EndIf}
  ${If} $Repair == "1"
    ${IfNot} ${FileExists} "$INSTDIR\SUP-IP.exe"
      !insertmacro FAILMSG "Восстановление невозможно: в $INSTDIR нет установленной программы." 5
    ${EndIf}
    !insertmacro LOG "Режим восстановления: файлы программы будут заменены, БД и данные сохранены"
  ${EndIf}
FunctionEnd

; ---------- Разбор ключей командной строки (ТЗ §7.3: установка парком и автотестами) ----------
Function ParseCommandLine
  ${GetParameters} $R0
  ${GetOptions} "$R0" "/PGMODE=" $R1
  ${IfNot} ${Errors}
    ${If} $R1 == "auto"
    ${OrIf} $R1 == "file"
    ${OrIf} $R1 == "exist"
      StrCpy $PgModeReq "$R1"
      !insertmacro LOG "Ключ /PGMODE=$R1"
    ${Else}
      !insertmacro FAILMSG "Недопустимое значение ключа /PGMODE=$R1 (ожидается auto, file или exist)." 2
    ${EndIf}
  ${EndIf}
  ${GetOptions} "$R0" "/PGFILE=" $R1
  ${IfNot} ${Errors}
    StrCpy $PgInstaller "$R1"
    StrCpy $Bundled "1"
    StrCpy $PgModeReq "file"
    !insertmacro LOG "Ключ /PGFILE=$R1"
  ${EndIf}
  ${GetOptions} "$R0" "/PGHOST=" $R1
  ${IfNot} ${Errors}
    StrCpy $PgHost "$R1"
    !insertmacro LOG "Ключ /PGHOST=$R1"
  ${EndIf}
  ${GetOptions} "$R0" "/PGPORT=" $R1
  ${IfNot} ${Errors}
    StrCpy $PgPort "$R1"
    !insertmacro LOG "Ключ /PGPORT=$R1"
  ${EndIf}
  ${GetOptions} "$R0" "/PGSUPERPASS=" $R1
  ${IfNot} ${Errors}
    StrCpy $PgPass "$R1"
    !insertmacro LOG "Ключ /PGSUPERPASS=***"
  ${EndIf}
  ${GetOptions} "$R0" "/PORT=" $R1
  ${IfNot} ${Errors}
    StrCpy $Port "$R1"
    !insertmacro LOG "Ключ /PORT=$R1"
  ${EndIf}
  ${GetOptions} "$R0" "/ADMINPASS=" $R1
  ${IfNot} ${Errors}
    StrCpy $AdminPass "$R1"
    !insertmacro LOG "Ключ /ADMINPASS=***"
  ${EndIf}
  ${GetOptions} "$R0" "/HTTPS=" $R1
  ${IfNot} ${Errors}
    ${If} $R1 == "0"
      StrCpy $UseHttps "0"
    ${ElseIf} $R1 == "1"
      StrCpy $UseHttps "1"
    ${Else}
      !insertmacro FAILMSG "Недопустимое значение ключа /HTTPS=$R1 (ожидается 0 или 1)." 2
    ${EndIf}
    !insertmacro LOG "Ключ /HTTPS=$UseHttps"
  ${EndIf}
  ${GetOptions} "$R0" "/REPAIR" $R1
  ${IfNot} ${Errors}
    StrCpy $Repair "1"
    !insertmacro LOG "Ключ /REPAIR"
  ${EndIf}
  ${GetOptions} "$R0" "/ALLOWDOWNGRADE" $R1
  ${IfNot} ${Errors}
    StrCpy $AllowDown "1"
    !insertmacro LOG "Ключ /ALLOWDOWNGRADE"
  ${EndIf}

  ; в тихом режиме страницы мастера не показываются — параметры проверяются здесь
  ${If} ${Silent}
    !insertmacro LOG "Тихий режим: параметры проверяются без диалогов"
    ; Порт — только цифры: целочисленное сравнение NSIS приняло бы «8443abc» за 8443
    ; и пропустило мусор в install.ini (P3 аудита v1.40.0).
    StrCpy $R0 "$Port"
    Call IsDigits
    ${If} $R0 != "1"
      !insertmacro FAILMSG "Некорректный порт веб-сервера: $Port (ожидаются только цифры)." 2
    ${EndIf}
    ${If} $Port < 1
      !insertmacro FAILMSG "Некорректный порт веб-сервера: $Port." 2
    ${EndIf}
    ${If} $Port > 65535
      !insertmacro FAILMSG "Порт должен быть в диапазоне 1–65535, получено $Port." 2
    ${EndIf}
    StrCpy $R0 "$PgPort"
    Call IsDigits
    ${If} $R0 != "1"
      !insertmacro FAILMSG "Некорректный порт PostgreSQL: $PgPort (ожидаются только цифры)." 2
    ${EndIf}
    ${If} $PgPort < 1
    ${OrIf} $PgPort > 65535
      !insertmacro FAILMSG "Порт PostgreSQL должен быть в диапазоне 1–65535, получено $PgPort." 2
    ${EndIf}
    ; P2 аудита v1.40.0: /REPAIR заменяет только файлы программы — БД и пароль
    ; администратора не трогаются, поэтому пароли для восстановления не требуются.
    ${If} $Repair != "1"
      ${If} $PgPass == ""
        !insertmacro FAILMSG "Не задан пароль суперпользователя PostgreSQL: добавьте /PGSUPERPASS=<пароль>." 3
      ${EndIf}
      ${If} $PgModeReq == "file"
        ${IfNot} ${FileExists} "$PgInstaller"
          !insertmacro FAILMSG "Офлайн-установщик PostgreSQL не найден: $PgInstaller (ключ /PGFILE=)." 3
        ${EndIf}
      ${EndIf}
      ${If} $AdminPass == ""
        !insertmacro FAILMSG "Не задан пароль администратора приложения: добавьте /ADMINPASS=<пароль>, не короче 12 символов." 4
      ${EndIf}
      StrLen $0 $AdminPass
      ${If} $0 < 12
        !insertmacro FAILMSG "Пароль администратора короче 12 символов." 4
      ${EndIf}
      ${If} $AdminPass == "demo"
      ${OrIf} $AdminPass == "supip"
      ${OrIf} $AdminPass == "password"
        !insertmacro FAILMSG "Пароль администратора запрещён политикой (demo/supip/password)." 4
      ${EndIf}
    ${EndIf}
  ${EndIf}
FunctionEnd

; $R0 — текст на входе; на выходе "1" (непустой, только цифры) либо "0".
Function IsDigits
  Push $R1
  Push $R2
  Push $R3
  Push $R4
  StrLen $R1 $R0
  StrCpy $R2 0
  StrCpy $R3 "1"
  ${If} $R1 == 0
    StrCpy $R3 "0"
    Goto id_done
  ${EndIf}
  id_loop:
  ${If} $R2 >= $R1
    Goto id_done
  ${EndIf}
  StrCpy $R4 $R0 1 $R2
  ${If} $R4 S< "0"
  ${OrIf} $R4 S> "9"
    StrCpy $R3 "0"
    Goto id_done
  ${EndIf}
  IntOp $R2 $R2 + 1
  Goto id_loop
  id_done:
  StrCpy $R0 $R3
  Pop $R4
  Pop $R3
  Pop $R2
  Pop $R1
FunctionEnd

; Поиск установленного PostgreSQL: службы, реестр EDB, каталоги Program Files
Function DetectPostgres
  StrCpy $PgService ""
  ${For} $1 18 12
    nsExec::ExecToStack 'sc query postgresql-x64-$1'
    Pop $0
    Pop $2
    ${If} $0 == 0
      StrCpy $PgService "postgresql-x64-$1"
      StrCpy $PgFound "служба postgresql-x64-$1"
      !insertmacro LOG "Найдена служба postgresql-x64-$1"
      ${ExitFor}
    ${EndIf}
  ${Next}
  ${If} $PgService == ""
    ; записи EDB в реестре (имя службы может отличаться от типового)
    StrCpy $1 0
    enum_pg:
      EnumRegKey $2 HKLM "SOFTWARE\PostgreSQL\Installations" $1
      ${If} $2 == ""
        Goto enum_done
      ${EndIf}
      ReadRegStr $3 HKLM "SOFTWARE\PostgreSQL\Installations\$2" "Service ID"
      ReadRegStr $4 HKLM "SOFTWARE\PostgreSQL\Installations\$2" "Base Directory"
      ReadRegStr $5 HKLM "SOFTWARE\PostgreSQL\Installations\$2" "Port"
      !insertmacro LOG "Реестр EDB: $2 → служба '$3' · каталог '$4' · порт '$5'"
      ${If} $3 != ""
        StrCpy $PgService $3
        StrCpy $PgFound "установка EDB ($4)"
        ${If} $5 != ""
          StrCpy $PgPort $5
        ${EndIf}
        Goto enum_done
      ${EndIf}
      IntOp $1 $1 + 1
      Goto enum_pg
    enum_done:
  ${EndIf}
  ${If} $PgService == ""
    ; портативная установка (binaries zip) — служба не зарегистрирована
    ${For} $1 17 12
      ${If} ${FileExists} "$PROGRAMFILES64\PostgreSQL\$1\bin\pg_ctl.exe"
        StrCpy $PgFound "каталог $PROGRAMFILES64\PostgreSQL\$1 (служба не найдена)"
        !insertmacro LOG "Найден каталог PostgreSQL $1 без службы"
        ${ExitFor}
      ${EndIf}
    ${Next}
  ${EndIf}
  ${If} $PgService != ""
    StrCpy $PgMode "exist"
  ${ElseIf} $Bundled == "1"
    StrCpy $PgMode "file"
  ${EndIf}
FunctionEnd

; ---------- Страница выбора источника PostgreSQL ----------
Function PgPage
  !insertmacro LOG "Страница PostgreSQL: обнаружено '$PgFound'"
  nsDialogs::Create 1018
  Pop $PgDlg
  !ifdef PG_BUNDLED
    ${NSD_CreateLabel} 0 0 100% 26u "Офлайн-пакет PostgreSQL ${PG_VER} включён в этот установщик — интернет не требуется. Обнаружено на ПК: $PgFound."
  !else
    ${NSD_CreateLabel} 0 0 100% 26u "СУП-ИП работает на PostgreSQL (ТЗ §4.1). Обнаружено на этом ПК: $PgFound.$\r$\nВыберите способ подготовки СУБД:"
  !endif
  Pop $0
  ${NSD_CreateRadioButton} 0 32u 100% 12u "Скачать и установить PostgreSQL ${PG_VER} автоматически (нужен интернет, ~350 МБ)"
  Pop $RbAuto
  GetFunctionAddress $1 PgPickAuto
  nsDialogs::OnClick $RbAuto $1
  ${NSD_CreateRadioButton} 0 50u 100% 12u "Установить из офлайн-файла PostgreSQL (с диска или флешки)"
  Pop $RbFile
  GetFunctionAddress $1 PgPickFile
  nsDialogs::OnClick $RbFile $1
  ${NSD_CreateText} 12u 66u 66% 12u "$PgInstaller"
  Pop $TxtFile
  ${NSD_CreateButton} 80% 66u 18% 12u "Обзор…"
  Pop $0
  GetFunctionAddress $1 PgBrowse
  nsDialogs::OnClick $0 $1
  ${NSD_CreateRadioButton} 0 86u 100% 12u "PostgreSQL уже установлен (локально или на другом сервере ЛВС)"
  Pop $RbExist
  GetFunctionAddress $1 PgPickExist
  nsDialogs::OnClick $RbExist $1
  ${NSD_CreateLabel} 12u 102u 20% 12u "Адрес сервера:"
  Pop $0
  ${NSD_CreateText} 32u 102u 26% 12u "$PgHost"
  Pop $TxtHost
  ${NSD_CreateLabel} 60% 102u 12% 12u "Порт:"
  Pop $0
  ${NSD_CreateText} 72% 102u 16% 12u "$PgPort"
  Pop $TxtPort
  ${NSD_CreateLabel} 0 122u 100% 26u "Журнал установки ведётся всегда: $TEMP\SUP-IP-Setup.log$\r$\nПосле установки он копируется в каталог программы (data\logs\installer.log)."
  Pop $0
  ${If} $PgMode == "exist"
    Call PgPickExist
  ${ElseIf} $PgMode == "file"
    Call PgPickFile
  ${Else}
    Call PgPickAuto
  ${EndIf}
  nsDialogs::Show
FunctionEnd

Function PgPickAuto
  ${NSD_Check} $RbAuto
  ${NSD_Uncheck} $RbFile
  ${NSD_Uncheck} $RbExist
FunctionEnd

Function PgPickFile
  ${NSD_Uncheck} $RbAuto
  ${NSD_Check} $RbFile
  ${NSD_Uncheck} $RbExist
FunctionEnd

Function PgPickExist
  ${NSD_Uncheck} $RbAuto
  ${NSD_Uncheck} $RbFile
  ${NSD_Check} $RbExist
FunctionEnd

Function PgBrowse
  nsDialogs::SelectFileDialog open "$EXEDIR" "Установщик PostgreSQL|postgresql-*.exe|Все файлы|*.*"
  Pop $0
  ${If} $0 != ""
    ${NSD_SetText} $TxtFile $0
    Call PgPickFile
    !insertmacro LOG "Выбран офлайн-установщик: $0"
  ${EndIf}
FunctionEnd

Function PgPageLeave
  ${NSD_GetState} $RbExist $0
  ${If} $0 == ${BST_CHECKED}
    StrCpy $PgMode "exist"
  ${Else}
    ${NSD_GetState} $RbFile $0
    ${If} $0 == ${BST_CHECKED}
      StrCpy $PgMode "file"
    ${Else}
      StrCpy $PgMode "auto"
    ${EndIf}
  ${EndIf}
  ${NSD_GetText} $TxtFile $PgInstaller
  ${NSD_GetText} $TxtHost $PgHost
  ${NSD_GetText} $TxtPort $PgPort
  ${If} $PgMode == "file"
    ${If} $PgInstaller == ""
      MessageBox MB_ICONEXCLAMATION "Укажите файл установщика PostgreSQL (postgresql-16.x-windows-x64.exe) или выберите другой способ."
      Abort
    ${EndIf}
    ${IfNot} ${FileExists} "$PgInstaller"
      MessageBox MB_ICONEXCLAMATION "Файл не найден: $PgInstaller"
      Abort
    ${EndIf}
  ${EndIf}
  ${If} $PgMode == "exist"
    ${If} $PgHost == ""
      MessageBox MB_ICONEXCLAMATION "Укажите адрес сервера PostgreSQL."
      Abort
    ${EndIf}
  ${EndIf}
  ${If} $PgMode == "auto"
    ${If} $Bundled == "1"
      ${AndIf} ${FileExists} "$PgInstaller"
      StrCpy $PgMode "file"
      !insertmacro LOG "Режим изменён на офлайн: установщик PostgreSQL включён в пакет — загрузка из сети не требуется"
    ${EndIf}
  ${EndIf}
  !insertmacro LOG "Выбран режим PostgreSQL: $PgMode (файл: $PgInstaller · сервер: $PgHost:$PgPort)"
FunctionEnd

Function ConfigPage
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateLabel} 0 0 100% 24u "Параметры установки СУП-ИП (ТЗ §7.3). Мастер создаст БД, схему, службу и правило брандмауэра."
  Pop $0
  ${If} $PgMode == "exist"
    ${NSD_CreateLabel} 0 30u 70% 12u "Пароль суперпользователя PostgreSQL (существующий):"
  ${Else}
    ${NSD_CreateLabel} 0 30u 70% 12u "Пароль суперпользователя PostgreSQL (будет установлен):"
  ${EndIf}
  Pop $0
  ${NSD_CreatePassword} 0 44u 60% 12u ""
  Pop $PgPass
  ${NSD_CreateLabel} 0 64u 60% 12u "Порт веб-сервера (клиенты ЛВС):"
  Pop $0
  ${NSD_CreateText} 0 78u 30% 12u "8443"
  Pop $Port
  ${NSD_CreateLabel} 0 98u 60% 12u "Пароль администратора приложения (логин admin), 12+ символов, буквы и цифры:"
  Pop $0
  ${NSD_CreatePassword} 0 112u 60% 12u ""
  Pop $AdminPass
  ${NSD_CreateCheckbox} 0 134u 80% 12u "Включить HTTPS (самоподписанный сертификат)"
  Pop $UseHttps
  ${NSD_Check} $UseHttps
  nsDialogs::Show
FunctionEnd

Function ConfigPageLeave
  ${NSD_GetText} $PgPass $PgPass
  ${NSD_GetText} $Port $Port
  ${NSD_GetText} $AdminPass $AdminPass
  ${NSD_GetState} $UseHttps $0
  ${If} $0 == ${BST_CHECKED}
    StrCpy $UseHttps "1"
  ${Else}
    StrCpy $UseHttps "0"
  ${EndIf}
  ${If} $PgPass == ""
    MessageBox MB_ICONEXCLAMATION "Укажите пароль суперпользователя PostgreSQL."
    Abort
  ${EndIf}
  ; Пароль администратора приложения: рабочий профиль требует 12+ символов, буквы и цифры.
  ; Раньше пустое поле молча подменялось на «demo», мастер падал на политике пароля и
  ; завершался без записи причины в журнал — установка выглядела оборванной.
  ${If} $AdminPass == ""
    MessageBox MB_ICONEXCLAMATION "Укажите пароль администратора приложения: не короче 12 символов, буквы и цифры."
    Abort
  ${EndIf}
  StrLen $0 $AdminPass
  ${If} $0 < 12
    MessageBox MB_ICONEXCLAMATION "Пароль администратора слишком короткий: нужно не меньше 12 символов, буквы и цифры."
    Abort
  ${EndIf}
  ${If} $AdminPass == "demo"
  ${OrIf} $AdminPass == "supip"
  ${OrIf} $AdminPass == "password"
    MessageBox MB_ICONEXCLAMATION "Такой пароль запрещён политикой: выберите другой, не короче 12 символов."
    Abort
  ${EndIf}
  ${If} $Port < 1
    MessageBox MB_ICONEXCLAMATION "Некорректный порт."
    Abort
  ${EndIf}
  ${If} $Port > 65535
    MessageBox MB_ICONEXCLAMATION "Порт должен быть в диапазоне 1–65535."
    Abort
  ${EndIf}
  !insertmacro LOG "Параметры: порт $Port · HTTPS=$UseHttps · режим СУБД=$PgMode (пароли в журнал не пишутся)"
FunctionEnd

Section "Проверки" SEC_CHECK
  !insertmacro LOG "--- Раздел: проверки совместимости ---"
  ; P1 аудита v1.40.0: отказы — только через FAILMSG (журнал + код возврата,
  ; без диалога в тихом режиме). Голый MessageBox без /SD показывается и в /S
  ; и вешал автоматизированную установку на невидимом окне.
  ${IfNot} ${AtLeastWin10}
    !insertmacro FAILMSG "Требуется Windows 10/11 x64." 2
  ${EndIf}
  ${If} ${RunningX64}
  ${Else}
    !insertmacro FAILMSG "Требуется 64-разрядная Windows." 2
  ${EndIf}
  System::Call 'kernel32::GetDiskFreeSpaceExW(t "$WINDIR", *l .r1, , )'
  System::Int64Op $1 / 1048576
  Pop $2
  !insertmacro LOG "Свободно на системном диске: $2 МБ"
  ${If} $2 < 1024
    !insertmacro FAILMSG "Недостаточно места на диске (нужно ≥ 1 ГБ)." 2
  ${EndIf}
SectionEnd

Function RestoreProgram
  IfFileExists "$INSTDIR\rollback\SUP-IP.exe" 0 done
    nsExec::ExecToLog '"$INSTDIR\SUP-IP.exe" --service stop'
    Pop $0
    CopyFiles /SILENT "$INSTDIR\rollback\SUP-IP.exe" "$INSTDIR\SUP-IP.exe"
    IfFileExists "$INSTDIR\rollback\supip.ini" 0 +2
    CopyFiles /SILENT "$INSTDIR\rollback\supip.ini" "$INSTDIR\supip.ini"
    nsExec::ExecToLog '"$INSTDIR\SUP-IP.exe" --service start'
    Pop $0
    !insertmacro LOG "Программа возвращена к предыдущей версии. БД восстановите из обязательной копии через M14, если миграция уже изменила схему."
  done:
FunctionEnd

Section "Файлы программы" SEC_FILES
  !insertmacro LOG "--- Раздел: файлы программы → $INSTDIR ---"
  CreateDirectory "$INSTDIR"
  CreateDirectory "$INSTDIR\data"
  CreateDirectory "$INSTDIR\data\logs"
  ${If} $Repair == "1"
    !insertmacro LOG "--- Режим восстановления: файлы программы, данные не затрагиваются ---"
    !insertmacro RUN "Восстановление: остановка службы" '"$INSTDIR\SUP-IP.exe" --service stop'
    Sleep 2000
    Goto files_copy
  ${EndIf}
  IfFileExists "$INSTDIR\SUP-IP.exe" 0 fresh
    !insertmacro RUN "Обновление: резервная копия БД" '"$INSTDIR\SUP-IP.exe" --backup-now'
    ${If} $0 != 0
      !insertmacro FAILMSG "Обновление остановлено: резервная копия БД не создана (код $0). Запустите PostgreSQL и повторите установку." 6
    ${EndIf}
    CreateDirectory "$INSTDIR\rollback"
    CopyFiles /SILENT "$INSTDIR\SUP-IP.exe" "$INSTDIR\rollback\SUP-IP.exe"
    IfFileExists "$INSTDIR\supip.ini" 0 +2
    CopyFiles /SILENT "$INSTDIR\supip.ini" "$INSTDIR\rollback\supip.ini"
    !insertmacro RUN "Обновление: остановка службы" '"$INSTDIR\SUP-IP.exe" --service stop'
    Sleep 2000
  fresh:
  files_copy:
  SetOutPath "$INSTDIR"
  File "..\dist\SUP-IP.exe"
  ; README.md и CHANGELOG.md копируются в installer/ шагом сборки (CI/release).
  File "README.md"
  File "CHANGELOG.md"
  SetOutPath "$INSTDIR\installer"
  File "setup.nsi"
  !if /FILEEXISTS "postgresql-setup.exe"
    File "postgresql-setup.exe"
    !ifdef PG_BUNDLED
      StrCpy $PgInstaller "$INSTDIR\installer\postgresql-setup.exe"
      ; целостность поставки: установщик СУБД занимает ~350 МБ; обрезанный файл
      ; обнаруживается до запуска, а не посреди тихой установки PostgreSQL
      FileOpen $4 "$INSTDIR\installer\postgresql-setup.exe" r
      FileSeek $4 0 END $5
      FileClose $4
      IntOp $1 $5 / 1048576
      !insertmacro LOG "Офлайн-пакет PostgreSQL: $1 МБ ($5 байт)"
      ${If} $5 < 209715200
        !insertmacro FAILMSG "Офлайн-пакет PostgreSQL в установщике повреждён ($1 МБ вместо ~350 МБ). Скачайте SUP-IP-Setup-full.exe заново." 3
      ${EndIf}
    !endif
    !insertmacro LOG "В пакет включён офлайн-установщик PostgreSQL"
  !endif
  !insertmacro LOG "Файлы программы скопированы"
SectionEnd

Section "PostgreSQL" SEC_PG
  !insertmacro LOG "--- Раздел: PostgreSQL (режим $PgMode) ---"
  ${If} $PgMode == "exist"
    ${If} $PgService != ""
      !insertmacro RUN "Запуск службы $PgService" 'sc start $PgService'
    ${EndIf}
    DetailPrint "Используется существующий PostgreSQL: $PgHost:$PgPort"
    !insertmacro LOG "Используется существующий сервер $PgHost:$PgPort"
    Goto pg_wait_tcp
  ${EndIf}

  ${If} $PgMode == "auto"
    ${If} $Bundled == "1"
      ${AndIf} ${FileExists} "$PgInstaller"
      StrCpy $PgMode "file"
      !insertmacro LOG "Используется офлайн-пакет из установщика: $PgInstaller"
    ${EndIf}
  ${EndIf}
  ${If} $PgMode == "auto"
    DetailPrint "Загрузка PostgreSQL ${PG_VER} (~350 МБ)…"
    !insertmacro LOG "Загрузка PostgreSQL: ${PG_URL}"
    !insertmacro RUN "Загрузка установщика PostgreSQL (curl)" 'curl.exe -L --retry 3 --connect-timeout 30 -o "$TEMP\postgresql-setup.exe" "${PG_URL}"'
    ${If} $0 != 0
      !insertmacro RUN "Повторная загрузка (PowerShell)" 'powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri ${PG_URL} -OutFile "$TEMP\postgresql-setup.exe""'
    ${EndIf}
    ${IfNot} ${FileExists} "$TEMP\postgresql-setup.exe"
      !insertmacro FAILMSG "Не удалось скачать PostgreSQL (нет интернета или доступ запрещён). Скачайте postgresql-16.x-windows-x64.exe на ПК с интернетом и запустите установку с /PGMODE=file /PGFILE=<путь> либо используйте SUP-IP-Setup-full.exe с встроенным пакетом." 3
    ${EndIf}
    FileOpen $4 "$TEMP\postgresql-setup.exe" r
    FileSeek $4 0 END $5
    FileClose $4
    IntOp $1 $5 / 1048576
    !insertmacro LOG "Загружено: $1 МБ ($5 байт)"
    ${If} $1 < 100
      ${If} $Bundled == "1"
        ${AndIf} ${FileExists} "$PgInstaller"
        !insertmacro LOG "Загрузка неполна — используется офлайн-пакет из установщика"
        StrCpy $PgMode "file"
      ${Else}
        !insertmacro FAILMSG "Загруженный файл PostgreSQL повреждён или неполон ($1 МБ). Повторите установку или используйте офлайн-файл (SUP-IP-Setup-full.exe)." 3
      ${EndIf}
    ${EndIf}
    StrCpy $PgInstaller "$TEMP\postgresql-setup.exe"
  ${EndIf}

  ; обновление СУП-ИП поверх работающего PostgreSQL той же версии: СУБД не трогаем
  ${If} $PgService == "postgresql-x64-${PG_VER}"
    StrCpy $R7 "try{$$c=New-Object Net.Sockets.TcpClient;$$c.Connect('$PgHost',$PgPort);$$c.Close();exit 0}catch{exit 1}"
    nsExec::ExecToStack 'powershell -NoProfile -Command "$R7"'
    Pop $0
    Pop $3
    ${If} $0 == 0
      !insertmacro LOG "PostgreSQL ${PG_VER} уже установлен и принимает соединения на $PgHost:$PgPort — повторная установка СУБД пропущена"
      DetailPrint "PostgreSQL ${PG_VER} уже установлен — установка СУБД пропущена"
      Goto pg_wait_tcp
    ${EndIf}
  ${EndIf}

  DetailPrint "Тихая установка PostgreSQL (2–5 минут)…"
  !insertmacro RUN "Установка PostgreSQL из $PgInstaller" '"$PgInstaller" --mode unattended --unattendedmodeui none --superpassword "$PgPass" --serverport $PgPort --servicename postgresql-x64-${PG_VER} --disable-components stackbuilder'
  ${If} $0 != 0
    !insertmacro FAILMSG "Установка PostgreSQL завершилась с кодом $0. Частые причины: пароль не соответствует политике сложности, порт $PgPort занят, требуется перезагрузка." 3
  ${EndIf}
  StrCpy $PgService "postgresql-x64-${PG_VER}"
  StrCpy $PgHost "127.0.0.1"

  pg_wait_tcp:
  ; ожидание готовности СУБД (ТЗ §7.3 п.7)
  StrCpy $2 0
  pg_wait:
    StrCpy $R7 "try{$$c=New-Object Net.Sockets.TcpClient;$$c.Connect('$PgHost',$PgPort);$$c.Close();exit 0}catch{exit 1}"
    nsExec::ExecToStack 'powershell -NoProfile -Command "$R7"'
    Pop $0
    Pop $3
    ${If} $0 == 0
      !insertmacro LOG "PostgreSQL принимает соединения на $PgHost:$PgPort (попытка $2)"
      Goto pg_ready
    ${EndIf}
    IntOp $2 $2 + 1
    ${If} $2 > 40
      !insertmacro FAILMSG "PostgreSQL не отвечает на $PgHost:$PgPort. Проверьте службу и параметры подключения." 3
    ${EndIf}
    Sleep 3000
    Goto pg_wait
  pg_ready:
SectionEnd

Section "Настройка" SEC_CONFIG
  !insertmacro LOG "--- Раздел: мастер настройки ядра ---"
  ${If} $Repair == "1"
    !insertmacro LOG "Восстановление: БД, схема и служба не пересоздаются"
    !insertmacro RUN "Восстановление: запуск службы" '"$INSTDIR\SUP-IP.exe" --service start'
    Goto config_shortcuts
  ${EndIf}
  FileOpen $0 "$INSTDIR\install.ini" w
  FileWrite $0 "[install]$\r$\n"
  FileWrite $0 "pg_host=$PgHost$\r$\n"
  FileWrite $0 "pg_port=$PgPort$\r$\n"
  FileWrite $0 "pg_super=postgres$\r$\n"
  FileWrite $0 "pg_super_pass=$PgPass$\r$\n"
  FileWrite $0 "app_db=supip$\r$\n"
  FileWrite $0 "app_user=supip$\r$\n"
  ; Пароль роли приложения не задаётся: мастер сгенерирует стойкий и сохранит его в supip.ini
  ; (стандартный «supip» рабочий профиль отклоняет — установка обрывалась на DEFAULT_SECRET).

  FileWrite $0 "port=$Port$\r$\n"
  FileWrite $0 "host=0.0.0.0$\r$\n"
  FileWrite $0 "https=$UseHttps$\r$\n"
  FileWrite $0 "admin_pass=$AdminPass$\r$\n"
  FileWrite $0 "service=1$\r$\n"
  FileClose $0
  ; P1 аудита v1.40.0: на время жизни install.ini (секреты в открытом виде) —
  ; доступ только группе Администраторы (SID S-1-5-32-544, не зависит от локали).
  nsExec::ExecToLog 'icacls "$INSTDIR\install.ini" /inheritance:r /grant:r *S-1-5-32-544:F'
  Pop $0
  !insertmacro RUN "Мастер настройки: БД · схема · HTTPS · служба · брандмауэр" '"$INSTDIR\SUP-IP.exe" --install-auto "$INSTDIR\install.ini"'
  ; Секреты удаляются сразу после возврата мастера — на ЛЮБОМ пути (прежняя версия
  ; оставляла install.ini с паролями на диске при отказе установки).
  Delete "$INSTDIR\install.ini"
  ${If} $0 == 4
    !insertmacro LOG "ВНИМАНИЕ: мастер настройки завершён, но служба не подняла сервер (код 4)"
    !insertmacro RUN "Повторный запуск службы СУП-ИП" '"$INSTDIR\SUP-IP.exe" --service start'
    !insertmacro RUN "Повторная проверка работоспособности" '"$INSTDIR\SUP-IP.exe" --health'
    ${If} $0 != 0
      !insertmacro LOG "СЕРВЕР НЕ ПОДНЯТ: откат программы"
      Call RestoreProgram
      !insertmacro FAILMSG "Программа установлена и настроена, но сервер не отвечает (код $0). Запустите службу: sc start SUP-IP; проверка: SUP-IP.exe --health. Отчёт: $INSTDIR\data\install-report.txt; журналы: installer.log, setup.log, supip.log." 6
    ${Else}
      !insertmacro LOG "Служба поднята повторным запуском — сервер отвечает"
    ${EndIf}
  ${ElseIf} $0 != 0
    Call RestoreProgram
    !insertmacro FAILMSG "Настройка не завершена (код $0). Отчёт: $INSTDIR\data\install-report.txt; журналы: installer.log, setup.log. Пришлите эти файлы для разбора ошибки." 6
  ${EndIf}
  config_shortcuts:
  !insertmacro RUN "Проверка работоспособности" '"$INSTDIR\SUP-IP.exe" --health'
  ${If} $0 == 0
    !insertmacro LOG "Проверка работоспособности: сервер отвечает, установка исправна"
  ${Else}
    !insertmacro LOG "ВНИМАНИЕ: проверка работоспособности · код $0 (сервер не отвечает)"
  ${EndIf}
  ; журнал установки — в каталог программы (доступен из M14)
  FileClose $LogFile
  CopyFiles /SILENT "$TEMP\SUP-IP-Setup.log" "$INSTDIR\data\logs\installer.log"
  FileOpen $LogFile "$LogPath" a
  FileSeek $LogFile 0 END
  !insertmacro LOG "Журнал установки скопирован в $INSTDIR\data\logs\installer.log"
  ; Ярлыки и регистрация
  CreateDirectory "$SMPROGRAMS\SUP-IP"
  CreateShortcut "$SMPROGRAMS\SUP-IP\СУП-ИП (открыть клиент).lnk" "https://localhost:$Port"
  CreateShortcut "$SMPROGRAMS\SUP-IP\Отчёт об установке.lnk" "$INSTDIR\data\install-report.txt"
  CreateShortcut "$SMPROGRAMS\SUP-IP\Журнал установки.lnk" "$INSTDIR\data\logs\installer.log"
  CreateShortcut "$SMPROGRAMS\SUP-IP\Журнал настройки.lnk" "$INSTDIR\data\logs\setup.log"
  CreateShortcut "$SMPROGRAMS\SUP-IP\Журнал работы сервера.lnk" "$INSTDIR\data\logs\supip.log"
  CreateShortcut "$SMPROGRAMS\SUP-IP\Запуск сервера (служба).lnk" "$INSTDIR\SUP-IP.exe" "--service start"
  CreateShortcut "$SMPROGRAMS\SUP-IP\Остановка сервера (служба).lnk" "$INSTDIR\SUP-IP.exe" "--service stop"
  CreateShortcut "$SMPROGRAMS\SUP-IP\Состояние службы.lnk" "$SYSDIR\cmd.exe" '/k ""$INSTDIR\SUP-IP.exe" --service status"'
  CreateShortcut "$SMPROGRAMS\SUP-IP\Проверка работоспособности.lnk" "$SYSDIR\cmd.exe" '/k ""$INSTDIR\SUP-IP.exe" --health"'
  CreateShortcut "$SMPROGRAMS\SUP-IP\Удалить СУП-ИП.lnk" "$INSTDIR\uninstall.exe"
  WriteRegStr HKLM "Software\SUP-IP" "InstallDir" "$INSTDIR"
  WriteRegStr HKLM "Software\SUP-IP" "Version" "${VERSION}"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\SUP-IP" "DisplayName" "${DISPLAY}"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\SUP-IP" "DisplayVersion" "${VERSION}"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\SUP-IP" "UninstallString" "$INSTDIR\uninstall.exe"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\SUP-IP" "Publisher" "SUP-IP"
  WriteUninstaller "$INSTDIR\uninstall.exe"
  ${If} $0 == 0
    !insertmacro LOG "УСТАНОВКА ЗАВЕРШЕНА: порт $Port · служба СУП-ИП работает · ярлыки созданы"
  ${Else}
    !insertmacro LOG "УСТАНОВКА ЗАВЕРШЕНА С ПРЕДУПРЕЖДЕНИЕМ: порт $Port · служба не поднята (код $0) · ярлыки созданы"
  ${EndIf}
  ; Копия журнала делалась до записи итога — дописываем её ещё раз, иначе в
  ; data\logs\installer.log нет строки о завершении и ярлыках.
  FileClose $LogFile
  CopyFiles /SILENT "$TEMP\SUP-IP-Setup.log" "$INSTDIR\data\logs\installer.log"
  FileOpen $LogFile "$LogPath" a
  FileSeek $LogFile 0 END
SectionEnd

Function .onInstFailed
  !insertmacro LOG "УСТАНОВКА ПРЕРВАНА (см. записи выше)"
  Delete "$INSTDIR\install.ini"   ; секреты не остаются на диске при отказе установки
  Delete "$TEMP\supip-cmd.bat"
  FileClose $LogFile
  CreateDirectory "$INSTDIR\data\logs"
  CopyFiles /SILENT "$TEMP\SUP-IP-Setup.log" "$INSTDIR\data\logs\installer.log"
FunctionEnd

Section "Uninstall"
  SetShellVarContext all
  StrCpy $LogPath "$TEMP\SUP-IP-Uninstall.log"
  !insertmacro LOG_NEW "$TEMP\SUP-IP-Uninstall.log" "$TEMP\SUP-IP-Uninstall.prev.log"
  !insertmacro LOG "Удаление СУП-ИП ${VERSION}"
  !insertmacro URUN "Остановка службы" '"$INSTDIR\SUP-IP.exe" --service stop'
  !insertmacro URUN "Удаление службы" '"$INSTDIR\SUP-IP.exe" --service remove'
  !insertmacro URUN "Удаление правила брандмауэра" 'netsh advfirewall firewall delete rule name=SUP-IP'
  ; Служба останавливается асинхронно, EXE может быть ещё занят: без паузы Delete
  ; молча не срабатывает и «удаление» оставляет файлы программы.
  Sleep 3000
  Delete "$INSTDIR\SUP-IP.exe"
  ${If} ${FileExists} "$INSTDIR\SUP-IP.exe"
    Sleep 5000
    Delete "$INSTDIR\SUP-IP.exe"
  ${EndIf}
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\CHANGELOG.md"
  Delete "$INSTDIR\uninstall.exe"
  RMDir /r "$INSTDIR\installer"
  RMDir /r "$SMPROGRAMS\SUP-IP"
  DeleteRegKey HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\SUP-IP"
  ; Тихий режим: диалог не показывается (иначе удаление «висит» на невидимом окне),
  ; действует выбор по умолчанию — данные сохраняются.
  ${If} ${Silent}
    !insertmacro LOG "Тихое удаление: данные сохраняются (по умолчанию)"
    Goto keepdata
  ${EndIf}
  MessageBox MB_YESNO|MB_DEFBUTTON2|MB_ICONQUESTION "Удалить также данные (БД PostgreSQL, файлы документов, резервные копии, журналы)?$\r$\nПо умолчанию данные СОХРАНЯЮТСЯ." IDYES deldata IDNO keepdata
  deldata:
    RMDir /r "$INSTDIR\data"
    !insertmacro LOG "Каталог данных удалён по выбору пользователя"
    MessageBox MB_ICONINFORMATION "Каталог данных удалён. БД PostgreSQL удалите средствами pgAdmin/psql (DROP DATABASE supip)."
    Goto done
  keepdata:
    DetailPrint "Данные сохранены: $INSTDIR\data и БД PostgreSQL."
    !insertmacro LOG "Данные сохранены"
  done:
  DeleteRegKey HKLM "Software\SUP-IP"
  RMDir "$INSTDIR"
  !insertmacro LOG "Удаление завершено"
  ; Копия делается только после закрытия журнала: открытый файл CopyFiles не копирует.
  FileClose $LogFile
  ${If} ${FileExists} "$INSTDIR\data\logs"
    CopyFiles /SILENT "$TEMP\SUP-IP-Uninstall.log" "$INSTDIR\data\logs\uninstaller.log"
  ${EndIf}
SectionEnd
opyFiles не копирует.
  FileClose $LogFile
  ${If} ${FileExists} "$INSTDIR\data\logs"
    CopyFiles /SILENT "$TEMP\SUP-IP-Uninstall.log" "$INSTDIR\data\logs\uninstaller.log"
  ${EndIf}
SectionEnd
 журнала: открытый файл CopyFiles не копирует.
  FileClose $LogFile
  ${If} ${FileExists} "$INSTDIR\data\logs"
    CopyFiles /SILENT "$TEMP\SUP-IP-Uninstall.log" "$INSTDIR\data\logs\uninstaller.log"
  ${EndIf}
SectionEnd
