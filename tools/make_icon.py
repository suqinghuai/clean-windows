# -*- coding: utf-8 -*-
"""生成 dupclean 的 exe 图标（assets/dupclean.ico）。"""
import os
from PIL import Image, ImageDraw

S = 1024
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "dupclean.ico")

BG_TOP = (37, 99, 235)
BG_BOTTOM = (22, 163, 74)
PAGE_BACK = (203, 213, 225)
PAGE_FRONT = (255, 255, 255)
CHECK = (22, 163, 74)


def rounded_gradient() -> Image.Image:
    grad = Image.new("RGB", (1, S))
    for y in range(S):
        t = y / (S - 1)
        grad.putpixel((0, y), tuple(int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM)))
    bg = grad.resize((S, S))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.22), fill=255)
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    canvas.paste(bg, (0, 0), mask)
    return canvas


def page(draw, box, fill, radius=42):
    x0, y0, x1, y1 = box
    draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=fill)


def build() -> Image.Image:
    img = rounded_gradient()
    d = ImageDraw.Draw(img)

    # 后面那张纸（代表副本）
    page(d, (300, 210, 660, 700), PAGE_BACK)
    # 前面那张纸（代表原件）
    page(d, (400, 330, 760, 820), PAGE_FRONT)

    # 前面的纸上的文字行
    for i, w in enumerate((250, 210, 250)):
        y = 430 + i * 82
        d.rounded_rectangle([452, y, 452 + w, y + 26], radius=13, fill=(148, 163, 184))

    # 绿色对勾徽标
    cx, cy, r = 700, 790, 132
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255))
    d.ellipse([cx - r + 16, cy - r + 16, cx + r - 16, cy + r - 16], fill=CHECK)
    d.line(
        [(cx - 62, cy + 4), (cx - 16, cy + 52), (cx + 66, cy - 44)],
        fill=(255, 255, 255),
        width=44,
        joint="curve",
    )
    return img


def main() -> None:
    master = build()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    frames = [master.resize(s, Image.LANCZOS) for s in sizes]
    frames[0].save(OUT, format="ICO", sizes=[s for s in sizes], append_images=frames[1:])
    master.resize((512, 512), Image.LANCZOS).save(
        os.path.join(os.path.dirname(OUT), "dupclean.png")
    )
    print("已生成", os.path.abspath(OUT))


if __name__ == "__main__":
    main()