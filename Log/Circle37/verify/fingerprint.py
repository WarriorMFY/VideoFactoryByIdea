#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
shot fingerprint · 计算单个镜头的指纹数字（A 定位锚 / B 像素 / C 运动）

用法
  # 1) 已知边界
  python3 fingerprint.py --video a.mp4 --in 17.40 --out 19.633 --json seg14.json
  # 2) 只给一个时刻，自动找它所在的镜头边界
  python3 fingerprint.py --video a.mp4 --at 18.5 --window 3 --json seg14.json
  # 3) 扫全片切点
  python3 fingerprint.py --video a.mp4 --scan 0 60 --json cuts.json

依赖：ffmpeg / ffprobe、numpy、pillow
输出：JSON（字段含义见 SKILL.md）。所有数字均可用同一命令复算。
"""
import argparse, json, os, shutil, subprocess, sys, tempfile
import numpy as np
from PIL import Image

WIDTH = 960

# [PATCH 2026-11-28 Circle37] 本机无 ffprobe.exe / ffmpeg 不在 PATH，
# 仅把可执行名换成绝对路径，算法未改一字。详见 Log/Circle37/log.md
import sys as _sys
FFPROBE = [_sys.executable, r"F:/AgentWorkArea/WorkBuddy/CardStudio\Log\Circle37\verify\bin\ffprobe_shim.py"]
FFMPEG = r"F:/AgentWorkArea/WorkBuddy/CardStudio\Tool\_deps\imageio_ffmpeg\binaries\ffmpeg-win-x86_64-v9.0.2.exe"



# ---------- 基础 ----------
def probe(path):
    out = subprocess.run([*FFPROBE, '-v', 'error', '-select_streams', 'v:0',
                          '-show_entries', 'stream=r_frame_rate,width,height',
                          '-show_entries', 'format=duration',
                          '-of', 'default=nw=1', path],
                         capture_output=True, text=True).stdout
    d = {}
    for line in out.strip().splitlines():
        k, _, v = line.partition('=')
        d[k] = v
    num, den = d.get('r_frame_rate', '30/1').split('/')
    fps = float(num) / float(den)
    return {'fps': fps, 'w': int(d.get('width', 0)), 'h': int(d.get('height', 0)),
            'duration': float(d.get('duration', 0))}


def grab(video, t0, dur, width=WIDTH, pattern='%05d.png'):
    """按绝对时间抽帧，返回 [(文件, 帧号)]。帧号 = round(t*fps)，由调用方补齐。"""
    tmp = tempfile.mkdtemp(prefix='fp_')
    subprocess.run([FFMPEG, '-v', 'error', '-ss', f'{t0:.4f}', '-t', f'{dur:.4f}',
                    '-i', video, '-vf', f'scale={width}:-1', '-fps_mode', 'passthrough',
                    '-q:v', '1', os.path.join(tmp, pattern), '-y'], check=True)
    return tmp, sorted(os.path.join(tmp, f) for f in os.listdir(tmp))


def luma(rgb):
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def load_luma(files):
    return np.stack([luma(np.asarray(Image.open(f).convert('RGB'), dtype=np.float32))
                     for f in files])


def diff_stats(Y):
    means, peaks = [], []
    for i in range(1, len(Y)):
        d = np.abs(Y[i] - Y[i - 1])
        means.append(float(d.mean()))
        thr = np.percentile(d, 95)
        peaks.append(float(d[d >= thr].mean()) if (d >= thr).any() else 0.0)
    return np.array(means), np.array(peaks)


def phase_shift(a, b):
    """b 相对 a 的整像素位移 (dx, dy)。只对刚性平移有效，缩放会被近似成大位移。"""
    win = np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1]))
    A = np.fft.rfft2((a - a.mean()) * win)
    B = np.fft.rfft2((b - b.mean()) * win)
    R = A * np.conj(B)
    R /= np.abs(R) + 1e-9
    r = np.fft.irfft2(R, s=a.shape)
    dy, dx = np.unravel_index(np.argmax(r), r.shape)
    if dy > a.shape[0] // 2:
        dy -= a.shape[0]
    if dx > a.shape[1] // 2:
        dx -= a.shape[1]
    return int(dx), int(dy)


# ---------- 切点扫描 ----------
def find_cuts(video, t0, t1, thr=20.0, soft=8.0, adaptive=False):
    info = probe(video)
    fps = info['fps']
    dur = max(0.1, t1 - t0)
    tmp, files = grab(video, t0, dur, width=640)
    try:
        Y = load_luma(files)
        means, _ = diff_stats(Y)
        # 自适应只用于 scan：噪声大的片源（颗粒/抖动）会把固定 8 打得到处都是。
        # locate 不用自适应——窗口里若同时含静止段和运动段，中位数会被抬高，真边界反而被吃掉。
        soft_eff = max(soft, float(np.median(means)) * 2.2) if adaptive else soft
        cuts = []
        for i, m in enumerate(means):
            if m >= thr:
                cuts.append({'frame': int(round((t0 + (i + 1) / fps) * fps)),
                             't': round(t0 + (i + 1) / fps, 3),
                             'strength': round(float(m), 2), 'type': 'hard'})
            elif m >= soft_eff:
                cuts.append({'frame': int(round((t0 + (i + 1) / fps) * fps)),
                             't': round(t0 + (i + 1) / fps, 3),
                             'strength': round(float(m), 2), 'type': 'soft'})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return cuts


def nms(cuts, gap=0.4):
    """非极大值抑制：gap 秒内只留最强的一个"""
    out = []
    for c in sorted(cuts, key=lambda x: -x['strength']):
        if all(abs(c['t'] - o['t']) >= gap for o in out):
            out.append(c)
    return sorted(out, key=lambda x: x['t'])


def locate(video, at, window, thr=20.0, min_len=1.0):
    """在 [at-window, at+window] 内找切点，返回 at 所在镜头的 [in, out]

    候选组合按代价排序：代价 = 距 at 的距离 + 非硬切的惩罚，并强制段长 >= min_len。
    这样能避免"连续运动镜头里的弱切"把镜头切成碎片。
    """
    info = probe(video)
    fps, total = info['fps'], info['duration']
    t0 = max(0.0, at - window)
    t1 = min(total, at + window)
    merged = nms(find_cuts(video, t0, t1, thr=thr, adaptive=False), gap=0.4)

    lefts = [c for c in merged if c['t'] <= at]
    rights = [c for c in merged if c['t'] > at]

    best, best_cost = None, 1e9
    for l in (lefts + [None]):
        for r in (rights + [None]):
            tl = l['t'] if l else t0
            tr = r['t'] if r else t1
            if tr - tl < min_len:
                continue
            cost = (at - tl) + (tr - at)
            cost += 0 if (l and l['type'] == 'hard') else 1.0
            cost += 0 if (r and r['type'] == 'hard') else 1.0
            if cost < best_cost:
                best, best_cost = (tl, tr, l, r), cost
    if best is None:
        return t0, t1, merged, 'low'
    tl, tr, l, r = best
    if l and r and l['type'] == 'hard' and r['type'] == 'hard' and tr - tl >= 1.0:
        conf = 'high'
    elif l and r:
        conf = 'medium'
    else:
        conf = 'low'
    return tl, tr, merged, conf


# ---------- 指纹 ----------
def analyze(video, t_in, t_out):
    info = probe(video)
    fps = info['fps']
    dur = max(1.0 / fps, t_out - t_in)
    tmp, files = grab(video, t_in, dur)
    try:
        rgbs = [np.asarray(Image.open(f).convert('RGB'), dtype=np.float32) for f in files]
        Y = np.stack([luma(r) for r in rgbs])
        n = len(Y)

        pix = {
            'luma_mean': round(float(Y.mean()), 2),
            'luma_std': round(float(Y.std()), 2),
            'luma_p05': round(float(np.percentile(Y, 5)), 1),
            'luma_p50': round(float(np.percentile(Y, 50)), 1),
            'luma_p95': round(float(np.percentile(Y, 95)), 1),
            'black_pct': round(float((Y < 16).mean() * 100), 2),
            'white_pct': round(float((Y > 235).mean() * 100), 2),
        }
        sat, warm = [], []
        for im in rgbs:
            mx, mn = im.max(axis=2), im.min(axis=2)
            sat.append(float(((mx - mn) / (mx + 1e-6)).mean()))
            warm.append(float(im[..., 0].mean() - im[..., 2].mean()))
        pix['sat_mean'] = round(float(np.mean(sat)), 3)
        pix['warm_r_minus_b'] = round(float(np.mean(warm)), 2)

        gys, gxs = [], []
        for y in Y[::5]:
            gy, gx = np.gradient(y)
            gys.append(gy); gxs.append(gx)
        gmag = np.sqrt(np.stack(gys) ** 2 + np.stack(gxs) ** 2)
        pix['edge_mean'] = round(float(gmag.mean()), 2)
        pix['edge_density_pct'] = round(float((gmag > 20).mean() * 100), 2)

        means, peaks = diff_stats(Y)
        shifts = [phase_shift(Y[i - 1], Y[i]) for i in range(1, n)]
        sx = sum(s[0] for s in shifts); sy = sum(s[1] for s in shifts)
        secs = n / fps
        motion = {
            'diff_mean_median': round(float(np.median(means)), 2),
            'diff_mean_p90': round(float(np.percentile(means, 90)), 2),
            'diff_mean_max': round(float(means.max()), 2),
            'diff_peak_median': round(float(np.median(peaks)), 2),
            'diff_peak_p90': round(float(np.percentile(peaks, 90)), 2),
            'peak_over_mean': round(float(np.median(peaks) / (np.median(means) + 1e-6)), 2),
            'global_shift_px': [int(sx), int(sy)],
            'shift_per_sec_px': [round(sx / secs, 2), round(sy / secs, 2)],
            'shift_abs_median_px': round(float(np.median([abs(a) + abs(b) for a, b in shifts])), 2),
        }

        q = Image.open(files[len(files) // 2]).convert('RGB').resize((240, 135))
        qs = np.asarray(q.quantize(colors=4, method=Image.FASTOCTREE).convert('RGB')).reshape(-1, 3)
        uniq, cnt = np.unique(qs, axis=0, return_counts=True)
        order = np.argsort(-cnt)[:4]
        palette = [{'hex': '#%02x%02x%02x' % tuple(int(v) for v in uniq[i]),
                    'pct': round(float(cnt[i] / len(qs) * 100), 1)} for i in order]

        frame_in = int(round(t_in * fps))
        frame_out = frame_in + n - 1
        return {
            'locator': {
                'src': os.path.abspath(video),
                'fps': round(fps, 3),
                'src_size': f"{info['w']}x{info['h']}",
                't_in': round(t_in, 3), 't_out': round(t_out, 3),
                'frame_in': frame_in, 'frame_out': frame_out,
                'frames': n, 'duration_s': round(n / fps, 3),
            },
            'pixel': pix,
            'motion': motion,
            'palette': palette,
            'description': {
                'content': '', 'camera': '', 'material': '',
                'color': '', 'repro_frame': '', 'repro_color': '',
                'pitfalls': '', 'boundary_fix': '',
            },
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cut_strength(video, t, fps):
    """时间 t 处的切点强度 = 帧 t 与帧 t-1 的差分（按帧号对齐，不靠秒）"""
    k = int(round(t * fps))
    t0 = max(0.0, (k - 3) / fps)
    tmp, files = grab(video, t0, 6.0 / fps, width=640)
    try:
        if len(files) < 2:
            return None
        Y = load_luma(files)
        k0 = int(round(t0 * fps))
        i = k - k0
        if i < 1 or i >= len(Y):
            i = min(max(1, i), len(Y) - 1)
        return round(float(np.abs(Y[i] - Y[i - 1]).mean()), 2)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--video', required=True)
    ap.add_argument('--in', dest='t_in', type=float)
    ap.add_argument('--out', dest='t_out', type=float)
    ap.add_argument('--at', type=float, help='已知某个时刻，自动找它所在镜头')
    ap.add_argument('--window', type=float, default=3.0)
    ap.add_argument('--scan', nargs=2, type=float, metavar=('T0', 'T1'))
    ap.add_argument('--thr', type=float, default=20.0, help='硬切阈值，默认 20')
    ap.add_argument('--soft', action='store_true', help='scan 时同时输出弱切（淡入/叠化）')
    ap.add_argument('--json', default='fingerprint.json')
    a = ap.parse_args()

    if a.scan:
        cuts = find_cuts(a.video, a.scan[0], a.scan[1], thr=a.thr, adaptive=True)
        if not a.soft:
            cuts = [c for c in cuts if c['type'] == 'hard']
        cuts = nms(cuts)
        json.dump({'video': os.path.abspath(a.video), 'range': a.scan, 'cuts': cuts},
                  open(a.json, 'w'), ensure_ascii=False, indent=1)
        print(f'{len(cuts)} cuts -> {a.json}')
        for c in cuts:
            print(f"  {c['t']:7.3f}s  frame {c['frame']:5d}  {c['strength']:6.2f}  {c['type']}")
        return

    if a.at is not None:
        t_in, t_out, cuts, conf = locate(a.video, a.at, a.window, thr=a.thr)
        print(f'locate @ {a.at}s -> {t_in:.3f} ~ {t_out:.3f}  ({t_out - t_in:.2f}s, 置信 {conf})')
        if conf == 'low':
            print('  ! 未找到可靠边界，建议改用 --in / --out 手动指定')
    elif a.t_in is not None and a.t_out is not None:
        t_in, t_out = a.t_in, a.t_out
        cuts = []
    else:
        sys.exit('需要 --in/--out，或 --at，或 --scan')

    d = analyze(a.video, t_in, t_out)
    fps = d['locator']['fps']
    si = cut_strength(a.video, t_in, fps)
    so = cut_strength(a.video, t_out, fps)
    d['locator']['cut_in_strength'] = si
    d['locator']['cut_out_strength'] = so

    def kind(v):
        if v is None:
            return 'n/a'
        return '硬切' if v >= 20 else ('叠化/淡入' if v >= 5 else '连续')
    d['locator']['cut_type'] = f'{kind(si)} / {kind(so)}'
    if a.at is not None:
        d['locator']['nearby_cuts'] = cuts
        d['locator']['locate_confidence'] = conf

    json.dump(d, open(a.json, 'w'), ensure_ascii=False, indent=1)
    L, M = d['locator'], d['motion']
    print(f"frames {L['frame_in']}-{L['frame_out']} ({L['frames']}f, {L['duration_s']}s)")
    print(f"cut in={si} out={so}  {L['cut_type']}")
    print(f"luma={d['pixel']['luma_mean']}  edge={d['pixel']['edge_density_pct']}%  "
          f"diff_mean={M['diff_mean_median']}  peak/mean={M['peak_over_mean']}  "
          f"shift={M['global_shift_px']}")
    print(f'-> {a.json}')


if __name__ == '__main__':
    main()
