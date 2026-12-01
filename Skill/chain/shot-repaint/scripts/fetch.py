# -*- coding: utf-8 -*-
"""取源：链接或本地片 → src/<vid>/src.mp4 + meta.json

用法:
  python scripts/fetch.py <url|path> --work <dir> [--max-secs 120] [--quality 720]

输入三种：分享页/短链（走 yt-dlp）、http 直链（标准库）、本地文件（复制）。
输出统一为 H.264 mp4，超长按 --max-secs 截前段，原始时长记进 meta.json。

依赖: Tool/_deps/yt-dlp.exe、Tool/_deps/imageio_ffmpeg 的 ffmpeg。
判据与边界见 ../stages/00-fetch/SKILL.md。
"""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[4]
YTDLP = ROOT / "Tool" / "_deps" / "yt-dlp.exe"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".flv", ".m4v"}


def find_ffmpeg() -> Path:
    bins = ROOT / "Tool" / "_deps" / "imageio_ffmpeg" / "binaries"
    exes = sorted(bins.glob("ffmpeg-*.exe"))
    if not exes:
        raise SystemExit("未找到 ffmpeg，请先运行 python Tool/setup_deps.py")
    return exes[0]


FFMPEG = find_ffmpeg()


def probe(path: Path) -> dict:
    """ffmpeg -i 的 stderr 解析出 fps/尺寸/时长（本机无 ffprobe）。"""
    out = subprocess.run([str(FFMPEG), "-hide_banner", "-i", str(path)],
                         capture_output=True, text=True, encoding="utf-8",
                         errors="replace").stderr
    info = {}
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.?\d*)", out)
    if m:
        info["duration_s"] = round(int(m.group(1)) * 3600 + int(m.group(2)) * 60
                                   + float(m.group(3)), 3)
    m = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})", out)
    if m:
        info["width"], info["height"] = int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d+(?:\.\d+)?)\s*fps", out)
    if m:
        info["fps"] = float(m.group(1))
    return info


def vid_of(source: str) -> str:
    """链接取最后一段、路径取文件名，SHA1 前 8 位。"""
    tail = urllib.parse.urlparse(source).path.rstrip("/").split("/")[-1] or source
    return hashlib.sha1(tail.encode("utf-8")).hexdigest()[:8]


def canonical_id(source: str):
    """页面类先问 yt-dlp 要规范 id，短链与长链才能落到同一个目录。"""
    if not YTDLP.exists():
        return None
    r = subprocess.run([str(YTDLP), "--get-id", "--no-playlist", "--no-warnings",
                        source], capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    lines = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
    if r.returncode == 0 and lines:
        return lines[-1]
    return None


def kind_of(source: str) -> str:
    if Path(source).expanduser().is_file():
        return "file"
    if re.match(r"^https?://", source):
        suffix = Path(urllib.parse.urlparse(source).path).suffix.lower()
        return "direct" if suffix in VIDEO_EXT else "page"
    raise SystemExit(f"既不是本地文件，也不是 http(s) 链接：{source}")


def get_page(source: str, dest: Path, quality: int) -> None:
    """分享页/短链：交给 yt-dlp，让它选 ≤quality 的最优视频流 + 音频流并合并。"""
    if not YTDLP.exists():
        raise SystemExit("未找到 Tool/_deps/yt-dlp.exe（PyPI 版对 B 站失效，需独立 exe）")
    fmt = (f"bv*[height<={quality}][vcodec^=avc1]+ba/"
           f"bv*[height<={quality}]+ba/b[height<={quality}]/b")
    cmd = [str(YTDLP), "-f", fmt, "--merge-output-format", "mp4",
           "--ffmpeg-location", str(FFMPEG), "--no-playlist", "--no-warnings",
           "--force-overwrites", "-N", "4", "-o", str(dest.with_suffix(".raw.%(ext)s")),
           source]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    if r.returncode != 0:
        raise SystemExit("yt-dlp 失败：\n" + (r.stderr or r.stdout)[-1200:])
    merged = sorted(dest.parent.glob("*.raw.mp4"))
    if not merged:
        raise SystemExit("yt-dlp 未产出 mp4，请检查格式选择")
    shutil.move(str(merged[0]), dest)
    for leftover in dest.parent.glob("*.raw.*"):
        leftover.unlink(missing_ok=True)


def get_direct(source: str, dest: Path) -> None:
    req = urllib.request.Request(source, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as f:
        shutil.copyfileobj(resp, f, 1 << 20)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("--work", required=True, help="循环目录，产物落 <work>/src/<vid>/")
    ap.add_argument("--max-secs", type=float, default=120.0)
    ap.add_argument("--quality", type=int, default=720, help="分辨率上限，默认 720")
    a = ap.parse_args()

    kind = kind_of(a.source)
    vid = vid_of(a.source)
    if kind == "page":
        cid = canonical_id(a.source)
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
        get_page(a.source, dest, a.quality)

    raw = probe(dest)
    truncated = None
    if raw.get("duration_s", 0) > a.max_secs:
        tmp = outdir / "src.trim.mp4"
        subprocess.run([str(FFMPEG), "-v", "error", "-ss", "0", "-t", str(a.max_secs),
                        "-i", str(dest), "-c", "copy", "-avoid_negative_ts", "1",
                        str(tmp), "-y"], check=True)
        truncated = raw["duration_s"]
        shutil.move(str(tmp), dest)

    final = probe(dest)
    meta = {
        "source": a.source, "kind": kind, "vid": vid,
        "out": str(dest), "bytes": dest.stat().st_size,
        "duration_s": final.get("duration_s"), "fps": final.get("fps"),
        "width": final.get("width"), "height": final.get("height"),
        "truncated_from_s": truncated, "max_secs": a.max_secs,
        "quality_cap": a.quality, "elapsed_s": round(time.time() - t0, 1),
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    (outdir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{vid}  {final.get('width')}x{final.get('height')}  "
          f"{final.get('duration_s')}s  {meta['bytes'] / 1e6:.1f}MB  {kind}")
    if truncated:
        print(f"  原始 {truncated}s，已截到 {a.max_secs}s（meta.truncated_from_s）")
    print(f"-> {dest}")


if __name__ == "__main__":
    main()
