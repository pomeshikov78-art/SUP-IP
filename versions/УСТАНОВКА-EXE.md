# Установка и настройка СУП-ИП через EXE (v1.41.0)

Единый установщик «всё в одном» запускает **и установку, и настройку** программы:
распаковывает поставку, ставит зависимости и PostgreSQL, создаёт БД/роль и схему,
настраивает HTTPS и службу Windows, создаёт ярлыки и открывает браузер. Оболочка —
нативный Windows x64 (`installer/full/setup_full.c`), настройка — `installer/setup_full.ps1`.

## Два артефакта

| Артефакт | Где | Размер | Состав | Площадка |
|---|---|---|---|---|
| **SUP-IP-Setup-full-Arena.exe** (автономный) | GitHub Release `v1.41.0` | 413.5 МиБ | приложение + docs + tools + tests + **Python 3.11 + wheels + PostgreSQL 16.4** | чистая Windows x64 **без сети и без предустановленных Python/СУБД** |
| **SUP-IP-Setup-Arena-1.41.0.exe** (лёгкий) | ветка `arena/3ae880f0-sup-ip`, `versions/` | 20.3 МиБ | приложение + docs + tools + tests | Windows x64 с **Python 3.10+** и доступным PostgreSQL (локально или в ЛВС) |

Контрольные суммы (SHA-256):
- автономный: `5d1309a301a8380c541b2ec34e753078ac79bddd20d6de1f43b61627a75e1347`
- лёгкий: `c943df5e61fb24116a494a4ff69c2403bcc8948dca8f217ec0cea7f1dc227d03`
- PostgreSQL 16.4 (закреплён): `f4bf0ac4b33471f18aad7d1d9cc52613003f3a3a612aae167366bf7f7840b2bc`

Автономный exe (413 МиБ) превышает лимит GitHub на файл в git (100 МиБ), поэтому
публикуется как актив Release; в ветке хранятся лёгкий exe, описи и контрольные суммы.

## Запуск

**Интерактивно:** двойной щелчок по exe → мастер установки и настройки (выбор каталога,
пароль администратора приложения, порт, HTTPS, источник PostgreSQL).

**Тихо (развёртывание парком / CI):**
```
SUP-IP-Setup-full-Arena.exe /S /PGMODE=auto /PGSUPERPASS=<пароль_СУБД> /ADMINPASS=<пароль_админа_12+> /PORT=8443 /HTTPS=1
```
- `/PGMODE=auto|file|exist` — источник PostgreSQL (автономный exe использует встроенный пакет);
- `/PGFILE=<путь>` — офлайн-установщик СУБД для `/PGMODE=file`;
- `/PGHOST= /PGPORT=` — адрес существующей СУБД для `/PGMODE=exist`;
- `/REPAIR` — восстановить файлы, не трогая БД и пароли; `/ALLOWDOWNGRADE` — разрешить понижение версии.

Коды возврата: 0 — успех; 2 — неверные параметры/площадка; 3 — нет источника СУБД;
4 — недопустимый пароль администратора; 5 — нет установки для восстановления;
6 — отказ мастера настройки или сервер не поднят; 7 — понижение версии.
Журнал: `%TEMP%\SUP-IP-Setup.log` → `<каталог>\data\logs\installer.log`; секреты маскируются,
`install.ini` и `supip-cmd.bat` удаляются сразу после использования.

## Воспроизведение сборки

```bash
# кросс-компилятор оболочки (Zig 0.13.0)
curl -L -o zig.tar.xz https://ziglang.org/download/0.13.0/zig-linux-x86_64-0.13.0.tar.xz
tar -xf zig.tar.xz && export ZIG=$PWD/zig-linux-x86_64-0.13.0/zig

# лёгкий exe (sources_kit)
python3 tools/build_full_installer.py

# автономный exe (standalone_offline) — подготовить компоненты:
#   sup-ip/installer/postgresql-setup.exe  (PG 16.4, SHA-256 сверяется сборщиком)
#   sup-ip/installer/runtime/python/**     (Python 3.11 embed + pip, python311._pth с Lib\site-packages и import site)
#   sup-ip/installer/wheels/*.whl          (psycopg2-binary 2.9.13 win_amd64 cp310–cp313)
python3 tools/build_full_installer.py --profile standalone_offline

# проверка целостности готового файла
python3 tools/build_full_installer.py --check dist/SUP-IP-Setup-full-Arena.exe
```

## Что проверено в этой среде

- сборка автономного профиля: 739 файлов, SHA-256 каждого сверен с описью (739/739);
- `installer_full_test.py`: **77 ok, 0 FAIL** (формат поставки, состав, оболочка, сценарии,
  негативные коды, регрессия на дублирование компонентов);
- сигнатура Windows PE (MZ) и 32-байтовый след — на месте.

**Ограничение (честно):** фактическая тихая установка на чистой Windows без сети проверяется
CI-задачей `windows-standalone-acceptance` (`.github/workflows/build.yml`) вне этой песочницы.
Здесь подтверждены сборка, целостность и контракты установщика; запуск на Windows — за CI.

## Исправления сборщика в этом выпуске

- `collect()`: крупные компоненты (wheels, runtime/python, postgresql-setup.exe) больше не
  дублируются общим обходом `sup-ip/` — автономный профиль собирался с падением на контроле уникальности.
- упаковка и проверка переведены на потоковую запись/чтение (порции по 1 МиБ): автономный
  профиль с PostgreSQL (~360 МБ) собирается и проверяется без загрузки всего payload в ОЗУ.
- регрессионная проверка в `installer_full_test.py` на однократное включение компонентов.
