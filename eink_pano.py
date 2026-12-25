#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
E-Paper Panosu v5 — sadece ÖNEMLİ işler
Pi Zero 2 W + Waveshare 2.13" (V3 sürücü)

Todoist'te "onemli" etiketli açık görevleri gösterir (bugün, gecikmiş, tarihsiz).
Görev tamamlanınca en geç 1-2 dakika içinde ekrandan kalkar.
Todoist token'ı: ~/.todoist_token (PC'den pano_todoist_token.bat ile yüklenir)
"""

import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont

LIB = os.path.expanduser("~/e-Paper/RaspberryPi_JetsonNano/python/lib")
if os.path.exists(LIB):
    sys.path.insert(0, LIB)

# ================= AYAR =================
EPD_VERSION = "V3"   # senin kartında test: V3
INA219_ADDR = 0x43   # Waveshare UPS HAT (C) I2C adresi
ROTATE_180 = True    # ekran ters takılıysa True
QUERY = "@onemli & (today | overdue | no date)"
TODO_REFRESH = 60    # Todoist'ten çekme aralığı (sn)
TOKEN_FILE = os.path.expanduser("~/.todoist_token")
NIGHT = (20 * 60, 4 * 60 + 30)   # 20:00-04:30: saat 30 dk'da bir yenilenir
# ========================================

_todo = {"t": 0, "tasks": [], "err": ""}


def fetch_todo():
    """(görevler, hata) döndürür; bağlantı koparsa son listeyi korur."""
    if _todo["t"] and time.time() - _todo["t"] < TODO_REFRESH:
        return _todo["tasks"], _todo["err"]
    _todo["t"] = time.time()
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            tok = f.read().strip()
    except OSError:
        _todo["err"] = "Todoist token yok"
        return _todo["tasks"], _todo["err"]
    try:
        tasks, cursor = [], None
        for _ in range(5):
            q = {"query": QUERY, "limit": 200}
            if cursor:
                q["cursor"] = cursor
            req = urllib.request.Request(
                "https://api.todoist.com/api/v1/tasks/filter?" + urllib.parse.urlencode(q),
                headers={"Authorization": "Bearer " + tok})
            with urllib.request.urlopen(req, timeout=20) as r:
                j = json.load(r)
            tasks += j.get("results", [])
            cursor = j.get("next_cursor")
            if not cursor:
                break
        out = []
        for t in tasks:
            due = (t.get("due") or {}).get("date") or ""
            hm = due[11:16] if len(due) > 10 else ""
            out.append({"c": t.get("content", ""), "hm": hm, "p": t.get("priority", 1),
                        "o": t.get("child_order") or 0})
        out.sort(key=lambda x: (x["hm"] or "99:99", -x["p"], x["o"]))
        _todo["tasks"], _todo["err"] = out, ""
    except Exception:
        _todo["err"] = "Todoist bağlantısı yok"
    return _todo["tasks"], _todo["err"]

# ---- Waveshare UPS HAT (C): INA219 pil okuma ----
try:
    import smbus
    _bus = smbus.SMBus(1)
except Exception:
    _bus = None

def _ina_word(reg):
    d = _bus.read_i2c_block_data(INA219_ADDR, reg, 2)
    return (d[0] << 8) | d[1]

_ina_ready = False
def _ina_init():
    global _ina_ready
    if _bus is None:
        return
    try:
        # kalibrasyon: 0.1Ω shunt, ~3.2A aralık (Waveshare örneğiyle uyumlu)
        cal = 4096
        _bus.write_i2c_block_data(INA219_ADDR, 0x05, [(cal >> 8) & 0xFF, cal & 0xFF])
        cfg = 0x19FF   # 32V, 12bit, sürekli ölçüm
        _bus.write_i2c_block_data(INA219_ADDR, 0x00, [(cfg >> 8) & 0xFF, cfg & 0xFF])
        _ina_ready = True
    except Exception:
        _ina_ready = False

def get_battery():
    """(yüzde, şarj_mı) döndürür; HAT yoksa None."""
    global _ina_ready
    if _bus is None:
        return None
    if not _ina_ready:
        _ina_init()
        if not _ina_ready:
            return None
    try:
        raw = _ina_word(0x02)
        volts = (raw >> 3) * 0.004          # bus voltajı
        pct = (volts - 3.0) / 1.2 * 100.0    # 3.0V boş – 4.2V dolu (LiPo)
        pct = max(0, min(100, round(pct)))
        cur_raw = _ina_word(0x04)
        if cur_raw > 32767:
            cur_raw -= 65536
        charging = cur_raw > 100             # + akım = şarj oluyor
        return (pct, charging)
    except Exception:
        _ina_ready = False
        return None

if EPD_VERSION == "V4":
    from waveshare_epd import epd2in13_V4 as epd_mod
elif EPD_VERSION == "V3":
    from waveshare_epd import epd2in13_V3 as epd_mod
else:
    from waveshare_epd import epd2in13_V2 as epd_mod

DAYS = ["PZT", "SAL", "ÇAR", "PER", "CUM", "CMT", "PAZ"]
MONTHS = ["OCA", "ŞUB", "MAR", "NİS", "MAY", "HAZ",
          "TEM", "AĞU", "EYL", "EKİ", "KAS", "ARA"]

FD = "/usr/share/fonts/truetype/dejavu"


def font(size, bold=True):
    return ImageFont.truetype(f"{FD}/DejaVuSans{'-Bold' if bold else ''}.ttf", size)


F_HDR, F_BADGE, F_TINY = font(14), font(11), font(10, False)
# Sığan en büyük yazı seçilir: (font, satır yüksekliği, görev başına en çok satır)
SIZES = [(font(20), 24, 3), (font(17), 21, 2), (font(15), 18, 2), (font(13), 16, 2), (font(13), 16, 1)]


def draw_header(d, now, W):
    d.rectangle((0, 0, W, 19), fill=0)
    d.text((4, 2), f"{now.day} {MONTHS[now.month-1]} {DAYS[now.weekday()]}", font=F_HDR, fill=255)
    clock = now.strftime("%H:%M")
    cw = d.textlength(clock, font=F_HDR)
    d.text((W - cw - 4, 2), clock, font=F_HDR, fill=255)
    bat = get_battery()
    if bat is None:
        return
    pct, charging = bat
    x1 = W - cw - 14
    x0, y0, bh = x1 - 22, 4, 11
    d.rectangle((x0, y0, x1, y0 + bh), outline=255, width=1)
    d.rectangle((x1 + 1, y0 + 3, x1 + 3, y0 + bh - 3), fill=255)
    fw = int(18 * pct / 100)
    if fw > 0:
        d.rectangle((x0 + 2, y0 + 2, x0 + 2 + fw, y0 + bh - 2), fill=255)
    label = ("⚡" if charging else "") + f"%{pct}"
    d.text((x0 - d.textlength(label, font=F_BADGE) - 5, 3), label, font=F_BADGE, fill=255)


def wrap(d, txt, f, maxw, maxl):
    """Metni satırlara böler; sığmazsa son satırı … ile keser. (satırlar, tam_sığdı_mı)"""
    lines, cur, full = [], "", True
    for w in txt.split():
        t = (cur + " " + w).strip()
        if d.textlength(t, font=f) <= maxw or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > maxl:
        lines = lines[:maxl]
        lines[-1] += "…"
        full = False
    for i, l in enumerate(lines):
        if d.textlength(l, font=f) > maxw:
            full = False
            l = l.rstrip("…")
            while len(l) > 1 and d.textlength(l + "…", font=f) > maxw:
                l = l[:-1].rstrip()
            lines[i] = l + "…"
    return lines, full


def render(now, tasks, err, W, H):
    img = Image.new("1", (W, H), 255)
    d = ImageDraw.Draw(img)
    draw_header(d, now, W)
    bottom = H - (13 if err else 1)
    if err:
        d.text((4, H - 13), "! " + err, font=F_TINY, fill=0)
    if not tasks:
        if not err:
            for txt, f, y in (("Önemli iş yok", font(22), 46), ("Hepsi tamam", font(13, False), 78)):
                d.text(((W - d.textlength(txt, font=f)) / 2, y), txt, font=f, fill=0)
        return img

    top, gap, x = 23, 3, 20
    texts = [(t["hm"] + " " if t["hm"] else "") + t["c"] for t in tasks]
    for f, lh, maxl in SIZES:
        rows = [wrap(d, t, f, W - x - 4, maxl) for t in texts]
        if all(r[1] for r in rows) and top + sum(len(r[0]) * lh + gap for r in rows) - gap <= bottom:
            break
    rows = [r[0] for r in rows]
    more = 0
    while len(rows) > 1 and top + sum(len(r) * lh + gap for r in rows) - gap > bottom - (13 if more else 0):
        rows.pop()
        more += 1
    y = top
    for r in rows:
        b = y + (lh - 11) // 2
        d.rectangle((5, b, 15, b + 10), outline=0, width=2)
        for l in r:
            d.text((x, y), l, font=f, fill=0)
            y += lh
        y += gap
    if more:
        txt = f"+{more} iş daha"
        d.text((W - d.textlength(txt, font=F_BADGE) - 4, bottom - 13), txt, font=F_BADGE, fill=0)
    return img


def main():
    epd = epd_mod.EPD()
    W, H = epd.height, epd.width   # yatay: 250×122
    last_key = None

    while True:
        now = datetime.now()
        tasks, err = fetch_todo()
        m = now.hour * 60 + now.minute
        night = m >= NIGHT[0] or m < NIGHT[1]
        block = (tuple((t["hm"], t["c"]) for t in tasks), err, now.date())
        key = (block, now.hour, now.minute // 30 if night else now.minute)

        if key != last_key:
            img = render(now, tasks, err, W, H)
            if ROTATE_180:
                img = img.rotate(180)
            buf = epd.getbuffer(img)
            if last_key is None or key[0] != last_key[0]:
                try:
                    epd.init(epd.FULL_UPDATE)      # V2 API
                except (AttributeError, TypeError):
                    epd.init()                      # V3/V4 API
                if hasattr(epd, "displayPartBaseImage"):
                    epd.displayPartBaseImage(buf)
                else:
                    epd.display(buf)
                try:
                    epd.init(epd.PART_UPDATE)
                except (AttributeError, TypeError):
                    pass
            else:
                epd.displayPartial(buf)
            last_key = key

        time.sleep(10)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        epd_mod.epdconfig.module_exit()
        sys.exit()
