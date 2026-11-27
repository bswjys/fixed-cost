#!/usr/bin/env python3
"""고정비용 가계부 아이콘 생성기 (PIL 전용).

파란 꽉 찬 사각형 위에 흰 ₩ 를 얹은 아이콘을 1024px 로 그린 뒤
아이폰 홈 화면(180px)과 PWA(192·512px) 크기로 줄여 저장한다.

    python3 make_icons.py
"""
import os

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
SIZE = 1024
TARGETS = [(512, "icon-512.png"), (192, "icon-192.png"), (180, "icon-180.png")]
FONT_PATH = "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf"


def gradient(size):
    top = (59, 140, 250)     # #3B8CFA
    bottom = (27, 100, 218)  # #1B64DA
    img = Image.new("RGB", (size, size), top)
    d = ImageDraw.Draw(img)
    for y in range(size):
        t = y / (size - 1)
        d.line(
            [(0, y), (size, y)],
            fill=(
                int(top[0] + (bottom[0] - top[0]) * t),
                int(top[1] + (bottom[1] - top[1]) * t),
                int(top[2] + (bottom[2] - top[2]) * t),
            ),
        )
    return img


def main():
    size = SIZE
    img = gradient(size)
    d = ImageDraw.Draw(img, "RGBA")

    # 부드러운 원 장식
    d.ellipse([size * 0.62, -size * 0.22, size * 1.18, size * 0.34], fill=(255, 255, 255, 38))
    d.ellipse([-size * 0.3, size * 0.6, size * 0.32, size * 1.22], fill=(20, 80, 190, 60))
    d.ellipse([size * 0.13, size * 0.13, size * 0.87, size * 0.87], fill=(255, 255, 255, 32))

    # 흰 ₩
    font = ImageFont.truetype(FONT_PATH, int(size * 0.56))
    d.text((size / 2, size * 0.525), "₩", font=font, fill="white", anchor="mm",
           stroke_width=int(size * 0.011), stroke_fill="white")

    for px, name in TARGETS:
        img.resize((px, px), Image.LANCZOS).save(os.path.join(HERE, name), "PNG", optimize=True)
        print("saved", name, px)


if __name__ == "__main__":
    main()
