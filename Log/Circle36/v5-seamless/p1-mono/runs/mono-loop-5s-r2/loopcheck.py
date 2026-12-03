"""闭环判据 v2（PIL 版，无需 cv2/numpy）：片内相邻帧差 + 末帧→首帧拼接面帧差。

用法：python loopcheck.py --frames-dir frames_all [--json loop.json]
判据：拼接面帧差 <= 片内相邻帧差 max，则纯正序复制粘贴帧级无缝。
帧差口径：灰度 abs diff，mean / max（0-255）。
"""
import argparse
import json
import os
import sys

from PIL import Image, ImageChops, ImageStat


def diff_stats(a, b):
    d = ImageChops.difference(a, b)
    mean = ImageStat.Stat(d).mean[0]
    mx = d.getextrema()[1]
    return float(mean), float(mx)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames-dir", required=True)
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    names = sorted(n for n in os.listdir(args.frames_dir) if n.lower().endswith(".png"))
    if len(names) < 2:
        raise SystemExit("帧不足")
    frames = [Image.open(os.path.join(args.frames_dir, n)).convert("L") for n in names]
    n = len(frames)
    w, h = frames[0].size

    means, maxs = [], []
    for i in range(1, n):
        m, mx = diff_stats(frames[i - 1], frames[i])
        means.append(m)
        maxs.append(mx)

    seam_m, seam_mx = diff_stats(frames[-1], frames[0])
    means_sorted = sorted(means)
    p95 = means_sorted[int(round(0.95 * (len(means_sorted) - 1)))]
    res = {
        "video": {"w": w, "h": h, "frames": n},
        "adjacent": {
            "mean_of_means": round(sum(means) / len(means), 4),
            "max_of_means": round(max(means), 4),
            "p95_of_means": round(p95, 4),
            "max_of_maxs": round(max(maxs), 4),
        },
        "seam_last_to_first": {"mean": round(seam_m, 4), "max": round(seam_mx, 4)},
        "verdict": {
            "seam_le_internal_max": bool(seam_m <= max(means)),
            "seam_le_p95": bool(seam_m <= p95),
        },
    }
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
