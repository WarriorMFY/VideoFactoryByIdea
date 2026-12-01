"""四联对比条：同一骨架提示词，只换景别句。"""
import pathlib
from PIL import Image, ImageDraw

BASE = pathlib.Path(__file__).resolve().parent
IDS = ["L1-full", "L2-medium", "L3-close", "L4-face"]
H = 780
PAD = 10

tiles = []
for i in IDS:
    im = Image.open(BASE / "runs" / i / "out.png").convert("RGB")
    w = round(im.width * H / im.height)
    tiles.append((i, im.resize((w, H), Image.LANCZOS)))

W = sum(t.width for _, t in tiles) + PAD * (len(tiles) + 1)
sheet = Image.new("RGB", (W, H + 36), (22, 22, 22))
draw = ImageDraw.Draw(sheet)

x = PAD
for name, tile in tiles:
    sheet.paste(tile, (x, 30))
    draw.text((x + 4, 9), name, fill=(235, 235, 235))
    x += tile.width + PAD

out = BASE / "sheet-4up.png"
sheet.save(out)
print(f"[sheet] {out} {sheet.width}x{sheet.height}")
