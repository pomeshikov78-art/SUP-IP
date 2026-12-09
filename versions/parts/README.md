# Автономный установщик SUP-IP-Setup-full-Arena-1.41.0.exe — по частям

Единый exe (413.5 МиБ) превышает лимит GitHub на один файл в git (100 МиБ), поэтому
в ветке он хранится **пятью частями** (каждая ≤ 90 МиБ). После скачивания всех частей
соберите исходный exe одним из способов ниже. Контрольная сумма сверяется автоматически.

**SHA-256 исходного exe:** `5d1309a301a8380c541b2ec34e753078ac79bddd20d6de1f43b61627a75e1347`
**Размер:** 433 612 815 байт.

## Части

| Файл | Размер |
|---|---|
| SUP-IP-Setup-full-Arena-1.41.0.exe.part01 | 94 371 840 |
| SUP-IP-Setup-full-Arena-1.41.0.exe.part02 | 94 371 840 |
| SUP-IP-Setup-full-Arena-1.41.0.exe.part03 | 94 371 840 |
| SUP-IP-Setup-full-Arena-1.41.0.exe.part04 | 94 371 840 |
| SUP-IP-Setup-full-Arena-1.41.0.exe.part05 | 56 125 455 |

## Сборка (Windows)

Положите все 5 частей и `СОБРАТЬ-EXE.bat` в один каталог, запустите bat:
```
СОБРАТЬ-EXE.bat
```
Он склеит части в `SUP-IP-Setup-full-Arena-1.41.0.exe` и покажет SHA-256 (certutil).

Вручную:
```
copy /b part01+part02+part03+part04+part05 SUP-IP-Setup-full-Arena-1.41.0.exe
certutil -hashfile SUP-IP-Setup-full-Arena-1.41.0.exe SHA256
```

## Сборка (любая ОС, Python 3)

```
python3 assemble.py
```
Склеивает и автоматически сверяет SHA-256; при расхождении удаляет битый результат.

## Альтернатива без склейки

Готовый single-file exe опубликован активом Release:
- https://github.com/pomeshikov78-art/SUP-IP/releases/tag/v1.41.0
- прямая ссылка: https://github.com/pomeshikov78-art/SUP-IP/releases/download/v1.41.0/SUP-IP-Setup-full-Arena-1.41.0.exe

Если прямая ссылка не скачивается (ограничения сети), используйте зеркало GitHub Release
(подставьте свой рабочий прокси-зеркало), например:
```
https://mirror.ghproxy.com/https://github.com/pomeshikov78-art/SUP-IP/releases/download/v1.41.0/SUP-IP-Setup-full-Arena-1.41.0.exe
```
либо скачайте части из ветки и склейте (выше) — это не зависит от зеркал.

## Запуск установки и настройки

Двойной щелчок по exe → мастер. Тихо:
```
SUP-IP-Setup-full-Arena-1.41.0.exe /S /PGMODE=auto /PGSUPERPASS=<пароль_СУБД> /ADMINPASS=<пароль_админа_12+> /PORT=8443 /HTTPS=1
```
Подробнее: `versions/УСТАНОВКА-EXE.md`.
