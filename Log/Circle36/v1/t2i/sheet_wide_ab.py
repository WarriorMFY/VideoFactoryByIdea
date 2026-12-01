"""大远景写法对照：四分之一 vs 0.25 倍。"""
import pathlib
from PIL import Image, ImageDraw

BASE = pathlib.Path(__file__).resolve().parent
PAIR = [("L5-wide  'one quarter'  r=0.42", "L5-wide"),
        ("L5b-num  '0.25x'  r=0.38", "L5b-num")]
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

out = BASE / "sheet-wide-ab.png"
sheet.save(out)
print(f"[sheet] {out} {sheet.width}x{sheet.height}")
