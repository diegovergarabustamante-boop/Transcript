"""Genera installer/assets/icon.ico (y icon.png). Requiere Pillow: pip install pillow"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "assets"
OUT.mkdir(exist_ok=True)

S = 1024  # se dibuja grande y se reduce (suavizado)
STOPS = [(0.0, (34, 211, 238)), (0.55, (99, 102, 241)), (1.0, (168, 85, 247))]


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def grad_color(t):
    for (t0, c0), (t1, c1) in zip(STOPS, STOPS[1:]):
        if t <= t1:
            return lerp(c0, c1, (t - t0) / (t1 - t0))
    return STOPS[-1][1]


# Fondo con degradado diagonal
bg = Image.new("RGB", (S, S))
px = bg.load()
for y in range(S):
    for x in range(S):
        px[x, y] = grad_color((x + y) / (2 * S - 2))

# Máscara de cuadrado redondeado
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.22), fill=255)

icon = Image.new("RGBA", (S, S), (0, 0, 0, 0))
icon.paste(bg, (0, 0), mask)

# Ondas de audio (barras redondeadas, blancas)
d = ImageDraw.Draw(icon)
heights = [0.26, 0.48, 0.74, 0.48, 0.30]
bar_w, gap = S * 0.095, S * 0.062
total = len(heights) * bar_w + (len(heights) - 1) * gap
x0 = (S - total) / 2
for i, h in enumerate(heights):
    x = x0 + i * (bar_w + gap)
    hh = S * h
    y0 = (S - hh) / 2
    d.rounded_rectangle([x, y0, x + bar_w, y0 + hh], radius=bar_w / 2, fill=(255, 255, 255, 245))

icon.resize((256, 256), Image.LANCZOS).save(OUT / "icon.png")
sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
icon.save(OUT / "icon.ico", sizes=sizes)
print("OK ->", OUT)
