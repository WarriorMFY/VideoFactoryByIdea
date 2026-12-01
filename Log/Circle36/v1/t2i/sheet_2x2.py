"""2x2 析因矩阵：清单（完整/极简） x 场景（白墙/纵深）。"""
import pathlib
from PIL import Image, ImageDraw, ImageFont

BASE = pathlib.Path(__file__).resolve().parent
ROWS = [("FULL LIST", "L5b-num", "L5e-list-depth"),
        ("MIN LIST", "L5d-nolist-wall", "L5c-min")]
COLS = ["BARE WALL", "DEPTH"]
CELL_W, CELL_H = 470, 626
PAD, HEAD, LEFT = 10, 30, 0

tiles = {}
for _, l, r in ROWS:
    for i in (l, r):
        im = Image.open(BASE / "runs" / i / "out.png").convert("RGB")
        w = round(im.width * CELL_H / im.height)
        tiles[i] = im.resize((w, CELL_H), Image.LANCZOS)

W = PAD + len(COLS) * (CELL_W + PAD)
H = HEAD + len(ROWS) * (CELL_H + HEAD + PAD)
sheet = Image.new("RGB", (W, H), (22, 22, 22))
draw = ImageDraw.Draw(sheet)

for c, name in enumerate(COLS):
    x = PAD + c * (CELL_W + PAD)
    draw.text((x + 6, 8), name, fill=(240, 240, 240))

for r, (rname, lid, rid) in enumerate(ROWS):
    y = HEAD + r * (CELL_H + HEAD + PAD)
    draw.text((PAD, y), rname, fill=(200, 200, 200))
    for c, i in enumerate((lid, rid)):
        x = PAD + c * (CELL_W + PAD)
        t = tiles[i]
        sheet.paste(t, (x, y + 22))
        draw.text((x + 6, y + 2), i, fill=(235, 235, 235))

out = BASE / "sheet-2x2.png"
sheet.save(out)
print(f"[sheet] {out} {sheet.width}x{sheet.height}")
