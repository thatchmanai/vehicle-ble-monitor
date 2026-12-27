import os

from PIL import Image, ImageDraw, ImageFilter


def render(size):
    S = size * 4
    img = Image.new("RGBA", (S, S), (0, 0, 0, 255))
    # Stillwatch-vein sky: indigo -> plum -> amber horizon
    stops = [(0.0, (24, 32, 74)), (0.45, (74, 52, 102)), (0.75, (178, 92, 62)), (1.0, (240, 156, 74))]
    grad = Image.new("RGBA", (1, S))
    for y in range(S):
        t = y / S
        for i in range(len(stops) - 1):
            t0, c0 = stops[i]; t1, c1 = stops[i + 1]
            if t0 <= t <= t1:
                f = (t - t0) / (t1 - t0)
                grad.putpixel((0, y), tuple(int(c0[j] + (c1[j] - c0[j]) * f) for j in range(3)) + (255,))
                break
    img.paste(grad.resize((S, S)), (0, 0))
    cx = S / 2
    # low sun disc with soft edge
    sun = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sun)
    sr = S * 0.30
    sy = S * 0.86
    sd.ellipse([cx - sr, sy - sr, cx + sr, sy + sr], fill=(255, 205, 120, 235))
    img.paste(Image.alpha_composite(img, sun.filter(ImageFilter.GaussianBlur(S * 0.012))), (0, 0))
    d = ImageDraw.Draw(img)
    # beacon: bright dot + three radiating arcs opening upward
    bx, by = cx, S * 0.66
    dot_r = S * 0.045
    d.ellipse([bx - dot_r, by - dot_r, bx + dot_r, by + dot_r], fill=(255, 244, 214, 255))
    for rad, alpha, wfrac in [(0.16, 255, 0.030), (0.27, 235, 0.028), (0.38, 210, 0.026)]:
        r = S * rad
        w = int(S * wfrac)
        d.arc([bx - r, by - r, bx + r, by + r], start=205, end=335, fill=(255, 240, 210, alpha), width=w)
    # rounded-square mask
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.22), fill=255)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    return out.resize((size, size), Image.LANCZOS)

for name, size in [("mdpi",48),("hdpi",72),("xhdpi",96),("xxhdpi",144),("xxxhdpi",192)]:
    p = f"res/drawable-{name}"
    os.makedirs(p, exist_ok=True)
    render(size).save(f"{p}/icon.png")
    print("wrote", p, size)
