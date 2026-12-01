#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分镜重绘链 · 单文件版（lite）

取源 → 切段 → 抽首尾帧 → 分区度量 → 裁长拼回，一条命令一步。
生成环节不在此脚本内（用你自己的图生视频通道，产物放 out/<段>.mp4 即可接上）。

  python shot_repaint.py fetch  <链接或本地片> --work W [--max-secs 120]
  python shot_repaint.py scan   W/src/<vid>/src.mp4 --out seg.csv --table segments.json
  python shot_repaint.py keys   --table segments.json --outdir keys --pad 1
  python shot_repaint.py measure --video out/S1.mp4 --video out/S2.mp4 --refdir keys --json metrics.json
  python shot_repaint.py assemble --table segments.json --indir out --outdir trim --compare 源片.mp4 --strip

依赖：ffmpeg、opencv-python、numpy。yt-dlp 只在 fetch 页面类来源时才需要。
判据：见 SKILL.md（硬切 hist_l1>0.30、机位稳定 <=1.0%/s、锚 ncc>=0.90、画风 hist_corr>=0.90）。
"""
import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

import cv2
import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
cv2.setNumThreads(2)

HIST_CUT = 0.30      # 硬切：相邻采样帧灰度直方图 L1/2
DRIFT_PCT_S = 1.0    # 机位稳定：位移累积 <= 1.0% 画宽/秒
NCC_ANCHOR = 0.90    # 首帧锚过线
HIST_CORR_OK = 0.90  # 画风不漂
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".flv", ".m4v"}


# ============================== 公共 ==============================
def find_ffmpeg(explicit=None):
    cand = [explicit, os.environ.get("FFMPEG"), shutil.which("ffmpeg")]
    try:
        import imageio_ffmpeg
        cand.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        pass
    for d in (Path.cwd() / "Tool" / "_deps" / "imageio_ffmpeg" / "binaries",
              Path(__file__).resolve().parent / "_deps" / "imageio_ffmpeg" / "binaries"):
        if d.is_dir():
            cand += [str(p) for p in sorted(d.glob("ffmpeg*"))]
    for c in cand:
        if c and Path(c).is_file():
            return str(c)
    sys.exit("找不到 ffmpeg：用 --ffmpeg 指定，或设环境变量 FFMPEG，或装 imageio-ffmpeg")


def run(cmd, check=True):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        sys.exit("命令失败：%s\n%s" % (cmd[0], (r.stderr or r.stdout)[-800:]))
    return r


def safe_path(path):
    """cv2 在 Windows 上读不了中文路径；非 ASCII 时链一份到临时 ASCII 路径。"""
    p = Path(path).resolve()
    if all(ord(c) < 128 for c in str(p)):
        return str(p)
    tmp = Path(tempfile.gettempdir()) / "sr_lite"
    tmp.mkdir(exist_ok=True)
    dst = tmp / (hashlib.sha1(str(p).encode("utf-8")).hexdigest()[:10] + p.suffix)
    if not dst.exists() or dst.stat().st_mtime < p.stat().st_mtime:
        shutil.copy2(p, dst)
    return str(dst)


def vcap(path):
    return cv2.VideoCapture(safe_path(path))


def imread(path):
    img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    return img


def imwrite(path, img):
    ext = Path(path).suffix or ".png"
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        sys.exit("写图失败：%s" % path)
    buf.tofile(str(path))


def probe_video(path):
    cap = vcap(path)
    if not cap.isOpened():
        sys.exit("打不开视频：%s" % path)
    d = {"fps": cap.get(cv2.CAP_PROP_FPS) or 24.0,
         "frames": int(cap.get(cv2.CAP_PROP_FRAME_COUNT)),
         "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
         "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))}
    cap.release()
    d["dur"] = round(d["frames"] / d["fps"], 3) if d["fps"] else 0.0
    return d


def load_table(path):
    p = Path(path).resolve()
    if not p.exists():
        sys.exit("段表不存在：%s" % p)
    return p, json.loads(p.read_text(encoding="utf-8"))


def table_source(table, table_path, override=None):
    src = Path(override) if override else Path(table["source"])
    if not src.is_absolute():
        src = (table_path.parent / src).resolve()
    if not src.exists():
        sys.exit("源片不存在：%s" % src)
    return src


# ============================== ⓪ 取源 ==============================
def kind_of(source):
    if Path(source).expanduser().is_file():
        return "file"
    if re.match(r"^https?://", source):
        suffix = Path(urllib.parse.urlparse(source).path).suffix.lower()
        return "direct" if suffix in VIDEO_EXT else "page"
    sys.exit("既不是本地文件，也不是 http(s) 链接：%s" % source)


def vid_of(source):
    tail = urllib.parse.urlparse(source).path.rstrip("/").split("/")[-1] or source
    return hashlib.sha1(tail.encode("utf-8")).hexdigest()[:8]


def canonical_id(source, ytdlp):
    """页面类先问 yt-dlp 要规范 id，短链与长链才落到同一个目录。"""
    if not ytdlp:
        return None
    r = run([ytdlp, "--get-id", "--no-playlist", "--no-warnings", source], check=False)
    lines = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
    return lines[-1] if r.returncode == 0 and lines else None


def get_page(source, dest, quality, ytdlp, ffmpeg):
    if not ytdlp:
        sys.exit("页面类链接需要 yt-dlp：--ytdlp 指定，或放进 PATH，或改用直链/本地片")
    fmt = (f"bv*[height<={quality}][vcodec^=avc1]+ba/"
           f"bv*[height<={quality}]+ba/b[height<={quality}]/b")
    cmd = [ytdlp, "-f", fmt, "--merge-output-format", "mp4",
           "--ffmpeg-location", ffmpeg, "--no-playlist", "--no-warnings",
           "--force-overwrites", "-N", "4",
           "-o", str(dest.with_suffix(".raw.%(ext)s")), source]
    r = run(cmd, check=False)
    if r.returncode != 0:
        sys.exit("yt-dlp 失败：\n" + (r.stderr or r.stdout)[-1200:])
    merged = sorted(dest.parent.glob("*.raw.mp4"))
    if not merged:
        sys.exit("yt-dlp 未产出 mp4，请检查格式选择")
    shutil.move(str(merged[0]), dest)
    for leftover in dest.parent.glob("*.raw.*"):
        leftover.unlink(missing_ok=True)


def get_direct(source, dest):
    req = urllib.request.Request(source, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as f:
        shutil.copyfileobj(resp, f, 1 << 20)


def cmd_fetch(a):
    ffmpeg = find_ffmpeg(a.ffmpeg)
    ytdlp = a.ytdlp or shutil.which("yt-dlp")
    kind = kind_of(a.source)
    vid = vid_of(a.source)
    if kind == "page":
        cid = canonical_id(a.source, ytdlp)
        if cid:
            vid = hashlib.sha1(cid.encode("utf-8")).hexdigest()[:8]
    outdir = Path(a.work) / "src" / vid
    outdir.mkdir(parents=True, exist_ok=True)
    dest = outdir / "src.mp4"
    t0 = time.time()

    if kind == "file":
        shutil.copy2(Path(a.source).expanduser(), dest)
    elif kind == "direct":
        get_direct(a.source, dest)
    else:
        get_page(a.source, dest, a.quality, ytdlp, ffmpeg)

    raw_dur = probe_video(dest)["dur"]
    truncated = None
    if raw_dur > a.max_secs:
        tmp = outdir / "src.trim.mp4"
        run([ffmpeg, "-v", "error", "-ss", "0", "-t", str(a.max_secs), "-i", dest,
             "-c", "copy", "-avoid_negative_ts", "1", tmp, "-y"])
        truncated, dest_old = raw_dur, dest
        shutil.move(str(tmp), dest_old)

    fin = probe_video(dest)
    meta = {"source": a.source, "kind": kind, "vid": vid, "out": str(dest),
            "bytes": dest.stat().st_size, "duration_s": fin["dur"], "fps": round(fin["fps"], 3),
            "width": fin["width"], "height": fin["height"],
            "truncated_from_s": truncated, "max_secs": a.max_secs,
            "quality_cap": a.quality, "elapsed_s": round(time.time() - t0, 1),
            "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    (outdir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
    print("%s  %dx%d  %.2fs  %.1fMB  %s"
          % (vid, fin["width"], fin["height"], fin["dur"], meta["bytes"] / 1e6, kind))
    if truncated:
        print("  原始 %.2fs，已截到 %.0fs（meta.truncated_from_s；流拷贝落在最近关键帧，别当精确切点）"
              % (truncated, a.max_secs))
    print("-> %s" % dest)


# ============================== ① 切段 ==============================
def hist_sig(gray_small):
    h = cv2.calcHist([gray_small], [0], None, [32], [0, 256])
    cv2.normalize(h, h)
    return h


def scan_points(video, secs, sr_fps):
    cap = vcap(video)
    if not cap.isOpened():
        sys.exit("打不开视频：%s" % video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    n_total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    w, h = int(cap.get(3)), int(cap.get(4))
    secs = secs if secs > 0 else (n_total / fps if fps else 0)
    step = max(1, int(round(fps / sr_fps)))
    n_use = min(n_total, int(round(secs * fps)))
    print("视频 %dx%d %.2ffps 共 %d 帧；分析前 %.1fs（每 %.2fs 取一帧，约 %d 采样）"
          % (w, h, fps, n_total, secs, step / fps, n_use // step))

    sift = cv2.SIFT_create(nfeatures=1200)
    matcher = cv2.BFMatcher(cv2.NORM_L2)
    rows, prev, prev_sig, idx = [], None, None, 0
    while idx + step <= n_use:
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if not ok:
            break
        t = idx / fps
        scale_w = 640.0 / frame.shape[1]
        small = cv2.resize(frame, (640, int(round(frame.shape[0] * scale_w))))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        sig = hist_sig(cv2.resize(gray, (160, 90)))
        row = dict(t=round(t, 2), frame=idx, tx=0.0, ty=0.0, rot=0.0, sc=1.0,
                   inl=1.0, match=0, hist_l1=0.0, dx_frac=0.0)
        if prev is not None and prev_sig is not None:
            row["hist_l1"] = round(float(np.abs(sig - prev_sig).sum() / 2.0), 4)
            k1, d1 = sift.detectAndCompute(prev, None)
            k2, d2 = sift.detectAndCompute(gray, None)
            if d1 is not None and d2 is not None and len(k1) > 8 and len(k2) > 8:
                knn = matcher.knnMatch(d1, d2, k=2)
                good = [m for p in knn if len(p) == 2 for m, n in [p]
                        if m.distance < 0.75 * n.distance]
                row["match"] = len(good)
                if len(good) >= 8:
                    p1 = np.float32([k1[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
                    p2 = np.float32([k2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
                    M, inl = cv2.estimateAffinePartial2D(
                        p1, p2, method=cv2.RANSAC, ransacReprojThreshold=3.0,
                        maxIters=3000, confidence=0.995)
                    if M is not None:
                        tx, ty = float(M[0, 2]), float(M[1, 2])
                        k = 1.0 / scale_w
                        row.update(tx=round(tx * k, 2), ty=round(ty * k, 2),
                                   rot=round(float(np.degrees(np.arctan2(M[0, 1], M[0, 0]))), 3),
                                   sc=round(float(np.hypot(M[0, 0], M[0, 1])), 5),
                                   inl=round(float(inl.mean()) if inl is not None else 0.0, 3))
                        row["dx_frac"] = round(float(np.hypot(tx, ty)) / 640.0, 5)
        rows.append(row)
        prev, prev_sig = gray, sig
        idx += step
    cap.release()
    return rows, fps, n_total, secs


def build_segments(rows, fps, total_dur, thr, min_sec):
    """按硬切点切段；短于 min_sec 的段并入前一段（min_sec=0 时保留全部）。"""
    cuts = [r["t"] for r in rows if r["hist_l1"] > thr]
    bounds = [0.0]
    for c in cuts:
        if c - bounds[-1] >= max(min_sec, 1e-6):
            bounds.append(round(c, 3))
    bounds.append(round(total_dur, 3))

    segs = []
    for i in range(len(bounds) - 1):
        s, e = bounds[i], bounds[i + 1]
        if e - s <= 0:
            continue
        inner = [r for r in rows if s <= r["t"] < e]
        dx = sum(r["dx_frac"] for r in inner) * 100
        segs.append({
            "id": "S%d" % (len(segs) + 1),
            "start": round(s, 3), "end": round(e, 3), "dur": round(e - s, 3),
            "frames": int(round((e - s) * fps)),
            "cut_in": round(inner[0]["hist_l1"], 3) if inner else 0.0,
            "dx_pct_per_s": round(dx / max(e - s, 1e-6), 2),
            "move": "moving" if dx / max(e - s, 1e-6) > DRIFT_PCT_S else "steady",
            "note": "",
        })
    return segs, cuts


def cmd_scan(a):
    rows, fps, n_total, secs = scan_points(a.video, a.secs, a.fps)
    if not rows:
        sys.exit("没有采到帧")
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        wr.writeheader()
        wr.writerows(rows)
    print("逐点数据 -> %s（%d 行）" % (a.out, len(rows)))

    print("\n时间窗    位移累积(%宽) 缩放累积 旋转累积 硬切分 内点率 匹配数")
    bin_n = max(1, int(round(0.5 * a.fps)))
    for s in range(0, len(rows), bin_n):
        ch = rows[s:s + bin_n]
        print("%5.1f–%-5.1f %12.2f %10.2f %8.1f %6.3f %6.2f %6d"
              % (ch[0]["t"], ch[-1]["t"] + 1.0 / a.fps,
                 sum(r["dx_frac"] for r in ch) * 100,
                 sum(abs(np.log(max(r["sc"], 1e-6))) for r in ch) * 100,
                 sum(abs(r["rot"]) for r in ch),
                 max(r["hist_l1"] for r in ch),
                 float(np.mean([r["inl"] for r in ch])),
                 int(np.mean([r["match"] for r in ch]))))

    total_dur = min(secs, n_total / fps)
    segs, cuts = build_segments(rows, fps, total_dur, a.thr, a.min_sec)
    table = {"source": str(Path(a.video).resolve()), "fps": round(fps, 3),
             "total_dur": round(total_dur, 3), "thr_hist_l1": a.thr,
             "cuts": [round(c, 3) for c in cuts], "segments": segs}
    Path(a.table).write_text(json.dumps(table, ensure_ascii=False, indent=1),
                             encoding="utf-8")
    print("\n段表 %s   切点 %s" % (a.table, [round(c, 2) for c in cuts]))
    print("  id     起     止   时长   帧    位移%/s      状态")
    for s in segs:
        print("  %-4s %6.2f %6.2f %6.2f %5d %9.2f  %s"
              % (s["id"], s["start"], s["end"], s["dur"], s["frames"],
                 s["dx_pct_per_s"], s["move"]))
    short = [s["id"] for s in segs if s["dur"] < a.warn_under]
    if short:
        print("  ! %s 短于 %.1fs：按通道最短档生成后再裁回（--warn-under 可调）"
              % (",".join(short), a.warn_under))


# ============================== ② 抽帧 ==============================
def cmd_keys(a):
    table_path, table = load_table(a.table)
    src = table_source(table, table_path, a.source)
    info = probe_video(src)
    fps, n, w, h = info["fps"], info["frames"], info["width"], info["height"]
    outdir = Path(a.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    cap = vcap(src)

    items = []
    for seg in table["segments"]:
        sid = seg["id"]
        f_first = max(0, int(round(float(seg["start"]) * fps)) + a.pad)
        f_last = min(n - 1, int(round(float(seg["end"]) * fps)) - 1 - a.pad)
        if f_last <= f_first:
            print("[%s] 段太短，跳过（%d→%d 帧）" % (sid, f_first, f_last))
            continue
        rec = {"id": sid, "fps": round(fps, 2), "size": "%dx%d" % (w, h)}
        for tag, fno in (("first", f_first), ("last", f_last)):
            cap.set(cv2.CAP_PROP_POS_FRAMES, fno)
            ok, frame = cap.read()
            if not ok:
                print("[%s] 取 %s 帧失败" % (sid, tag))
                continue
            p = outdir / ("%s-%s-f%d.png" % (sid, tag, fno))
            imwrite(p, frame)
            rec[tag] = {"frame": fno, "t": round(fno / fps, 3), "file": p.name}
        rec["dur"] = round((f_last - f_first) / fps, 3)
        items.append(rec)
        print("[%s] %.2f–%.2fs  首 f%d 尾 f%d  时长 %.2fs"
              % (sid, rec["first"]["t"], rec.get("last", {}).get("t", -1),
                 rec["first"]["frame"], rec.get("last", {}).get("frame", -1), rec["dur"]))
    cap.release()
    (outdir / "keys.json").write_text(
        json.dumps({"source": str(src), "items": items}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print("写出 %d 段首尾帧 -> %s" % (len(items), outdir))


# ============================== ③ 度量 ==============================
def ncc(a, b, size=512):
    ia = cv2.cvtColor(cv2.resize(a, (size, size)), cv2.COLOR_BGR2GRAY).astype(np.float32)
    ib = cv2.cvtColor(cv2.resize(b, (size, size)), cv2.COLOR_BGR2GRAY).astype(np.float32)
    ia -= ia.mean()
    ib -= ib.mean()
    den = float(np.sqrt((ia * ia).sum() * (ib * ib).sum()))
    return 0.0 if den == 0 else float((ia * ib).sum() / den)


def hist_corr(a, b):
    ha = cv2.calcHist([cv2.cvtColor(a, cv2.COLOR_BGR2HSV)], [0, 1], None,
                      [18, 16], [0, 180, 0, 256])
    hb = cv2.calcHist([cv2.cvtColor(b, cv2.COLOR_BGR2HSV)], [0, 1], None,
                      [18, 16], [0, 180, 0, 256])
    cv2.normalize(ha, ha)
    cv2.normalize(hb, hb)
    return float(cv2.compareHist(ha, hb, cv2.HISTCMP_CORREL))


def zone_diff(f0, fn, grid=3):
    d = np.abs(fn.astype(np.int16) - f0.astype(np.int16)).max(axis=2)
    h, w = d.shape
    cells = [[round(float(d[r * h // grid:(r + 1) * h // grid,
                             c * w // grid:(c + 1) * w // grid].mean()), 2)
              for c in range(grid)] for r in range(grid)]
    return cells, round(float(d.mean()), 2), d


def measure_one(path, ref_img=None, diff_out=None):
    cap = vcap(path)
    if not cap.isOpened():
        sys.exit("打不开视频：%s" % path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    fs = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        fs.append(f)
    cap.release()
    if not fs:
        sys.exit("空视频：%s" % path)

    f0, fn = fs[0], fs[-1]
    h, w = f0.shape[:2]
    m = {"video": str(path), "frames": len(fs), "size": "%dx%d" % (w, h),
         "dur": round(len(fs) / fps, 3)}
    base = f0
    if ref_img is not None:
        ref = imread(ref_img)
        if ref is None:
            sys.exit("读不到参照帧：%s" % ref_img)
        ref = cv2.resize(ref, (w, h), interpolation=cv2.INTER_AREA)
        m["ref"] = str(ref_img)
        m["ncc_f0_ref"] = round(ncc(f0, ref), 4)
        m["ncc_fn_ref"] = round(ncc(fn, ref), 4)
        m["anchor_pass"] = m["ncc_f0_ref"] >= NCC_ANCHOR
        base = ref

    cells, all_d, dmap = zone_diff(f0, fn)
    m["ncc_f0_fn"] = round(ncc(f0, fn), 4)
    m["diff_all"] = all_d
    m["diff_grid"] = cells
    m["diff_left"] = round(float(dmap[:, :w // 2].mean()), 2)
    m["diff_right"] = round(float(dmap[:, w // 2:].mean()), 2)
    m["diff_center"] = round(float(dmap[int(h * 0.2):int(h * 0.8),
                                       int(w * 0.3):int(w * 0.7)].mean()), 2)
    hc = [hist_corr(base, f) for f in fs[::max(1, len(fs) // 12)]]
    m["hist_corr_mean"] = round(float(np.mean(hc)), 4)
    m["hist_corr_min"] = round(float(np.min(hc)), 4)
    m["style_pass"] = m["hist_corr_min"] >= HIST_CORR_OK
    m["diff_series"] = [round(float(np.abs(f.astype(np.int16)
                                           - f0.astype(np.int16)).max(axis=2).mean()), 2)
                        for f in fs[::max(1, len(fs) // 24)]]
    if diff_out:
        cmap = cv2.applyColorMap(cv2.convertScaleAbs(dmap, alpha=3.0), cv2.COLORMAP_JET)
        imwrite(diff_out, cv2.addWeighted(fn, 0.55, cmap, 0.45, 0))
        m["diff_png"] = str(diff_out)
    return m


def cmd_measure(a):
    out = []
    for v in a.video:
        ref = Path(a.ref) if a.ref else None
        if ref is None and a.refdir:
            cands = sorted(Path(a.refdir).glob("%s-first-*.png" % Path(v).stem))
            ref = cands[0] if cands else None
            if ref is None:
                print("[%s] 在 %s 没找到 %s-first-*.png，跳过锚指标"
                      % (Path(v).stem, a.refdir, Path(v).stem))
        diff = a.diff if (a.diff and len(a.video) == 1) else None
        m = measure_one(v, ref, diff)
        out.append(m)
        print("\n=== %s ===" % Path(v).name)
        line = "帧%d %.2fs %s" % (m["frames"], m["dur"], m["size"])
        if "ncc_f0_ref" in m:
            line += " | 锚 f0 %.4f %s  fn %.4f（仅参考）" % (
                m["ncc_f0_ref"], "PASS" if m["anchor_pass"] else "FAIL", m["ncc_fn_ref"])
        print(line)
        print("分区差（末帧 vs 首帧）  全幅 %.2f  左 %.2f  右 %.2f  中央 %.2f"
              % (m["diff_all"], m["diff_left"], m["diff_right"], m["diff_center"]))
        for row in m["diff_grid"]:
            print("   " + "".join("%8.2f" % c for c in row))
        print("片内直方图相关  均值 %.3f  最低 %.3f %s"
              % (m["hist_corr_mean"], m["hist_corr_min"],
                 "" if m["style_pass"] else "<- 漂移，看首帧与卡"))
    if a.json:
        Path(a.json).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\n写出 %s" % a.json)


# ============================== ④ 拼回 ==============================
def vchain(width, height, fps, dur, font, text):
    """两路宽高必须写死：按比例缩放会差出 1px，hstack 直接失败。"""
    s = ("scale=%d:%d,setsar=1,fps=%s,trim=duration=%.3f,setpts=PTS-STARTPTS"
         % (width, height, fps, dur))
    if font:
        s += (",drawtext=fontfile=%s:text='%s':x=12:y=10:fontsize=20:"
              "fontcolor=white:box=1:boxcolor=black@0.45" % (font, text))
    return s


def cmd_assemble(a):
    ffmpeg = find_ffmpeg(a.ffmpeg)
    table_path, table = load_table(a.table)
    indir, outdir = Path(a.indir), Path(a.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    done, concat_lines = [], []
    for seg in table["segments"]:
        sid = seg["id"]
        dur = float(seg["end"]) - float(seg["start"])
        src = indir / ("%s.mp4" % sid)
        if not src.exists():
            print("[%s] 缺生成片，跳过" % sid)
            continue
        dst = outdir / ("%s.mp4" % sid)
        run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", src.resolve(),
             "-t", "%.3f" % dur, "-c:v", "libx264", "-crf", "16", "-preset", "medium",
             "-pix_fmt", "yuv420p", "-an", dst.resolve()])
        info = probe_video(dst)
        done.append({"id": sid, "trim_to": round(dur, 3), "frames": info["frames"],
                     "dur": round(info["frames"] / info["fps"], 3),
                     "size": "%dx%d" % (info["width"], info["height"]),
                     "src_frames": probe_video(src)["frames"]})
        concat_lines.append("file '%s'" % dst.resolve().as_posix())
        print("[%s] 裁到 %.2fs -> %d 帧 %.2fs" % (sid, dur, info["frames"],
                                                 info["frames"] / info["fps"]))

    if not concat_lines:
        sys.exit("没有可拼的段（out/<段id>.mp4 一个都没找到）")
    listfile = outdir / "concat.txt"
    listfile.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")
    allmp4 = outdir / "all.mp4"
    run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", listfile.resolve(), "-c:v", "libx264", "-crf", "16", "-preset", "medium",
         "-pix_fmt", "yuv420p", "-an", allmp4.resolve()])
    info = probe_video(allmp4)
    print("[all] %d 帧 %.3fs %dx%d" % (info["frames"], info["frames"] / info["fps"],
                                      info["width"], info["height"]))

    if a.compare:
        cmp_src = Path(a.compare).resolve()
        total = sum(d["dur"] for d in done)
        # 盘符冒号要转两层：filtergraph 层 + 选项层，否则 fontfile 被截成 "F"
        font = Path(a.font).resolve().as_posix().replace(":", "\\\\:") if a.font else None
        flt = ("[0:v]%s[v0];[1:v]%s[v1];[v0][v1]hstack=inputs=2[v]"
               % (vchain(a.width, a.height, info["fps"], total, font, "源片"),
                  vchain(a.width, a.height, info["fps"], total, font, "重绘")))
        sbs = outdir / "sbs.mp4"
        run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", cmp_src,
             "-i", allmp4.resolve(), "-filter_complex", flt, "-map", "[v]", "-map", "0:a?",
             "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
             "-c:a", "copy", "-t", "%.3f" % total, sbs.resolve()])
        print("[sbs] -> %s" % sbs)

    if a.strip:
        cap = vcap(allmp4)
        fps, n = info["fps"], info["frames"]
        cols, rows_, tw, th = 5, 4, 320, 180
        canvas = np.full((rows_ * (th + 16), cols * tw, 3), 18, dtype="uint8")
        for i in range(cols * rows_):
            t = i * (n / fps) / (cols * rows_)
            cap.set(cv2.CAP_PROP_POS_FRAMES, min(int(t * fps), n - 1))
            ok, f = cap.read()
            if not ok:
                break
            y, x = (i // cols) * (th + 16) + 16, (i % cols) * tw
            canvas[y:y + th, x:x + tw] = cv2.resize(f, (tw, th))
            cv2.putText(canvas, "%.1fs" % t, (x + 4, y - 4), cv2.FONT_HERSHEY_SIMPLEX,
                        0.42, (120, 220, 220), 1, cv2.LINE_AA)
        cap.release()
        imwrite(outdir / "strip.png", canvas)
        print("[strip] -> %s" % (outdir / "strip.png"))

    (outdir / "assemble.json").write_text(
        json.dumps({"segments": done, "all": str(allmp4)}, ensure_ascii=False, indent=2),
        encoding="utf-8")


# ============================== 入口 ==============================
def main():
    ap = argparse.ArgumentParser(description="分镜重绘链单文件版")
    ap.add_argument("--ffmpeg", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="→ src/<vid>/src.mp4 + meta.json")
    f.add_argument("source")
    f.add_argument("--work", required=True)
    f.add_argument("--max-secs", type=float, default=120.0)
    f.add_argument("--quality", type=int, default=720)
    f.add_argument("--ytdlp", default=None)
    f.set_defaults(func=cmd_fetch)

    s = sub.add_parser("scan", help="→ seg.csv + segments.json")
    s.add_argument("video")
    s.add_argument("--secs", type=float, default=0.0, help="0=全片")
    s.add_argument("--fps", type=float, default=10.0, help="采样率，默认 10")
    s.add_argument("--thr", type=float, default=HIST_CUT, help="硬切阈值，默认 0.30")
    s.add_argument("--min-sec", type=float, default=1.5, help="短于此且在切点处的碎段并入前段，默认 1.5")
    s.add_argument("--warn-under", type=float, default=5.0, help="低于此长度给出提示，默认 5")
    s.add_argument("--out", default="seg.csv")
    s.add_argument("--table", default="segments.json")
    s.set_defaults(func=cmd_scan)

    k = sub.add_parser("keys", help="→ keys/<段>-first|last-f<n>.png + keys.json")
    k.add_argument("--table", required=True)
    k.add_argument("--outdir", default="keys")
    k.add_argument("--pad", type=int, default=0, help="首尾各内收帧数，带转场时用 1–2")
    k.add_argument("--source", default=None, help="覆盖段表里的 source")
    k.set_defaults(func=cmd_keys)

    m = sub.add_parser("measure", help="→ metrics.json + 差异热力图")
    m.add_argument("--video", action="append", required=True)
    m.add_argument("--ref", default=None, help="单条用；多段请用 --refdir")
    m.add_argument("--refdir", default=None, help="按段名前缀找 keys/<段>-first-*.png")
    m.add_argument("--diff", default=None)
    m.add_argument("--json", default=None)
    m.set_defaults(func=cmd_measure)

    t = sub.add_parser("assemble", help="→ trim/<段>.mp4、all.mp4、sbs.mp4、strip.png")
    t.add_argument("--table", required=True)
    t.add_argument("--indir", default="out")
    t.add_argument("--outdir", default="trim")
    t.add_argument("--compare", default=None)
    t.add_argument("--font", default=None)
    t.add_argument("--width", type=int, default=640)
    t.add_argument("--height", type=int, default=360)
    t.add_argument("--strip", action="store_true")
    t.set_defaults(func=cmd_assemble)

    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
