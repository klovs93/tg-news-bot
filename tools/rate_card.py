"""Рисует картинку-таблицу курсов банков в стиле канала Pul va Bank."""
import math
import cairocffi as cairo

BG = (0.035, 0.105, 0.095)
CARD = (0.06, 0.16, 0.14)
ROW_A = (0.075, 0.19, 0.165)
ROW_B = (0.06, 0.16, 0.14)
GREEN = (0.20, 0.85, 0.55)
WHITE = (1, 1, 1)
MUTED = (0.62, 0.74, 0.70)
PALETTE = [(0.20, 0.85, 0.55), (0.30, 0.66, 0.96), (0.98, 0.72, 0.25), (0.93, 0.42, 0.45),
           (0.66, 0.52, 0.96), (0.25, 0.80, 0.82)]


def rrect(c, x, y, w, h, r):
    c.new_sub_path()
    c.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    c.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    c.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    c.close_path()


def text(c, s, x, y, size, color=WHITE, bold=False, align="l"):
    c.select_font_face("DejaVu Sans", cairo.FONT_SLANT_NORMAL,
                       cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    c.set_font_size(size)
    w = c.text_extents(s)[4]
    if align == "r":
        x -= w
    elif align == "c":
        x -= w / 2
    c.set_source_rgb(*color)
    c.move_to(x, y)
    c.show_text(s)
    return w


def num(v):
    return "{:,.0f}".format(v).replace(",", " ")


def draw(path, title_uz, title_ru, date, official, rows, fact, sample=False):
    """rows: [(bank, buy, sell)], official: (label, value)."""
    W, rh = 1080, 78
    top, bottom = 330, 250
    H = top + rh * len(rows) + bottom
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    c = cairo.Context(s)
    c.set_source_rgb(*BG); c.paint()
    # шапка
    g = cairo.LinearGradient(0, 0, W, 210); g.add_color_stop_rgb(0, 0.05, 0.30, 0.24); g.add_color_stop_rgb(1, 0.03, 0.15, 0.13)
    c.set_source(g); c.rectangle(0, 0, W, 210); c.fill()
    c.set_source_rgb(*GREEN); c.set_line_width(9); c.arc(92, 105, 46, 0, 2 * math.pi); c.stroke()
    c.set_line_cap(cairo.LINE_CAP_ROUND); c.set_line_width(11)
    for i, hgt in enumerate((16, 30, 44)):
        x = 92 + (i - 1) * 19; c.move_to(x, 127); c.line_to(x, 127 - hgt); c.stroke()
    text(c, title_uz, 165, 92, 40, WHITE, True)
    text(c, title_ru, 165, 140, 27, MUTED)
    rrect(c, W - 250, 52, 210, 106, 18); c.set_source_rgba(1, 1, 1, 0.08); c.fill()
    text(c, date[0], W - 145, 98, 30, WHITE, True, "c")
    text(c, date[1], W - 145, 138, 26, GREEN, True, "c")
    # официальный курс
    rrect(c, 40, 228, W - 80, 62, 16); c.set_source_rgb(*CARD); c.fill()
    text(c, official[0], 66, 269, 26, MUTED)
    text(c, official[1], W - 66, 270, 30, GREEN, True, "r")
    # заголовки колонок
    text(c, "BANK", 132, 318, 20, MUTED, True)
    text(c, "SOTIB OLADI · ПОКУПАЕТ", 760, 318, 20, MUTED, True, "r")
    text(c, "SOTADI · ПРОДАЁТ", W - 60, 318, 20, MUTED, True, "r")
    best_buy = max(r[1] for r in rows); best_sell = min(r[2] for r in rows)
    y = top
    for i, (bank, buy, sell) in enumerate(rows):
        c.set_source_rgb(*(ROW_A if i % 2 == 0 else ROW_B)); rrect(c, 40, y + 4, W - 80, rh - 8, 14); c.fill()
        col = PALETTE[i % len(PALETTE)]
        c.set_source_rgba(col[0], col[1], col[2], 0.18); c.arc(84, y + rh / 2, 24, 0, 2 * math.pi); c.fill()
        text(c, bank[0].upper(), 84, y + rh / 2 + 10, 28, col, True, "c")
        text(c, bank, 132, y + rh / 2 + 11, 31, WHITE, True)
        for val, xr, best in ((buy, 760, buy == best_buy), (sell, W - 60, sell == best_sell)):
            if best:
                c.select_font_face("DejaVu Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD); c.set_font_size(34)
                w = c.text_extents(num(val))[4]
                rrect(c, xr - w - 18, y + 14, w + 36, rh - 28, 14); c.set_source_rgba(0.20, 0.85, 0.55, 0.20); c.fill()
            text(c, num(val), xr, y + rh / 2 + 12, 34, GREEN if best else WHITE, True, "r")
        y += rh
    # пояснение
    y += 26
    rrect(c, 40, y, 22, 22, 6); c.set_source_rgba(0.20, 0.85, 0.55, 0.9); c.fill()
    text(c, "eng foydali kurs · самый выгодный курс", 76, y + 19, 23, MUTED)
    # факт дня
    y += 50
    rrect(c, 40, y, W - 80, 96, 18); c.set_source_rgb(*CARD); c.fill()
    text(c, "BILASIZMI?", 66, y + 38, 21, GREEN, True)
    text(c, fact, 66, y + 74, 24, WHITE)
    text(c, "@pulvabankuz", W / 2, H - 28, 26, MUTED, True, "c")
    if sample:
        c.save(); c.translate(W / 2, H / 2); c.rotate(-0.5)
        text(c, "NAMUNA · ОБРАЗЕЦ", 0, 0, 90, (1, 1, 1), True, "c") if False else None
        c.select_font_face("DejaVu Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD); c.set_font_size(86)
        w = c.text_extents("NAMUNA · ОБРАЗЕЦ")[4]; c.set_source_rgba(1, 1, 1, 0.07); c.move_to(-w / 2, 0); c.show_text("NAMUNA · ОБРАЗЕЦ")
        c.restore()
    s.write_to_png(path)


if __name__ == "__main__":
    rows = [("Agrobank", 12170, 12260), ("Anorbank", 12180, 12250), ("Asakabank", 12200, 12260),
            ("Asia Alliance Bank", 12185, 12255), ("Hamkorbank", 12160, 12270), ("InFinBank", 12190, 12240),
            ("Ipoteka-bank", 12155, 12270), ("Orient Finans Bank", 12180, 12260), ("O‘zmilliybank", 12180, 12260),
            ("Turonbank", 12160, 12250), ("Xalq banki", 12160, 12270), ("BRB", 12170, 12270)]
    draw("/home/claude/out/pul_va_bank_rates_sample.png", "Banklarda dollar kursi", "Курс доллара в банках, в сумах",
         ("17.12.2026", "09:15"), ("Markaziy bank rasmiy kursi · Курс ЦБ", "12 213,08"), rows,
         "Birinchi bankomat 1967-yilda Londonda ishga tushgan.", sample=True)
