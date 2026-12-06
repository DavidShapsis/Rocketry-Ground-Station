"""Draws the Rocket Ground Station logo (assets/logo_*.png and assets/logo.ico).
Run with Pillow installed: python tools/make_logo.py  (only needed to change the logo)."""
import math
import os

from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "assets")
S = 4096                     # draw big, then downsample for smooth edges


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(len(a)))


def rounded_mask(size, radius):
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return m


def background():
    top, bottom = (30, 52, 92), (8, 14, 28)
    bg = Image.new("RGBA", (S, S))
    d = ImageDraw.Draw(bg)
    for y in range(S):
        d.line([(0, y), (S, y)], fill=lerp(top, bottom, y / S) + (255,))
    # soft glow behind the rocket
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    cx, cy, r = int(S * 0.64), int(S * 0.38), int(S * 0.34)
    gd.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(78, 161, 255, 70))
    glow = glow.filter(ImageFilter.GaussianBlur(S * 0.08))
    bg = Image.alpha_composite(bg, glow)
    # a few stars
    d = ImageDraw.Draw(bg)
    for fx, fy, fr in ((0.16, 0.18, 0.010), (0.30, 0.10, 0.007), (0.14, 0.60, 0.008),
                       (0.12, 0.42, 0.006), (0.46, 0.22, 0.005), (0.90, 0.12, 0.006)):
        x, y, r = fx * S, fy * S, fr * S
        d.ellipse([x - r, y - r, x + r, y + r], fill=(220, 235, 255, 200))
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(bg, (0, 0), rounded_mask(S, int(S * 0.22)))
    return out


def rocket_layer():
    """Rocket pointing straight up, centred, then rotated to point up-right."""
    L = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)
    cx = S / 2
    w = S * 0.135                      # body width
    top, nose_end, tail = S * 0.20, S * 0.36, S * 0.70
    white, orange, blue = (242, 245, 248, 255), (255, 122, 47, 255), (78, 161, 255, 255)
    # flame
    fl = [(cx - w * 0.36, tail), (cx + w * 0.36, tail), (cx + w * 0.22, tail + S * 0.10),
          (cx, tail + S * 0.20), (cx - w * 0.22, tail + S * 0.10)]
    d.polygon(fl, fill=(255, 170, 40, 255))
    fl2 = [(cx - w * 0.2, tail), (cx + w * 0.2, tail), (cx + w * 0.1, tail + S * 0.07),
           (cx, tail + S * 0.12), (cx - w * 0.1, tail + S * 0.07)]
    d.polygon(fl2, fill=(255, 238, 170, 255))
    # fins
    d.polygon([(cx - w / 2, tail - S * 0.13), (cx - w * 1.25, tail + S * 0.04),
               (cx - w * 1.2, tail + S * 0.07), (cx - w / 2, tail)], fill=orange)
    d.polygon([(cx + w / 2, tail - S * 0.13), (cx + w * 1.25, tail + S * 0.04),
               (cx + w * 1.2, tail + S * 0.07), (cx + w / 2, tail)], fill=orange)
    # body and nose (ogive from a curve of points)
    nose = []
    for i in range(41):
        t = i / 40.0
        y = top + (nose_end - top) * t
        half = (w / 2) * math.sin(t * math.pi / 2) ** 0.8
        nose.append((cx + half, y))
    body = nose + [(cx + w / 2, tail), (cx - w / 2, tail)] + [(2 * cx - x, y) for x, y in reversed(nose)]
    d.polygon(body, fill=white)
    # nose tip and band
    tip = [p for p in nose if p[1] <= top + (nose_end - top) * 0.35]
    d.polygon(tip + [(2 * cx - x, y) for x, y in reversed(tip)], fill=orange)
    d.rectangle([cx - w / 2, tail - S * 0.045, cx + w / 2, tail - S * 0.02], fill=orange)
    # window
    r = w * 0.26
    wy = nose_end + S * 0.06
    d.ellipse([cx - r * 1.25, wy - r * 1.25, cx + r * 1.25, wy + r * 1.25], fill=(40, 60, 95, 255))
    d.ellipse([cx - r, wy - r, cx + r, wy + r], fill=blue)
    d.ellipse([cx - r * 0.35, wy - r * 0.6, cx + r * 0.05, wy - r * 0.2], fill=(200, 228, 255, 255))
    # rotate to point up-right, move toward the top right corner
    L = L.rotate(-40, resample=Image.BICUBIC, center=(cx, S * 0.45))
    shifted = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shifted.paste(L, (int(S * 0.05), int(-S * 0.04)), L)
    return shifted


def station_layer():
    """Ground station dish in the bottom-right, facing the rocket, with signal arcs."""
    L = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)
    blue = (78, 161, 255, 255)
    white = (230, 238, 246, 255)
    fx, fy = S * 0.77, S * 0.79               # dish centre
    # stand
    d.polygon([(fx - S * 0.02, fy + S * 0.02), (fx + S * 0.02, fy + S * 0.02),
               (fx + S * 0.07, fy + S * 0.15), (fx - S * 0.07, fy + S * 0.15)], fill=white)
    # dish: a chord of a circle, opening toward the upper right
    r = S * 0.12
    box = [fx - r, fy - r, fx + r, fy + r]
    d.chord(box, start=-45, end=135, fill=white)      # flat side faces up-left
    # feed arm and feed
    ang = math.radians(-135)
    ex, ey = fx + math.cos(ang) * r * 0.95, fy + math.sin(ang) * r * 0.95
    d.line([(fx, fy), (ex, ey)], fill=white, width=int(S * 0.018))
    d.ellipse([ex - S * 0.02, ey - S * 0.02, ex + S * 0.02, ey + S * 0.02], fill=blue)
    # signal arcs
    for k, rr in enumerate((0.07, 0.12, 0.17)):
        R = S * rr
        d.arc([ex - R, ey - R, ex + R, ey + R], start=-165, end=-105, fill=blue,
              width=int(S * (0.026 - k * 0.004)))
    return L


def main():
    os.makedirs(OUT, exist_ok=True)
    img = background()
    img = Image.alpha_composite(img, station_layer())
    img = Image.alpha_composite(img, rocket_layer())
    mask = rounded_mask(S, int(S * 0.22))
    final = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    final.paste(img, (0, 0), mask)
    big = final.resize((1024, 1024), Image.LANCZOS)
    big.save(os.path.join(OUT, "logo_1024.png"))
    for n in (16, 24, 32, 48, 64, 128, 256):
        big.resize((n, n), Image.LANCZOS).save(os.path.join(OUT, "logo_{}.png".format(n)))
    big.resize((256, 256), Image.LANCZOS).save(
        os.path.join(OUT, "logo.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    # embedded copy for code-only updates
    import base64
    lines = ['"""App logo as embedded PNG data (generated by tools/make_logo.py).',
             'Lets the logo show even when only .py files were updated."""', "", "LOGO_PNG = {"]
    for n in (16, 32, 48, 64, 256):
        b = base64.b64encode(open(os.path.join(OUT, "logo_{}.png".format(n)), "rb").read()).decode()
        lines.append("    {}: (".format(n))
        for i in range(0, len(b), 96):
            lines.append('        "{}"'.format(b[i:i + 96]))
        lines.append("    ),")
    lines.append("}")
    with open(os.path.join(os.path.dirname(OUT), "gs_assets.py"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print("wrote", OUT, "and gs_assets.py")


if __name__ == "__main__":
    main()
