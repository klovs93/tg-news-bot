"""Картинки-таблицы курсов для канала Pul va Bank (свой дизайн, без логотипов банков)."""
import math

BG = (0.035, 0.105, 0.095)
CARD = (0.06, 0.16, 0.14)
ROW_A = (0.075, 0.19, 0.165)
ROW_B = (0.06, 0.16, 0.14)
GREEN = (0.20, 0.85, 0.55)
WHITE = (1, 1, 1)
MUTED = (0.62, 0.74, 0.70)
PALETTE = [(0.20, 0.85, 0.55), (0.30, 0.66, 0.96), (0.98, 0.72, 0.25), (0.93, 0.42, 0.45),
           (0.66, 0.52, 0.96), (0.25, 0.80, 0.82)]
FONT = "DejaVu Sans"


def num(v):
    return "—" if v is None else "{:,.0f}".format(v).replace(",", " ")


def draw(path, title_uz, title_ru, date_lines, official, rows, fact, best_buy=None, best_sell=None, page=""):
    """rows: [(bank, buy, sell)] (buy/sell = число или None); official: (подпись, значение)."""
    import cairocffi as cairo

    def rrect(c, x, y, w, h, r):
        c.new_sub_path()
        c.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        c.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        c.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        c.close_path()

    def setfont(c, size, bold):
        c.select_font_face(FONT, cairo.FONT_SLANT_NORMAL,
                           cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
        c.set_font_size(size)

    def text(c, s, x, y, size, color=WHITE, bold=False, align="l"):
        setfont(c, size, bold)
        w = c.text_extents(s)[4]
        if align == "r":
            x -= w
        elif align == "c":
            x -= w / 2
        c.set_source_rgb(*color)
        c.move_to(x, y)
        c.show_text(s)
        return w

    def wrap(c, s, size, maxw, maxlines=3):
        setfont(c, size, False)
        lines, cur = [], ""
        for word in s.split():
            t = (cur + " " + word).strip()
            if c.text_extents(t)[4] <= maxw or not cur:
                cur = t
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
        return lines[:maxlines]

    W, rh, top = 1080, 78, 330
    tmp = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 10, 10))
    fact_lines = wrap(tmp, fact, 24, W - 132) if fact else []
    fact_h = (72 + 34 * len(fact_lines)) if fact_lines else 0
    H = top + rh * len(rows) + 26 + 50 + fact_h + 80
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    c = cairo.Context(s)
    c.set_source_rgb(*BG); c.paint()
    g = cairo.LinearGradient(0, 0, W, 210)
    g.add_color_stop_rgb(0, 0.05, 0.30, 0.24); g.add_color_stop_rgb(1, 0.03, 0.15, 0.13)
    c.set_source(g); c.rectangle(0, 0, W, 210); c.fill()
    c.set_source_rgb(*GREEN); c.set_line_width(9); c.arc(92, 105, 46, 0, 2 * math.pi); c.stroke()
    c.set_line_cap(cairo.LINE_CAP_ROUND); c.set_line_width(11)
    for i, hgt in enumerate((16, 30, 44)):
        x = 92 + (i - 1) * 19
        c.move_to(x, 127); c.line_to(x, 127 - hgt); c.stroke()
    text(c, title_uz, 165, 92, 40, WHITE, True)
    text(c, title_ru, 165, 140, 27, MUTED)
    rrect(c, W - 250, 52, 210, 106, 18); c.set_source_rgba(1, 1, 1, 0.08); c.fill()
    text(c, date_lines[0], W - 145, 98, 30, WHITE, True, "c")
    text(c, date_lines[1], W - 145, 138, 26, GREEN, True, "c")
    rrect(c, 40, 228, W - 80, 62, 16); c.set_source_rgb(*CARD); c.fill()
    text(c, official[0], 66, 269, 26, MUTED)
    text(c, official[1], W - 66, 270, 30, GREEN, True, "r")
    text(c, "BANK" + ((" · " + page) if page else ""), 132, 318, 20, MUTED, True)
    text(c, "SOTIB OLADI · ПОКУПАЕТ", 760, 318, 20, MUTED, True, "r")
    text(c, "SOTADI · ПРОДАЁТ", W - 60, 318, 20, MUTED, True, "r")
    y = top
    for i, (bank, buy, sell) in enumerate(rows):
        c.set_source_rgb(*(ROW_A if i % 2 == 0 else ROW_B)); rrect(c, 40, y + 4, W - 80, rh - 8, 14); c.fill()
        col = PALETTE[sum(map(ord, bank)) % len(PALETTE)]
        c.set_source_rgba(col[0], col[1], col[2], 0.18); c.arc(84, y + rh / 2, 24, 0, 2 * math.pi); c.fill()
        text(c, bank[0].upper(), 84, y + rh / 2 + 10, 28, col, True, "c")
        size = 31
        setfont(c, size, True)
        while c.text_extents(bank)[4] > 400 and size > 20:
            size -= 1
            setfont(c, size, True)
        text(c, bank, 132, y + rh / 2 + 11, size, WHITE, True)
        for val, xr, best in ((buy, 760, buy is not None and buy == best_buy),
                              (sell, W - 60, sell is not None and sell == best_sell)):
            if best:
                setfont(c, 34, True)
                w = c.text_extents(num(val))[4]
                rrect(c, xr - w - 18, y + 14, w + 36, rh - 28, 14)
                c.set_source_rgba(0.20, 0.85, 0.55, 0.20); c.fill()
            text(c, num(val), xr, y + rh / 2 + 12, 34, GREEN if best else (MUTED if val is None else WHITE), True, "r")
        y += rh
    y += 26
    rrect(c, 40, y, 22, 22, 6); c.set_source_rgba(0.20, 0.85, 0.55, 0.9); c.fill()
    text(c, "eng foydali kurs · самый выгодный курс", 76, y + 19, 23, MUTED)
    y += 50
    if fact_lines:
        rrect(c, 40, y, W - 80, fact_h - 10, 18); c.set_source_rgb(*CARD); c.fill()
        text(c, "BILASIZMI?", 66, y + 38, 21, GREEN, True)
        for i, ln in enumerate(fact_lines):
            text(c, ln, 66, y + 74 + 34 * i, 24, WHITE)
    text(c, "@pulvabankuz", W / 2, H - 30, 26, MUTED, True, "c")
    s.write_to_png(path)
    return path


def draw_fact(path, fact_uz, fact_ru, handle="@pulvabankuz"):
    """Отдельная карточка рубрики «Bilasizmi?» — в своём, тёплом цвете."""
    import cairocffi as cairo
    W = H = 1080
    AMBER = (1.0, 0.76, 0.28)
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    c = cairo.Context(s)
    g = cairo.LinearGradient(0, 0, W, H)
    g.add_color_stop_rgb(0, 0.16, 0.09, 0.33); g.add_color_stop_rgb(1, 0.07, 0.06, 0.20)
    c.set_source(g); c.paint()
    c.set_source_rgba(1.0, 0.76, 0.28, 0.07)
    c.arc(W - 120, 150, 330, 0, 2 * math.pi); c.fill()
    c.arc(90, H - 60, 240, 0, 2 * math.pi); c.fill()

    def font(size, bold):
        c.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
        c.set_font_size(size)

    def wrap(text, size, bold, maxw):
        font(size, bold)
        lines, cur = [], ""
        for w in text.split():
            t = (cur + " " + w).strip()
            if c.text_extents(t)[4] <= maxw or not cur:
                cur = t
            else:
                lines.append(cur); cur = w
        lines.append(cur)
        return lines

    # значок-лампочка и заголовок
    c.set_source_rgb(*AMBER); c.set_line_width(10); c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.arc(130, 170, 44, 0, 2 * math.pi); c.stroke()
    c.move_to(112, 236); c.line_to(148, 236); c.stroke()
    c.move_to(118, 258); c.line_to(142, 258); c.stroke()
    font(64, True); c.set_source_rgb(*AMBER); c.move_to(210, 196); c.show_text("BILASIZMI?")
    font(30, False); c.set_source_rgba(1, 1, 1, 0.55); c.move_to(212, 244); c.show_text("А вы знали?")
    # текст факта: подбираем размер, чтобы поместился
    size = 60
    while True:
        lines = wrap(fact_uz, size, True, W - 180)
        if len(lines) * size * 1.3 <= 400 or size <= 36:
            break
        size -= 4
    y = 400
    for ln in lines:
        font(size, True); c.set_source_rgb(1, 1, 1); c.move_to(90, y); c.show_text(ln); y += size * 1.3
    c.set_source_rgb(*AMBER); c.set_line_width(6); c.move_to(90, y + 10); c.line_to(250, y + 10); c.stroke()
    y += 80
    for ln in wrap(fact_ru, 34, False, W - 180)[:5]:
        font(34, False); c.set_source_rgba(1, 1, 1, 0.72); c.move_to(90, y); c.show_text(ln); y += 48
    font(28, True); c.set_source_rgba(1, 1, 1, 0.5)
    w = c.text_extents(handle)[4]; c.move_to((W - w) / 2, H - 50); c.show_text(handle)
    s.write_to_png(path)
    return path


def draw_gold(path, date, rows, handle="@pulvabankuz"):
    """Карточка цен на золотые слитки ЦБ. rows: [(вес_г, продажа, выкуп)]."""
    import cairocffi as cairo
    GOLD = (1.0, 0.80, 0.30)
    W, rh, top = 1080, 96, 360
    H = top + rh * len(rows) + 190
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    c = cairo.Context(s)
    c.set_source_rgb(0.085, 0.065, 0.035); c.paint()
    g = cairo.LinearGradient(0, 0, W, 220)
    g.add_color_stop_rgb(0, 0.42, 0.29, 0.06); g.add_color_stop_rgb(1, 0.16, 0.11, 0.04)
    c.set_source(g); c.rectangle(0, 0, W, 220); c.fill()

    def rrect(x, y, w, h, r):
        c.new_sub_path()
        c.arc(x + w - r, y + r, r, -math.pi / 2, 0); c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        c.arc(x + r, y + h - r, r, math.pi / 2, math.pi); c.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        c.close_path()

    def text(t, x, y, size, color, bold=False, align="l"):
        c.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
        c.set_font_size(size)
        w = c.text_extents(t)[4]
        x = x - w if align == "r" else (x - w / 2 if align == "c" else x)
        c.set_source_rgb(*color); c.move_to(x, y); c.show_text(t)

    # значок слитка
    c.set_source_rgb(*GOLD)
    c.move_to(62, 140); c.line_to(86, 76); c.line_to(134, 76); c.line_to(158, 140); c.close_path(); c.fill()
    c.set_source_rgba(1, 1, 1, 0.35); c.move_to(92, 88); c.line_to(128, 88); c.line_to(132, 100); c.line_to(88, 100); c.close_path(); c.fill()
    text("Oltin quymalar narxi", 190, 100, 44, (1, 1, 1), True)
    text("Цены на золотые слитки · Markaziy bank", 190, 150, 26, (0.85, 0.78, 0.62))
    rrect(W - 250, 58, 210, 100, 18); c.set_source_rgba(1, 1, 1, 0.09); c.fill()
    text(date, W - 145, 120, 30, GOLD, True, "c")
    text("OG‘IRLIGI", 70, 300, 21, (0.75, 0.68, 0.52), True)
    text("SOTISH · ПРОДАЖА", 640, 300, 21, (0.75, 0.68, 0.52), True, "r")
    text("QAYTARIB OLISH · ВЫКУП", W - 60, 300, 21, (0.75, 0.68, 0.52), True, "r")
    text("so‘mda · в сумах; выкуп при целой упаковке", 70, 334, 20, (0.6, 0.55, 0.43))
    y = top
    for i, (grams, sale, buy) in enumerate(rows):
        c.set_source_rgb(*((0.135, 0.105, 0.055) if i % 2 == 0 else (0.11, 0.085, 0.045))); rrect(40, y + 5, W - 80, rh - 10, 16); c.fill()
        text("%g g" % grams, 70, y + rh / 2 + 14, 40, GOLD, True)
        text(num(sale), 640, y + rh / 2 + 13, 38, (1, 1, 1), True, "r")
        text(num(buy), W - 60, y + rh / 2 + 13, 38, (0.86, 0.82, 0.72), True, "r")
        y += rh
    text("999,9 proba · quymalar tijorat banklari orqali sotiladi", W / 2, y + 60, 23, (0.75, 0.68, 0.52), False, "c")
    text(handle, W / 2, H - 36, 26, (0.75, 0.68, 0.52), True, "c")
    s.write_to_png(path)
    return path


def draw_week(path, period, series, handle="@pulvabankuz"):
    """Итоги недели: графики курса. series: [(название, [значения по дням], [подписи дней])]."""
    import cairocffi as cairo
    W, ph = 1080, 380
    H = 250 + ph * len(series) + 90
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    c = cairo.Context(s)
    c.set_source_rgb(*BG); c.paint()
    g = cairo.LinearGradient(0, 0, W, 210)
    g.add_color_stop_rgb(0, 0.05, 0.30, 0.24); g.add_color_stop_rgb(1, 0.03, 0.15, 0.13)
    c.set_source(g); c.rectangle(0, 0, W, 210); c.fill()

    def text(t, x, y, size, color, bold=False, align="l"):
        c.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
        c.set_font_size(size)
        w = c.text_extents(t)[4]
        x = x - w if align == "r" else (x - w / 2 if align == "c" else x)
        c.set_source_rgb(*color); c.move_to(x, y); c.show_text(t)

    def rrect(x, y, w, h, r):
        c.new_sub_path()
        c.arc(x + w - r, y + r, r, -math.pi / 2, 0); c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        c.arc(x + r, y + h - r, r, math.pi / 2, math.pi); c.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        c.close_path()

    text("Hafta yakuni", 60, 100, 52, WHITE, True)
    text("Итоги недели · курс Центробанка · " + period, 60, 152, 26, MUTED)
    y = 240
    for name, vals, labels in series:
        rrect(40, y, W - 80, ph - 24, 20); c.set_source_rgb(*CARD); c.fill()
        first, last = vals[0], vals[-1]
        ch = (last - first) / first * 100 if first else 0
        up = ch > 0.0001
        col = GREEN if up else ((0.93, 0.42, 0.45) if ch < -0.0001 else MUTED)
        text(name, 70, y + 58, 34, WHITE, True)
        text(("{:,.2f}".format(last)).replace(",", " ").replace(".", ","), W - 70, y + 58, 38, WHITE, True, "r")
        sign = "+" if up else ("−" if ch < 0 else "")
        text("%s%s%% hafta davomida · за неделю" % (sign, ("%.2f" % abs(ch)).replace(".", ",")), W - 70, y + 98, 24, col, True, "r")
        x0, x1, y0, y1 = 90, W - 90, y + 290, y + 135
        lo, hi = min(vals), max(vals)
        span = (hi - lo) or (hi * 0.001) or 1
        pts = [(x0 + (x1 - x0) * i / max(1, len(vals) - 1), y0 - (v - lo) / span * (y0 - y1)) for i, v in enumerate(vals)]
        c.set_source_rgba(1, 1, 1, 0.07); c.set_line_width(1)
        for k in range(3):
            yy = y1 + (y0 - y1) * k / 2
            c.move_to(x0, yy); c.line_to(x1, yy); c.stroke()
        c.move_to(pts[0][0], y0 + 8)
        for p in pts:
            c.line_to(*p)
        c.line_to(pts[-1][0], y0 + 8); c.close_path()
        c.set_source_rgba(col[0], col[1], col[2], 0.13); c.fill()
        c.set_line_width(6); c.set_line_join(cairo.LINE_JOIN_ROUND); c.set_line_cap(cairo.LINE_CAP_ROUND)
        c.set_source_rgb(*col); c.move_to(*pts[0])
        for p in pts[1:]:
            c.line_to(*p)
        c.stroke()
        for (px, py), lb in zip(pts, labels):
            c.set_source_rgb(*col); c.arc(px, py, 8, 0, 2 * math.pi); c.fill()
            text(lb, px, y0 + 44, 21, MUTED, False, "c")
        y += ph
    text(handle, W / 2, H - 36, 26, MUTED, True, "c")
    s.write_to_png(path)
    return path
