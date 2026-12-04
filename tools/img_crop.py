"""裁一小块并放大，用来肉眼核对细节（图例描边、刻度、线宽这些 1~2px 的事）。

用法：
    python tools/img_crop.py 图.png 输出.png x0 y0 x1 y1 [放大倍数]

坐标原点在左上角，单位是像素。放大用最近邻，不做插值——插值会把 1px 的
白描边糊掉，正好毁掉要核对的东西。
"""
import sys

from PIL import Image


def main(argv):
    if len(argv) < 7:
        print(__doc__)
        return 2
    src, dst = argv[1], argv[2]
    x0, y0, x1, y1 = (int(v) for v in argv[3:7])
    scale = int(argv[7]) if len(argv) > 7 else 3
    im = Image.open(src).convert('RGB').crop((x0, y0, x1, y1))
    im = im.resize((im.width * scale, im.height * scale), Image.NEAREST)
    im.save(dst)
    print(f'{dst}  {im.width}x{im.height}  (from {src} {x1-x0}x{y1-y0} x{scale})')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
