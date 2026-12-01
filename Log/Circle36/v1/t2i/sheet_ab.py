"""归因对照条：同景别句，只改描述卡里是否点名画幅外部位。"""
import pathlib
from PIL import Image, ImageDraw

BASE = pathlib.Path(__file__).resolve().parent
PAIR = [("L4-face  (desc names trousers/feet/arms)", "L4-face"),
        ("L4b-nolist  (same shot line, list removed)", "L4b-nolist")]
H = 820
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

out = BASE / "sheet-ab.png"
sheet.save(out)
print(f"[sheet] {out} {sheet.width}x{sheet.height}")
