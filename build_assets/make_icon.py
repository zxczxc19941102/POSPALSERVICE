# -*- coding: utf-8 -*-
"""生成多尺寸 ico：深蓝圆角底 + 双箭头切换 + 行业字标"""
from PIL import Image, ImageDraw, ImageFont
import os

OUT = r"E:\Codebuddysoft\银豹行业切换工具\build_assets\app.ico"
S = 1024
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# 圆角底：深蓝渐变
radius = int(S * 0.22)
bg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
bd = ImageDraw.Draw(bg)
for y in range(S):
    t = y / (S - 1)
    r = int(12 + 18 * t); g = int(38 + 74 * t); b = int(92 + 120 * t)
    bd.line([(0, y), (S, y)], fill=(r, g, b, 255))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=radius, fill=255)
img.paste(bg, (0, 0), mask)
d = ImageDraw.Draw(img)

# 顶部高光
d.rounded_rectangle([S*0.08, S*0.06, S*0.92, S*0.42], radius=int(S*0.14), fill=(255, 255, 255, 26))

# 双箭头（上右下左循环，代表切换）
cx, cy, R = S * 0.5, S * 0.52, S * 0.235
w = int(S * 0.055)
accent = (255, 255, 255, 255)
for start, end in ((-150, -75), (-60, 15), (30, 105), (120, 195)):
    d.arc([cx - R, cy - R, cx + R, cy + R], start=start, end=end, fill=accent, width=w)
# 箭头头部
def head(px, py, theta, size):
    import math
    a = math.radians(theta)
    p1 = (px + size * math.cos(a), py + size * math.sin(a))
    a2 = a + math.radians(150); a3 = a - math.radians(150)
    p2 = (px + size * math.cos(a2), py + size * math.sin(a2))
    p3 = (px + size * math.cos(a3), py + size * math.sin(a3))
    d.polygon([p1, p2, p3], fill=accent)
import math
for ang in (-75, 105):
    a = math.radians(ang)
    head(cx + R * math.cos(a), cy + R * math.sin(a), ang + 90, S * 0.075)

# 中心字标
font = None
for fp in (r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"):
    if os.path.exists(fp):
        try:
            font = ImageFont.truetype(fp, int(S * 0.20)); break
        except Exception:
            pass
if font is not None:
    txt = "行业"
    bb = d.textbbox((0, 0), txt, font=font)
    d.text((cx - (bb[2]-bb[0])/2 - bb[0], cy - (bb[3]-bb[1])/2 - bb[1]), txt, font=font, fill=(255, 255, 255, 255))

img.save(OUT, sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
print("icon ->", OUT, os.path.getsize(OUT), "bytes")
