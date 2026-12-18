#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания комплектности и целостности шрифтов генератора (L-06).

Вёрстка PDF настроена под конкретный файл DejaVuSans. Набор проверяет, что:
  • файлы в поставке совпадают с эталоном по SHA-256 (подмена ломает метрики);
  • шрифт разбирается и содержит кириллицу;
  • PDF действительно встраивает шрифт (Identity-H, /FontFile2), а не ссылается на системный;
  • при отсутствии/подмене шрифта генератор не выдаёт «тихо другой» документ:
    либо понятный отказ, либо предупреждение о подстановке;
  • поставка (exe, серверный архив) содержит шрифты.

Сервер и БД не нужны: python3 tests/fonts_test.py
"""
import io, os, shutil, struct, sys, tempfile, zipfile

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
sys.path.insert(0, APP)
import docgen

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        print("  FAIL " + name + ("  " + str(extra) if extra else ""))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def sample():
    d = docgen.Document("Проба шрифта", subtitle="Кириллица: ёжик — 42 ₽")
    d.h1("1. Заголовок").p("Абзац с кириллицей и Latin: Ёжик, тест 123.")
    d.table(["№", "Проверка"], [[1, "Кириллица"]], widths=[0.5, 3])
    return d


def with_fonts(font_dir, search):
    """Подмена каталога поиска шрифтов на время проверки."""
    saved = (docgen.FONT_DIR, list(docgen.FONT_SEARCH_DIRS), dict(docgen._FONT_CACHE))
    docgen.FONT_DIR = font_dir
    docgen.FONT_SEARCH_DIRS = tuple(search)
    docgen._FONT_CACHE.clear()
    return saved


def restore(saved):
    docgen.FONT_DIR, dirs, cache = saved
    docgen.FONT_SEARCH_DIRS = tuple(dirs)
    docgen._FONT_CACHE.clear()
    docgen._FONT_CACHE.update(cache)


def main():
    print("== Эталонные шрифты в поставке (L-06) ==")
    check("в генераторе зафиксирован перечень эталонных шрифтов",
          set(docgen.FONT_SHA256) == {"DejaVuSans.ttf", "DejaVuSans-Bold.ttf"},
          sorted(docgen.FONT_SHA256))
    fr = docgen.font_report()
    print("  каталог шрифтов:", fr["dir"])
    check("каталог шрифтов — assets/fonts поставки",
          os.path.abspath(fr["dir"]) == os.path.abspath(os.path.join(APP, "assets", "fonts")),
          fr["dir"])
    check("оба файла найдены", not fr["missing"], fr["missing"])
    check("файлы совпадают с эталоном по SHA-256", not fr["changed"], fr["changed"])
    check("отчёт о шрифтах — «исправно»", fr["ok"] is True and fr["pdf"] is True, fr)
    check("шрифты взяты из поставки, а не из системы", fr["fallback"] is False, fr)
    for name, info in sorted(fr["files"].items()):
        check("%s: размер правдоподобен (0,3…1,5 МБ)" % name,
              300000 < os.path.getsize(info["path"]) < 1600000, os.path.getsize(info["path"]))
        check("%s: сигнатура TrueType" % name,
              open(info["path"], "rb").read(4) in (b"\x00\x01\x00\x00", b"true", b"OTTO"))
    check("у каждого эталонного файла есть лицензия в поставке",
          os.path.isfile(os.path.join(fr["dir"], "LICENSE-DejaVu.txt")))

    print("== Разбор шрифта и кириллица ==")
    font = docgen.TTFont(os.path.join(fr["dir"], "DejaVuSans.ttf"))
    check("единиц на em — 2048", font.upem == 2048, font.upem)
    check("глифов больше тысячи", font.num_glyphs > 1000, font.num_glyphs)
    cyr = [ord(c) for c in "АБВЁжя"]
    check("cmap содержит кириллицу", all(font.cmap.get(c) for c in cyr),
          [c for c in cyr if not font.cmap.get(c)])
    check("cmap содержит латиницу", all(font.cmap.get(ord(c)) for c in "AZaz"))
    check("метрики ширины посчитаны", len(font.advances) == font.num_glyphs,
          (len(font.advances), font.num_glyphs))

    print("== PDF встраивает эталонный шрифт ==")
    b = docgen.pdf(sample())
    check("PDF построен", b[:4] == b"%PDF" and len(b) > 2000, len(b))
    check("шрифт встроен как FontFile2 (подмножество TrueType)", b"/FontFile2" in b)
    check("кодировка Identity-H", b"/Identity-H" in b)
    check("в документе базовое имя эталонного шрифта", b"/BaseFont /DejaVu" in b)
    check("таблица ToUnicode для копирования текста", b"/ToUnicode" in b)
    check("оба начертания встроены (два FontFile2)", b.count(b"/FontFile2") == 2,
          b.count(b"/FontFile2"))
    bold_doc = docgen.Document("Жирный")
    bold_doc.h1("Раздел")
    check("полужирное начертание встраивается отдельным потоком",
          b"/DejaVuBold" in docgen.pdf(bold_doc))
    check("форматы объявлены доступными", docgen.available()["pdf"] is True)

    print("== Подмена шрифта: предупреждение, а не «тихо другой» PDF ==")
    tmp = tempfile.mkdtemp(prefix="supip-fonts-")
    try:
        broken = os.path.join(tmp, "DejaVuSans.ttf")
        shutil.copy(os.path.join(fr["dir"], "DejaVuSans.ttf"), broken)
        with open(broken, "ab") as f:  # тот же файл, но изменённый — отпечаток не сойдётся
            f.write(b"\x00")
        shutil.copy(os.path.join(fr["dir"], "DejaVuSans-Bold.ttf"), tmp)
        saved = with_fonts(tmp, [])
        rep = docgen.font_report()
        check("изменённый файл распознан", rep["changed"] == ["DejaVuSans.ttf"], rep["changed"])
        check("отчёт о шрифтах — «не эталон»", rep["ok"] is False and rep["pdf"] is True, rep)
        docgen.pdf(sample())
        check("подмена зафиксирована предупреждением",
              any("не совпадает с эталоном" in w for w in docgen.font_report()["warnings"]),
              docgen.font_report()["warnings"])

        print("== Шрифта нет: понятный отказ вместо пустого PDF ==")
        empty = os.path.join(tmp, "empty")
        os.makedirs(empty, exist_ok=True)
        with_fonts(empty, [])
        rep = docgen.font_report()
        check("отсутствие шрифтов видно в отчёте", rep["pdf"] is False and rep["missing"], rep)
        check("доступность PDF снята", docgen.available()["pdf"] is False)
        msg = ""
        try:
            docgen.pdf(sample())
        except RuntimeError as e:
            msg = str(e)
        except Exception as e:  # noqa: BLE001 — любой иной тип ошибки недопустим
            msg = "не тот тип: %s: %s" % (type(e).__name__, e)
        check("генератор отказывает понятным сообщением",
              "assets/fonts" in msg and "--selftest" in msg, msg)
        check("в сообщении нет трассировки/английского текста",
              "Traceback" not in msg and "No such file" not in msg, msg)

        print("== Резервное место: подстановка с предупреждением ==")
        with_fonts(empty, [tmp])
        docgen._FONT_WARNINGS.clear()
        check("шрифт найден в резервном каталоге", docgen.font_report()["pdf"] is True)
        docgen.pdf(sample())
        warns = docgen.font_report()["warnings"]
        check("подстановка шрифта отмечена предупреждением",
              any("вне поставки" in w for w in warns), warns)
    finally:
        restore(saved)
        shutil.rmtree(tmp, ignore_errors=True)
    check("после проверок используется эталонный шрифт поставки",
          docgen.font_report()["ok"] is True and docgen.font_report()["fallback"] is False)

    print("== Шрифты в поставке ==")
    bat = read(os.path.join(APP, "build_exe.bat"))
    check("exe собирается со шрифтами (--add-data assets)",
          '--add-data "assets;assets"' in bat)
    nsi = read(os.path.join(APP, "installer", "setup.nsi"))
    check("установщик ставит exe со шрифтами внутрь",
          'File "..\\dist\\SUP-IP.exe"' in nsi, "нет строки File в setup.nsi")
    build = read(os.path.join(ROOT, "tools", "build_full_installer.py"))
    skip_line = [ln for ln in build.splitlines() if ln.startswith("SKIP_DIRS")][0]
    check("единый установщик не исключает assets из поставки", "assets" not in skip_line,
          skip_line)
    check("единый установщик упаковывает каталог приложения целиком",
          "iter_tree(APP" in build or "iter_tree(base" in build)
    zpath = os.path.join(ROOT, "SUP-IP_server.zip")
    if os.path.isfile(zpath):
        names = zipfile.ZipFile(zpath).namelist()
        check("серверный архив содержит эталонный шрифт",
              any(n.endswith("assets/fonts/DejaVuSans.ttf") for n in names))
        check("серверный архив содержит полужирный шрифт",
              any(n.endswith("assets/fonts/DejaVuSans-Bold.ttf") for n in names))

    print("== Самотестирование сообщает о состоянии шрифтов ==")
    srv = read(os.path.join(APP, "server.py"))
    check("--selftest использует отчёт о шрифтах", "docgen.font_report()" in srv)
    check("--selftest печатает совпадение с эталоном", "SHA-256 совпадает" in srv)
    check("--selftest сообщает об отличии от эталона", "отличаются от эталона" in srv)
    check("--selftest сообщает о подстановке шрифта", "Шрифты: ВНИМАНИЕ" in srv)

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
