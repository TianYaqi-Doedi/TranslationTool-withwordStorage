#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成应用图标：黑底 + 正中心白色圆，圆面积为图标面积的一半。"""

import math
import os

from PIL import Image, ImageDraw


def make_master(size=1024, supersample=4):
    # 在高分辨率画布上绘制，再缩小，保证圆边缘平滑无锯齿
    s = size * supersample
    img = Image.new("RGBA", (s, s), (0, 0, 0, 255))
    draw = ImageDraw.Draw(img)

    # 圆面积 = s^2 / 2  =>  r = s / sqrt(2*pi)
    radius = s / math.sqrt(2 * math.pi)
    cx = cy = s / 2
    draw.ellipse(
        [cx - radius, cy - radius, cx + radius, cy + radius],
        fill=(255, 255, 255, 255),
    )
    return img.resize((size, size), Image.LANCZOS)


def main():
    base = os.path.dirname(os.path.abspath(__file__))
    work = os.path.join(base, "icon_work")
    os.makedirs(work, exist_ok=True)

    master_path = os.path.join(work, "master_1024.png")
    make_master(1024).save(master_path)

    master = Image.open(master_path).convert("RGBA")
    sizes = [1024, 512, 256, 128, 32, 16]
    frames = [master.resize((sz, sz), Image.LANCZOS) for sz in sizes]

    out = os.path.join(base, "icon.icns")
    frames[0].save(out, format="ICNS", append_images=frames[1:])
    print(out)


if __name__ == "__main__":
    main()
