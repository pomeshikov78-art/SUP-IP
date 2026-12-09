#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Склейка единого установщика СУП-ИП из частей (любая ОС).

Запуск: python3 assemble.py
Результат: SUP-IP-Setup-full-Arena-1.41.0.exe рядом с частями; SHA-256 сверяется автоматически.
"""
import glob
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "SUP-IP-Setup-full-Arena-1.41.0.exe")
SHA = "5d1309a301a8380c541b2ec34e753078ac79bddd20d6de1f43b61627a75e1347"
SIZE = 433612815

parts = sorted(glob.glob(os.path.join(HERE, "SUP-IP-Setup-full-Arena-1.41.0.exe.part*")))
if len(parts) != 5:
    sys.exit("Ожидалось 5 частей, найдено %d. Скачайте все части из versions/parts/." % len(parts))

h = hashlib.sha256()
total = 0
with open(OUT, "wb") as out:
    for p in parts:
        with open(p, "rb") as f:
            while True:
                b = f.read(1 << 20)
                if not b:
                    break
                out.write(b)
                h.update(b)
                total += len(b)

print("Склеено: %s (%d байт)" % (OUT, total))
print("SHA-256:", h.hexdigest())
if total != SIZE or h.hexdigest() != SHA:
    os.remove(OUT)
    sys.exit("ОШИБКА: контрольная сумма не совпала — части повреждены, скачайте заново.")
print("OK: установщик целостен. Запуск: двойной щелчок (мастер) или /S для тихой установки.")
