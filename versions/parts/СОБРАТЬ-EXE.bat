@echo off
rem СУП-ИП — сборка единого установщика из частей (Windows).
rem Части лежат рядом; результат: SUP-IP-Setup-full-Arena-1.41.0.exe (413.5 МиБ).
cd /d "%~dp0"
echo Склеиваю части...
copy /b "SUP-IP-Setup-full-Arena-1.41.0.exe.part01"+"SUP-IP-Setup-full-Arena-1.41.0.exe.part02"+"SUP-IP-Setup-full-Arena-1.41.0.exe.part03"+"SUP-IP-Setup-full-Arena-1.41.0.exe.part04"+"SUP-IP-Setup-full-Arena-1.41.0.exe.part05" "SUP-IP-Setup-full-Arena-1.41.0.exe" >nul
if errorlevel 1 ( echo ОШИБКА склейки & pause & exit /b 1 )
echo.
echo Контрольная сумма (SHA-256) должна быть:
echo   5d1309a301a8380c541b2ec34e753078ac79bddd20d6de1f43b61627a75e1347
certutil -hashfile "SUP-IP-Setup-full-Arena-1.41.0.exe" SHA256
echo.
echo Готово. Запуск установки и настройки: двойной щелчок по SUP-IP-Setup-full-Arena-1.41.0.exe
echo Тихо: SUP-IP-Setup-full-Arena-1.41.0.exe /S /PGMODE=auto /PGSUPERPASS=^<пароль_СУБД^> /ADMINPASS=^<пароль_админа_12+^> /PORT=8443 /HTTPS=1
pause
