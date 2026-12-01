#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
shot fingerprint · 把 fingerprint.py 产出的 JSON 渲染成一张指纹卡 PNG

用法
  python3 render_card.py --json seg14.json --out card.png
  python3 render_card.py --json seg14.json --out card.png --title "SEG-14 加加林头盔特写"

先填 JSON 里的 description 字段（留空则显示占位符），再渲染。
依赖：ffmpeg、pillow
"""
import argparse, json, os, shutil, subprocess, tempfile
from PIL import Image, ImageDraw, ImageFont

# [PATCH 2026-11-28 Circle37] 本机无 ffprobe.exe / ffmpeg 不在 PATH，
# 仅把可执行名换成绝对路径，算法未改一字。详见 Log/Circle37/log.md
import sys as _sys
FFPROBE = [_sys.executable, r"F:/AgentWorkArea/WorkBuddy/CardStudio\Log\Circle37\verify\bin\ffprobe_shim.py"]
FFMPEG = r"F:/AgentWorkArea/WorkBuddy/CardStudio\Tool\_deps\imageio_ffmpeg\binaries\ffmpeg-win-x86_64-v9.0.2.exe"

BG, PANEL, GOLD, TXT, DIM = '#14120f', '#1c1916', '#c9a55c', '#efe5d2', '#9a8d78'

SANS_CANDIDATES = [
    r'C:/Windows/Fonts/msyh.ttc',  # [PATCH Circle37] Windows 中文字体
    '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf',
    '/System/Library/Fonts/PingFang.ttc',
    '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc',
]
SERIF_CANDIDATES = [
    r'C:/Windows/Fonts/msyhbd.ttc',  # [PATCH Circle37]
    '/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc',
    '/System/Library/Fonts/Songti.ttc',
    SANS_CANDIDATES[0],
]
MONO_CANDIDATES = [
    r'C:/Windows/Fonts/consola.ttf',  # [PATCH Circle37]
    '/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf',
    '/System/Library/Fonts/Menlo.ttc',
]

def pick(cands):
    for p in cands:
        if os.path.exists(p):
            return p
    return cands[0]

SANS, SERIF, MONO = pick(SANS_CANDIDATES), pick(SERIF_CANDIDATES), pick(MONO_CANDIDATES)
_cache = {}
def F(path, size):
    k = (path, size)
    if k not in _cache:
        _cache[k] = ImageFont.truetype(path, size)
    return _cache[k]

def has_cjk(s):
    return any('\u4e00' <= c <= '\u9fff' for c in s)

def wrap(dr, text, font, maxw):
    line, out = '', []
    for ch in text:
        if dr.textlength(line + ch, font=font) > maxw:
            out.append(line); line = ch
        else:
            line += ch
    out.append(line)
    return out


def strip_frames(src, t_in, t_out, n, w, h, tmp):
    os.makedirs(tmp, exist_ok=True)
    span = max(0.02, (t_out - t_in) - 0.09)   # 首尾各内缩约 1 帧，避免抽到相邻镜头
    out = []
    for i in range(n):
        t = t_in + 0.02 + span * i / max(1, n - 1)
        p = os.path.join(tmp, f's{i}.jpg')
        subprocess.run([FFMPEG, '-v', 'error', '-ss', f'{t:.3f}', '-i', src,
                        '-frames:v', '1', '-vf', f'scale={w*2}:-1', '-q:v', '2', p, '-y'],
                       capture_output=True)
        out.append((round(t, 2), p))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', required=True)
    ap.add_argument('--out', default='card.png')
    ap.add_argument('--title', default='')
    ap.add_argument('--frames', type=int, default=6)
    a = ap.parse_args()

    d = json.load(open(a.json))
    L, P, M = d['locator'], d['pixel'], d['motion']
    pal = d.get('palette', [])
    desc = {k: v for k, v in d.get('description', {}).items() if v}

    title = a.title or os.path.splitext(os.path.basename(a.json))[0]
    W = 1680
    col_y, strip_y = 374, 182

    # 先量描述高度
    probe_img = Image.new('RGB', (10, 10))
    pdr = ImageDraw.Draw(probe_img)
    body_font = F(SANS, 21)
    maxw = 1616 - 284
    desc_h = 0
    if desc:
        for _, v in desc.items():
            desc_h += 29 * len(wrap(pdr, str(v), body_font, maxw)) + 10
    by = 1112
    H = by + 56 + desc_h + 96 if desc else 1120

    img = Image.new('RGB', (W, H), BG)
    dr = ImageDraw.Draw(img)

    # header
    dr.rectangle([0, 0, W, 6], fill=GOLD)
    dr.text((64, 44), title, font=F(SERIF, 54), fill=GOLD)
    dr.text((64, 130), f"SHOT  FINGERPRINT  /  {L['src'].split('/')[-1]}  /  {L['src_size']}  /  {L['fps']:.3f} fps",
            font=F(MONO, 24), fill=DIM)
    dr.text((1180, 130), f"帧 {L['frame_in']} – {L['frame_out']}", font=F(SANS, 21), fill=DIM)

    # 胶片条
    tw, th = 250, 141
    tmpd = tempfile.mkdtemp(prefix='card_')
    try:
        frames = strip_frames(L['src'], L['t_in'], L['t_out'], a.frames, tw, th, tmpd)
        for i, (t, p) in enumerate(frames):
            x = 64 + i * (tw + 10)
            if os.path.exists(p) and os.path.getsize(p) > 0:
                im = Image.open(p).convert('RGB').resize((tw, th), Image.LANCZOS)
            else:
                im = Image.new('RGB', (tw, th), PANEL)
            img.paste(im, (x, strip_y))
            dr.rectangle([x, strip_y, x + tw - 1, strip_y + th - 1], outline='#3a342b')
            dr.rectangle([x, strip_y, x + 76, strip_y + 20], fill='#000000')
            dr.text((x + 5, strip_y + 3), f'{t:.2f}s', font=F(MONO, 15), fill=GOLD)
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)

    def section(x, y, no, name, w):
        dr.rectangle([x, y, x + 34, y + 34], fill=GOLD)
        dr.text((x + 8, y + 6), no, font=F(MONO, 22), fill='#14120f')
        dr.text((x + 46, y + 3), name, font=F(SERIF, 27), fill=GOLD)
        dr.line([x, y + 48, x + w, y + 48], fill='#3a342b', width=1)
        return y + 64

    def rows(x, y, items, rh=37, kw=196):
        for k, v in items:
            dr.text((x, y), k, font=F(SANS, 21), fill=DIM)
            s = str(v)
            dr.text((x + kw, y - 1), s, font=(F(SANS, 22) if has_cjk(s) else F(MONO, 23)), fill=TXT)
            y += rh
        return y

    # A
    x, w = 64, 470
    y = section(x, col_y, 'A', '定位锚 LOCATOR', w)
    y = rows(x, y, [
        ('时间码 in', f"{L['t_in']:.3f} s"), ('时间码 out', f"{L['t_out']:.3f} s"),
        ('帧号 in', L['frame_in']), ('帧号 out', L['frame_out']),
        ('帧数', L['frames']), ('时长', f"{L['duration_s']:.3f} s"),
        ('源帧率', f"{L['fps']:.3f} fps"),
        ('入点切点强度', L.get('cut_in_strength')), ('出点切点强度', L.get('cut_out_strength')),
        ('切点类型', L.get('cut_type', '')),
    ])

    # 自动判读
    if M['peak_over_mean'] > 3 and abs(M['shift_per_sec_px'][0]) < 8 and abs(M['shift_per_sec_px'][1]) < 8:
        kind = 'LIVE · 局部形变', '运动仅发生在局部（面部/火焰/烟）'
    elif M['diff_mean_median'] < 2.5 and abs(M['shift_per_sec_px'][0]) + abs(M['shift_per_sec_px'][1]) < 2:
        kind = 'STATIC · 完全静止', '全段几乎无位移、无局部变化'
    elif abs(M['shift_per_sec_px'][0]) + abs(M['shift_per_sec_px'][1]) >= 8:
        kind = 'MOVE · 整幅运动', '推拉/横移为主，需 ROI 再判形变'
    else:
        kind = 'GOLD · 缓慢生长', '变化分散且量级小，多为线条动画'
    if P['edge_density_pct'] > 8:
        mat = '线稿 / 高对比图形'
    elif P['sat_mean'] < 0.2:
        mat = '去色实拍'
    else:
        mat = '实拍影像'

    # D
    y += 22
    y = section(x, y, 'D', '判读 READOUT', w)
    y = rows(x, y, [('类型', kind[0]), ('依据', kind[1]), ('材质倾向', mat), ('来源', os.path.basename(a.json))], rh=36)

    # B
    x, w = 566, 470
    y = section(x, col_y, 'B', '像素指纹 PIXEL', w)
    y = rows(x, y, [
        ('亮度 mean', f"{P['luma_mean']:.2f}"),
        ('亮度 std', f"{P['luma_std']:.2f}"),
        ('亮度 p05/50/95', f"{P['luma_p05']:.1f}/{P['luma_p50']:.1f}/{P['luma_p95']:.1f}"),
        ('黑场 <16', f"{P['black_pct']:.2f} %"),
        ('高光 >235', f"{P['white_pct']:.2f} %"),
        ('饱和度 mean', f"{P['sat_mean']:.3f}"),
        ('色温 R-B', f"{P['warm_r_minus_b']:+.2f}"),
        ('边缘强度', f"{P['edge_mean']:.2f}"),
        ('边缘密度', f"{P['edge_density_pct']:.2f} %"),
    ])
    y += 14
    dr.text((x, y), '主色 TOP-4', font=F(SANS, 21), fill=DIM); y += 32
    for i, item in enumerate(pal[:4]):
        dr.rectangle([x + i * 116, y, x + i * 116 + 104, y + 50], fill=item['hex'], outline='#3a342b')
        dr.text((x + i * 116, y + 56), item['hex'].upper(), font=F(MONO, 14), fill=DIM)
        dr.text((x + i * 116, y + 74), f"{item['pct']}%", font=F(MONO, 16), fill=GOLD)

    # C
    x, w = 1068, 548
    y = section(x, col_y, 'C', '运动指纹 MOTION', w)
    y = rows(x, y, [
        ('差分 mean 中位', f"{M['diff_mean_median']:.2f}"),
        ('差分 mean p90', f"{M['diff_mean_p90']:.2f}"),
        ('差分 mean max', f"{M['diff_mean_max']:.2f}"),
        ('差分 peak 中位', f"{M['diff_peak_median']:.2f}"),
        ('差分 peak p90', f"{M['diff_peak_p90']:.2f}"),
        ('peak / mean', f"{M['peak_over_mean']:.2f}"),
        ('全局位移 Σ', f"{M['global_shift_px'][0]} , {M['global_shift_px'][1]} px"),
        ('位移速度', f"{M['shift_per_sec_px'][0]:+.2f} px/s"),
        ('逐帧位移中位', f"{M['shift_abs_median_px']:.2f} px"),
    ], kw=206)
    y += 14
    verdict = d.get('verdict') or kind[0]
    dr.rectangle([x, y, x + w, y + 110], fill=PANEL, outline='#3a342b')
    dr.text((x + 16, y + 10), '判 定', font=F(SANS, 18), fill=DIM)
    dr.text((x + 16, y + 38), verdict, font=F(SERIF, 27), fill='#d9b06a')
    dr.text((x + 16, y + 78), f"peak/mean = {M['peak_over_mean']:.2f}", font=F(MONO, 18), fill=TXT)

    # E
    if desc:
        dr.line([64, by - 30, W - 64, by - 30], fill='#3a342b')
        dr.rectangle([64, by, 98, by + 34], fill=GOLD)
        dr.text((72, by + 6), 'E', font=F(MONO, 22), fill='#14120f')
        dr.text((110, by + 3), '语义与复刻描述 DESCRIPTION', font=F(SERIF, 27), fill=GOLD)
        labels = {'content': '内容', 'camera': '镜头语言', 'material': '材质判定', 'color': '色彩',
                  'repro_frame': '复刻·取景', 'repro_color': '复刻·调色',
                  'pitfalls': '易错点', 'boundary_fix': '边界修正'}
        yy = by + 56
        for k, v in desc.items():
            dr.text((64, yy), labels.get(k, k), font=F(SANS, 21), fill=DIM)
            lines = wrap(dr, str(v), body_font, maxw)
            for j, ln in enumerate(lines):
                dr.text((284, yy + j * 29), ln, font=body_font, fill=TXT)
            yy += 29 * len(lines) + 10

    # footer
    dr.line([64, H - 84, W - 64, H - 84], fill='#3a342b')
    dr.text((64, H - 68), '算法：ffmpeg 逐帧抽 960px PNG；差分 mean=全图均值，peak=差异前 5% 像素均值；位移=相位相关；边缘=Sobel 梯度',
            font=F(SANS, 17), fill=DIM)
    dr.text((64, H - 42), 'fingerprint.py --json  →  render_card.py --json  →  PNG', font=F(MONO, 16), fill='#6f6555')
    dr.text((1180, H - 42), '所有数字可由同一命令复算', font=F(SANS, 16), fill='#6f6555')

    img.save(a.out)
    print(f'saved {a.out} {img.size}')


if __name__ == '__main__':
    main()
