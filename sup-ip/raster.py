# -*- coding: utf-8 -*-
"""СУП-ИП · растровая выгрузка представлений (PNG) без внешних зависимостей.

Генератор документов docgen формирует DOCX/XLSX/PDF/CSV/HTML; для графика M04 нужен
растровый снимок (TP-M04-27 «Экспорт PNG»), который вставляется в отчёты и презентации.
Здесь — минимальный кодировщик PNG (zlib + struct, только стандартная библиотека) и
точечный шрифт 5×7. Подписи выполняются кодами объектов и датами; кириллические
наименования транслитерируются, чтобы снимок читался без внешних шрифтов.

План, базовый план и факт рисуются раздельными полосами (AC-M04-17), критический путь
выделяется цветом, текущая дата — вертикальной линией.
"""
import struct
import zlib

FONT = {
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "11110", "10001", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "11110", "10000", "10000", "10000", "11111"),
    "F": ("11111", "10000", "11110", "10000", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01110"),
    "H": ("10001", "10001", "11111", "10001", "10001", "10001", "10001"),
    "I": ("11111", "00100", "00100", "00100", "00100", "00100", "11111"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "K": ("10001", "10010", "11100", "10100", "10010", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "01010", "00100", "00100", "00100", "01010", "10001"),
    "Y": ("10001", "01010", "00100", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11111", "00010", "00100", "00010", "00001", "10001", "01110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    ":": ("00000", "01100", "01100", "00000", "01100", "01100", "00000"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    "%": ("11001", "11010", "00010", "00100", "01000", "01011", "10011"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    "=": ("00000", "00000", "11111", "00000", "11111", "00000", "00000"),
    "#": ("01010", "11111", "01010", "01010", "01010", "11111", "01010"),
    "?": ("01110", "10001", "00001", "00010", "00100", "00000", "00100"),
}
TRANSLIT = {"а": "A", "б": "B", "в": "V", "г": "G", "д": "D", "е": "E", "ё": "E", "ж": "ZH",
            "з": "Z", "и": "I", "й": "Y", "к": "K", "л": "L", "м": "M", "н": "N", "о": "O",
            "п": "P", "р": "R", "с": "S", "т": "T", "у": "U", "ф": "F", "х": "KH", "ц": "TS",
            "ч": "CH", "ш": "SH", "щ": "SCH", "ъ": "", "ы": "Y", "ь": "", "э": "E", "ю": "YU", "я": "YA"}


def translit(text):
    out = []
    for ch in str(text or ""):
        low = ch.lower()
        if low in TRANSLIT:
            out.append(TRANSLIT[low])
        else:
            out.append(ch.upper())
    return "".join(out)


def text_width(text, scale=1):
    return len(str(text)) * 6 * scale


class Canvas:
    """Простой RGB-холст: прямоугольники, линии и текст точечным шрифтом."""

    def __init__(self, width, height, bg=(255, 255, 255)):
        self.w, self.h = int(width), int(height)
        self.px = bytearray(bytes(bg) * (self.w * self.h))

    def pixel(self, x, y, color):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.px[i:i + 3] = bytes(color)

    def rect(self, x, y, w, h, color, fill=True):
        x, y, w, h = int(x), int(y), int(w), int(h)
        if fill:
            for yy in range(max(0, y), min(self.h, y + h)):
                for xx in range(max(0, x), min(self.w, x + w)):
                    i = (yy * self.w + xx) * 3
                    self.px[i:i + 3] = bytes(color)
        else:
            for xx in range(x, x + w):
                self.pixel(xx, y, color)
                self.pixel(xx, y + h - 1, color)
            for yy in range(y, y + h):
                self.pixel(x, yy, color)
                self.pixel(x + w - 1, yy, color)

    def vline(self, x, y0, y1, color):
        for y in range(int(y0), int(y1)):
            self.pixel(int(x), y, color)

    def hline(self, x0, x1, y, color):
        for x in range(int(x0), int(x1)):
            self.pixel(x, int(y), color)

    def text(self, x, y, s, color=(30, 41, 59), scale=1):
        s = translit(s)
        cx = int(x)
        for ch in s:
            glyph = FONT.get(ch, FONT["?"])
            for ry, row in enumerate(glyph):
                for rx, bit in enumerate(row):
                    if bit == "1":
                        for dy in range(scale):
                            for dx in range(scale):
                                self.pixel(cx + rx * scale + dx, int(y) + ry * scale + dy, color)
            cx += 6 * scale
        return cx

    def png(self):
        raw = bytearray()
        stride = self.w * 3
        for y in range(self.h):
            raw.append(0)
            raw += self.px[y * stride:(y + 1) * stride]

        def chunk(tag, data):
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

        return (b"\x89PNG\r\n\x1a\n"
                + chunk(b"IHDR", struct.pack(">IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
                + chunk(b"IEND", b""))


PLAN = (37, 99, 235)
BASE = (148, 163, 184)
FACT = (22, 163, 74)
CRIT = (220, 38, 38)
GRID = (226, 232, 240)
INK = (30, 41, 59)
MUTED = (100, 116, 139)


def gantt_png(rows, frm, to, title="", today_=None, day_px=14, label_w=150, max_rows=60):
    """Растровый снимок графика: план / базовый план / факт раздельными полосами."""
    import datetime

    def pd(s):
        return datetime.date(int(s[:4]), int(s[5:7]), int(s[8:10]))

    rows = [r for r in rows if r.get("start") and r.get("end")][:max_rows]
    a, b = pd(frm), pd(to)
    days = max(1, (b - a).days + 1)
    day_px = max(4, min(40, int(day_px)))
    chart_w = days * day_px
    width = label_w + chart_w + 20
    row_h = 26
    head_h = 54
    height = head_h + row_h * max(1, len(rows)) + 46
    cv = Canvas(min(width, 6000), min(height, 6000))
    cv.rect(0, 0, cv.w, head_h - 18, (248, 250, 252))
    cv.text(10, 10, title or "GANTT", INK, 2)
    cv.text(10, 30, "%s / %s  ROWS %d" % (frm, to, len(rows)), MUTED, 1)
    # шкала дат
    for i in range(days):
        x = label_w + i * day_px
        d = a + datetime.timedelta(days=i)
        cv.vline(x, head_h - 18, cv.h - 40, GRID if d.weekday() < 5 else (241, 245, 249))
        if d.day == 1 or i == 0:
            cv.text(x + 2, head_h - 14, d.strftime("%d.%m"), MUTED, 1)
    if today_:
        t = pd(today_)
        if a <= t <= b:
            cv.vline(label_w + (t - a).days * day_px, head_h - 18, cv.h - 40, CRIT)
    for idx, r in enumerate(rows):
        y = head_h + idx * row_h
        cv.hline(0, cv.w, y + row_h - 1, GRID)
        code = str(r.get("code") or r.get("id") or "")[:18]
        cv.text(6, y + 4, code, CRIT if r.get("critical") else INK, 1)
        cv.text(6, y + 14, "%s%%" % int(r.get("progress") or 0), MUTED, 1)

        def bar(s, e, yy, hh, color, outline=False):
            if not s or not e:
                return
            s_d, e_d = pd(s), pd(e)
            if e_d < a or s_d > b:
                return
            x0 = label_w + max(0, (s_d - a).days) * day_px
            x1 = label_w + (min(days - 1, (e_d - a).days) + 1) * day_px
            cv.rect(x0, yy, max(2, x1 - x0), hh, color, fill=not outline)

        bar(r.get("start"), r.get("end"), y + 3, 7, CRIT if r.get("critical") else PLAN)
        bar(r.get("baselineStart"), r.get("baselineEnd"), y + 11, 4, BASE, outline=True)
        bar(r.get("actualStart"), r.get("actualEnd"), y + 17, 6, FACT)
    # легенда
    ly = cv.h - 30
    cv.rect(10, ly, 12, 8, PLAN)
    cv.text(28, ly, "PLAN", MUTED)
    cv.rect(90, ly, 12, 8, BASE, fill=False)
    cv.text(108, ly, "BASELINE", MUTED)
    cv.rect(200, ly, 12, 8, FACT)
    cv.text(218, ly, "FACT", MUTED)
    cv.rect(280, ly, 12, 8, CRIT)
    cv.text(298, ly, "CRITICAL / TODAY", MUTED)
    return cv
