"""大远景归因条：清单压力 vs 场景纵深。"""
import pathlib
from PIL import Image, ImageDraw

BASE = pathlib.Path(__file__).resolve().parent
PAIR = [("L5b-num  full list + bare wall  r=0.38", "L5b-num"),
        ("L5c-min  minimal list + depth  r=0.275", "L5c-min")]
H = 860
PAD = 12

tiles = []
for label, i in PAIR:
    im = Image.open(BASE / "runs" / i / "out.png").convert("RGB")
    w = round(im.width * H / im.height)
    tiles.append((label, im.resize((w, H), Image.LANCZOS)))

W = sum(t.width for _, t in tiles) + PAD * (len(tiles) + 1)
sheet = Image.new("RGB", (W, H + 34), (22, 22, 22))
draw = ImageDraw.Draw(sheet)

x = PAD
for label, tile in tiles:
    sheet.paste(tile, (x, 28))
    draw.text((x + 4, 9), label, fill=(235, 235, 235))
    x += tile.width + PAD

out = BASE / "sheet-l5bc.png"
sheet.save(out)
print(f"[sheet] {out} {sheet.width}x{sheet.height}")
