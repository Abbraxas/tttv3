"""Live game image: wide 3D board on the left, live game info on the right, a new colour palette on every edit."""
import io
import os
import random
import unicodedata
from functools import lru_cache

from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, features

from game import BOT_ID

U = 2                                   # draw at 2x, then shrink: smooth edges
W, H = 960 * U, 540 * U
WHITE, BLACK = (255, 255, 255), (0, 0, 0)

# (background top, background bottom, X colour, O colour). Every one is a clean, deep, easy-on-the-eyes palette.
PALETTES = [
    ((14, 16, 40), (44, 22, 78), (255, 94, 124), (70, 226, 198)),
    ((8, 30, 54), (12, 76, 98), (255, 176, 70), (100, 234, 255)),
    ((44, 16, 50), (96, 36, 60), (255, 126, 96), (124, 204, 255)),
    ((8, 38, 36), (16, 82, 60), (255, 214, 104), (144, 255, 192)),
    ((24, 20, 68), (60, 42, 124), (255, 132, 176), (132, 238, 255)),
    ((22, 24, 32), (46, 52, 64), (255, 100, 134), (172, 255, 94)),
    ((52, 12, 48), (100, 26, 86), (255, 198, 88), (116, 228, 255)),
    ((14, 34, 68), (30, 76, 132), (255, 142, 104), (146, 255, 202)),
    ((6, 44, 50), (10, 90, 96), (255, 208, 88), (255, 128, 160)),
    ((38, 18, 64), (72, 36, 112), (255, 216, 112), (98, 242, 214)),
]
GOLD = (255, 214, 92)

# ------------------------------------------------------------------ fonts with per-character fallback
FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
ORDER = ["Poppins-Bold.ttf", "DejaVuSans-Bold.ttf", "DejaVuMathTeXGyre.ttf", "FreeSerifBold.ttf", "unifont.otf", "unifont_upper.otf"]
ENGINE = ImageFont.Layout.RAQM if features.check("raqm") else ImageFont.Layout.BASIC


def _font_paths():
    have = [f for f in sorted(os.listdir(FONT_DIR))] if os.path.isdir(FONT_DIR) else []
    known = [n for n in ORDER if n in have]
    extra = [n for n in have if n not in ORDER and n.lower().endswith((".ttf", ".otf"))]
    ordered = known[:4] + extra + known[4:]       # your own fonts go before the big last-resort Unifont
    return [os.path.join(FONT_DIR, n) for n in ordered]


PATHS = _font_paths()
CMAPS = [set(TTFont(p, lazy=True, fontNumber=0).getBestCmap()) for p in PATHS]


@lru_cache(maxsize=64)
def load(idx, size):
    return ImageFont.truetype(PATHS[idx], size, layout_engine=ENGINE)


def runs(text):
    """Split text into pieces that each use one font. Characters no font has are skipped."""
    out = []
    for ch in text:
        if unicodedata.category(ch) in ("Cf", "Cc", "Mn") and ch not in "\u093c\u094d" and not (0x0900 <= ord(ch) <= 0x0DFF):
            if ch not in "\u200d":
                continue
        idx = next((i for i, cm in enumerate(CMAPS) if ord(ch) in cm), None)
        if idx is None:
            continue
        if out and out[-1][0] == idx:
            out[-1][1] += ch
        else:
            out.append([idx, ch])
    return out


def width(text, size):
    return sum(load(i, int(size * U)).getlength(s) for i, s in runs(text)) / U


def fit(text, size, maxw):
    while width(text, size) > maxw and size > 13:
        size -= 1
    while width(text, size) > maxw and len(text) > 1:
        text = text[:-2].rstrip() + "\u2026"
    return text, size


def put(d, x, y, text, size, fill, anchor="l", maxw=None):
    """Draw text with its top at y (design units). Returns nothing."""
    if maxw:
        text, size = fit(text, size, maxw)
    total = width(text, size)
    x = x - total if anchor == "r" else x - total / 2 if anchor == "m" else x
    base = (y + size * 0.82) * U
    for idx, piece in runs(text):
        f = load(idx, int(size * U))
        d.text((x * U, base), piece, font=f, fill=fill, anchor="ls")
        x += f.getlength(piece) / U


# ------------------------------------------------------------------ drawing helpers
def mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def gradient(size, c1, c2):
    return ImageOps.colorize(Image.linear_gradient("L").resize(size), c1, c2)


def blob(img, mask_fn, colour, blur, alpha):
    """Soft shadow or glow: draw a mask, blur it, paste a colour through it."""
    m = Image.new("L", img.size, 0)
    mask_fn(ImageDraw.Draw(m))
    m = m.filter(ImageFilter.GaussianBlur(blur * U)).point(lambda v: int(v * alpha))
    img.paste(Image.new("RGB", img.size, colour), (0, 0), m)


def box(x0, y0, x1, y1):
    return (x0 * U, y0 * U, x1 * U, y1 * U)


def rrect(img, b, radius, top, bottom, outline=None, width_=0):
    x0, y0, x1, y1 = (int(v * U) for v in b)
    face = gradient((x1 - x0, y1 - y0), top, bottom)
    mask = Image.new("L", face.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, face.width - 1, face.height - 1), radius * U, fill=255)
    img.paste(face, (x0, y0), mask)
    if outline:
        ImageDraw.Draw(img).rounded_rectangle((x0, y0, x1, y1), radius * U, outline=outline, width=width_ * U)


def draw_x(d, cx, cy, colour, a=40, w=21, depth=10, dy=0):
    def strokes(off, fill):
        for sx, sy in ((1, 1), (1, -1)):
            p0, p1 = (cx - a * sx, cy + off - a * sy), (cx + a * sx, cy + off + a * sy)
            d.line((p0[0] * U, p0[1] * U, p1[0] * U, p1[1] * U), fill=fill, width=w * U)
            for p in (p0, p1):
                r = w / 2
                d.ellipse(((p[0] - r) * U, (p[1] - r) * U, (p[0] + r) * U, (p[1] + r) * U), fill=fill)
    for k in range(depth, 0, -1):
        strokes(dy + k, mix(colour, BLACK, 0.55))
    strokes(dy, colour)
    for sx, sy in ((1, 1), (1, -1)):                                    # glossy highlight
        d.line(((cx - a * sx - 3) * U, (cy + dy - a * sy - 4) * U, (cx + a * sx - 3) * U, (cy + dy + a * sy - 4) * U),
               fill=mix(colour, WHITE, 0.45), width=max(2, w // 4) * U)


def draw_o(d, cx, cy, colour, r=43, w=20, depth=10, dy=0):
    def ring(off, fill):
        d.ellipse(((cx - r) * U, (cy + off - r) * U, (cx + r) * U, (cy + off + r) * U), outline=fill, width=w * U)
    for k in range(depth, 0, -1):
        ring(dy + k, mix(colour, BLACK, 0.55))
    ring(dy, colour)
    rr = r - 3
    d.arc(((cx - rr) * U, (cy + dy - rr) * U, (cx + rr) * U, (cy + dy + rr) * U), 195, 285, fill=mix(colour, WHITE, 0.5), width=max(2, w // 4) * U)


def tile_box(i):
    r, c = divmod(i, 3)
    x, y = 52 + c * 154, 40 + r * 154
    return x, y, x + 140, y + 140


def short_link(value):
    value = (value or "").strip().rstrip("/")
    tail = value.rsplit("/", 1)[-1].lstrip("@")
    return f"@{tail}" if tail and not tail.startswith(("+", "joinchat")) and " " not in tail else ""


def render(game, links=None, avoid=-1):
    """Returns (png bytes, palette index used). `avoid` is the previous palette so each edit looks new."""
    links = links or {}
    idx = random.choice([i for i in range(len(PALETTES)) if i != avoid])
    bg1, bg2, cx_, co_ = PALETTES[idx]
    col = {"X": cx_, "O": co_}
    img = gradient((W, H), bg1, bg2)
    blob(img, lambda m: m.ellipse(box(-120, -120, 380, 330), fill=255), mix(bg2, WHITE, 0.35), 90, 0.35)
    blob(img, lambda m: m.ellipse(box(640, 300, 1100, 640), fill=255), mix(cx_, bg2, 0.5), 110, 0.22)
    d = ImageDraw.Draw(img)

    names = {"X": game.p["X"]["name"] or "Player 1",
             "O": ("Axiom Bot" if game.p["O"]["id"] == BOT_ID else game.p["O"]["name"] or "Player 2") if game.ready else "Waiting..."}

    # ---- 3D board slab
    blob(img, lambda m: m.rounded_rectangle(box(40, 40, 512, 520), 34 * U, fill=255), BLACK, 16, 0.55)
    slab_top, slab_bot = mix(bg2, WHITE, 0.16), mix(bg2, WHITE, 0.05)
    rrect(img, (36, 38, 516, 504 + 14), 34, mix(slab_bot, BLACK, 0.5), mix(slab_bot, BLACK, 0.55))     # side wall
    rrect(img, (36, 24, 516, 504), 34, slab_top, slab_bot, outline=mix(slab_top, WHITE, 0.25), width_=2)

    # ---- tiles
    tile_top, tile_bot = mix(bg2, WHITE, 0.11), mix(bg1, WHITE, 0.04)
    blob(img, lambda m: [m.rounded_rectangle(box(a, b + 10, c, e + 10), 22 * U, fill=255) for a, b, c, e in map(tile_box, range(9))],
         BLACK, 7, 0.6)
    owner = {cell: s for cell, s in game.moves}
    for i in range(9):
        x0, y0, x1, y1 = tile_box(i)
        win = i in game.line
        rrect(img, (x0, y0 + 9, x1, y1 + 9), 22, mix(tile_bot, BLACK, 0.5), mix(tile_bot, BLACK, 0.6))
        rrect(img, (x0, y0, x1, y1), 22, mix(tile_top, WHITE, 0.14 if win else 0.0), tile_bot,
              outline=GOLD if win else mix(tile_top, WHITE, 0.22), width_=4 if win else 1)
    d = ImageDraw.Draw(img)
    order = {cell: n for n, (cell, _) in enumerate(game.moves, 1)}
    for i in range(9):
        x0, y0, x1, y1 = tile_box(i)
        s = owner.get(i)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if s == "X":
            draw_x(d, cx, cy - 6, col["X"])
        elif s == "O":
            draw_o(d, cx, cy - 6, col["O"])
        if s:
            d.ellipse(box(x0 + 10, y0 + 10, x0 + 38, y0 + 38), fill=mix(col[s], BLACK, 0.45))
            put(d, x0 + 24, y0 + 14, str(order[i]), 16, WHITE, "m")
        else:
            put(d, x1 - 14, y1 - 30, str(i + 1), 18, mix(tile_top, WHITE, 0.3), "r")

    if game.line:
        a, b = tile_box(game.line[0]), tile_box(game.line[2])
        p0, p1 = ((a[0] + a[2]) / 2, (a[1] + a[3]) / 2 - 6), ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2 - 6)
        blob(img, lambda m: m.line((p0[0] * U, p0[1] * U, p1[0] * U, p1[1] * U), fill=255, width=26 * U), GOLD, 10, 0.9)
        d = ImageDraw.Draw(img)
        d.line((p0[0] * U, p0[1] * U, p1[0] * U, p1[1] * U), fill=GOLD, width=9 * U)

    # ---- right: live game panel
    px0, px1 = 548, 926
    blob(img, lambda m: m.rounded_rectangle(box(px0 + 4, 40, px1 + 4, 520), 30 * U, fill=255), BLACK, 14, 0.5)
    rrect(img, (px0, 28, px1, 508), 30, mix(bg2, WHITE, 0.14), mix(bg1, WHITE, 0.06), outline=mix(bg2, WHITE, 0.3), width_=2)
    d = ImageDraw.Draw(img)
    put(d, (px0 + px1) / 2, 44, "TIC  TAC  TOE", 25, WHITE, "m")
    d.rounded_rectangle(box(px0 + 120, 80, (px0 + px1) / 2, 83), 2 * U, fill=cx_)
    d.rounded_rectangle(box((px0 + px1) / 2, 80, px1 - 120, 83), 2 * U, fill=co_)

    for k, s in enumerate("XO"):
        y = 98 + k * 80
        active = game.ready and not game.over and game.turn == s
        if active:
            blob(img, lambda m, y=y: m.rounded_rectangle(box(px0 + 18, y, px1 - 18, y + 68), 18 * U, fill=255), col[s], 9, 0.7)
        rrect(img, (px0 + 18, y, px1 - 18, y + 68), 18, mix(bg1, WHITE, 0.10), mix(bg1, BLACK, 0.1),
              outline=col[s] if active or game.winner == s else mix(bg2, WHITE, 0.2), width_=3 if active or game.winner == s else 1)
        d = ImageDraw.Draw(img)
        d.ellipse(box(px0 + 28, y + 8, px0 + 80, y + 60), fill=mix(col[s], BLACK, 0.5))
        (draw_x if s == "X" else draw_o)(d, px0 + 54, y + 34, col[s], *((12, 6, 0) if s == "X" else (13, 6, 0)))
        put(d, px0 + 92, y + 10, names[s], 25, WHITE, maxw=px1 - px0 - 92 - 100)
        put(d, px0 + 92, y + 42, "TURN" if active else "WINNER" if game.winner == s else "player", 14, col[s] if active or game.winner == s else mix(bg2, WHITE, 0.5))
        put(d, px1 - 32, y + 18, str(game.p[s]["wins"]), 30, WHITE, "r")
        put(d, px1 - 32, y + 50, "wins", 13, mix(bg2, WHITE, 0.5), "r")

    if game.winner:
        status, tone = f"{names[game.winner]} wins!", GOLD
    elif game.over:
        status, tone = "It's a draw", mix(WHITE, bg2, 0.2)
    elif not game.ready:
        status, tone = "Waiting for Player 2", mix(WHITE, bg2, 0.2)
    else:
        status, tone = f"{names[game.turn]}'s turn", col[game.turn]
    put(d, (px0 + px1) / 2, 268, status, 28, tone, "m", maxw=px1 - px0 - 40)

    put(d, px0 + 24, 322, "LAST MOVES", 13, mix(bg2, WHITE, 0.55))
    for n, (cell, s) in enumerate(reversed(game.moves[-3:])):
        y = 344 + n * 28
        num = len(game.moves) - n
        put(d, px0 + 24, y, f"#{num}", 16, mix(bg2, WHITE, 0.6))
        put(d, px0 + 66, y, s, 17, col[s])
        put(d, px0 + 92, y, names[s], 16, WHITE, maxw=170)
        put(d, px1 - 24, y, f"cell {cell + 1}", 15, mix(bg2, WHITE, 0.7), "r")
    if not game.moves:
        put(d, px0 + 24, 346, "No moves yet", 16, mix(bg2, WHITE, 0.6))

    ch, sg = short_link(links.get("channel")), short_link(links.get("group"))
    foot = [("Channel", ch or ("Support Channel" if links.get("channel") else "")), ("Support", sg or ("Support Group" if links.get("group") else ""))]
    foot = [f for f in foot if f[1]] or [("Play", "@" + links["bot"])] if links.get("bot") else [f for f in foot if f[1]]
    d.line(box(px0 + 24, 440, px1 - 24, 440), fill=mix(bg2, WHITE, 0.2), width=U)
    for n, (k, v) in enumerate(foot[:2]):
        put(d, px0 + 24, 450 + n * 25, k, 14, mix(bg2, WHITE, 0.55))
        put(d, px0 + 104, 448 + n * 25, v, 17, WHITE, maxw=px1 - px0 - 140)

    out = io.BytesIO()
    img.resize((W // U, H // U), Image.LANCZOS).save(out, "PNG", optimize=True)
    return out.getvalue(), idx
