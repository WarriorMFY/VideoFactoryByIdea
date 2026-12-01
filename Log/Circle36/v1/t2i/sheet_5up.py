"""五档连续谱：大远景 → 特写，同一骨架，只换景别句。"""
import pathlib
from PIL import Image, ImageDraw

BASE = pathlib.Path(__file__).resolve().parent
ORDER = [("L5 wide", "L5-wide"), ("L1 full", "L1-full"), ("L2b medium", "L2b-thigh"),
         ("L3 close", "L3-close"), ("L4b face", "L4b-nolist")]
H = 720
PAD = 10

tiles = []
for label, i in ORDER:
    im = Image.open(BASE / "runs" / i / "out.png").convert("RGB")
    w = round(im.width * H / im.height)
    tiles.append((label, im.resize((w, H), Image.LANCZOS)))

W = sum(t.width for _, t in tiles) + PAD * (len(tiles) + 1)
sheet = Image.new("RGB", (W, H + 32), (22, 22, 22))
draw = ImageDraw.Draw(sheet)

x = PAD
for label, tile in tiles:
    sheet.paste(tile, (x, 26))
    draw.text((x + 4, 8), label, fill=(235, 235, 235))
    x += tile.width + PAD

out = BASE / "sheet-5up.png"
sheet.save(out)
print(f"[sheet] {out} {sheet.width}x{sheet.height}")
