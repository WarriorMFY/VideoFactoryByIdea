"""ffmpeg 媒体层：归化、拼接、抽帧、精确裁切、图片尺寸与接缝诊断。

画布统一 768×416 / 30fps：与首尾帧视频通道（flf）固定输出一致；
关键帧/素材帧入库前 cover 对齐到视频通道画幅准绳，保证参考图规格不变形。
"""
import re
import struct
import subprocess
import sys
import uuid
from pathlib import Path

from . import config as C
from .store import Store


def ff(args, timeout=900):
    p = subprocess.run([sys.executable, str(C.FFMPEG_PY), *args], capture_output=True, timeout=timeout)
    if p.returncode != 0:
        err = p.stderr.decode("utf-8", "replace")[-900:]
        raise RuntimeError(f"ffmpeg 失败: {err}")


def clip_duration(path):
    """解析视频时长（秒），失败返回 None。"""
    p = subprocess.run([sys.executable, str(C.FFMPEG_PY), "-i", str(path)],
                       capture_output=True, timeout=120)
    m = re.search(rb"Duration:\s*(\d+):(\d+):([\d.]+)", p.stderr)
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def normalize_clip(src, dst):
    w, h = C.CANVAS
    ff(("-y", "-i", str(src),
        "-vf", f"scale={w}:{h}:flags=lanczos,fps=30,setsar=1,format=yuv420p",
        "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "18", str(dst)))


def node_clips(node):
    """启用关键帧的素材视频集合（占位编排唯一来源）。"""
    kf = Store.active_keyframe(node)
    return (kf or {}).get("clips") or []


def placed_clips(node):
    """素材视频占位视图：已定义 [start,end] 的段，按 start 排序。"""
    return sorted(
        (c for c in node_clips(node)
         if c.get("start") is not None and c.get("end") is not None),
        key=lambda c: float(c["start"]),
    )


def placement_gaps(node, tol=0.05):
    """[0,T] 内未被占位覆盖的区间 [(s, e)]（合成前严格校验用）。"""
    T = float(node["duration"])
    gaps, prev = [], 0.0
    for c in placed_clips(node):
        s, e = float(c["start"]), float(c["end"])
        if s > prev + tol:
            gaps.append((round(prev, 2), round(s, 2)))
        prev = max(prev, e)
    if T > prev + tol:
        gaps.append((round(prev, 2), round(T, 2)))
    return gaps


def normalize_sequence(node, prefix):
    """按占位编排渲染节点序列 [0,T]：占位段裁到 [start,end]，缺口黑场填充（预览宽容；合成前另有严格校验）。"""
    placed = placed_clips(node)
    if not placed:
        raise RuntimeError(f"节点「{node['name']}」尚无素材视频占位：先在素材视频集合中定义 [start,end]")
    T = float(node["duration"])
    tag = uuid.uuid4().hex[:6]
    normed = []
    for c in placed:
        src = C.DATA / c["file"]
        dst = C.TMP / f"norm-{node['id']}-{Path(c['file']).stem}-{tag}.mp4"
        normalize_clip(src, dst)
        normed.append(dst)
    w, h = C.CANVAS
    inputs, parts, labels, idx = [], [], [], 0
    prev = 0.0

    def add_black(dur):
        nonlocal idx
        inputs.extend(["-f", "lavfi", "-i", f"color=c=black:s={w}x{h}:r=30:d={dur:.3f}"])
        parts.append(f"[{idx}:v]setpts=PTS-STARTPTS[g{idx}]")
        labels.append(f"[g{idx}]")
        idx += 1

    for c, f in zip(placed, normed):
        s, e = float(c["start"]), float(c["end"])
        if s > prev + 1e-3:
            add_black(s - prev)
        inputs.extend(["-i", str(f)])
        parts.append(f"[{idx}:v]trim=0:{(e - s):.3f},setpts=PTS-STARTPTS[c{idx}]")
        labels.append(f"[c{idx}]")
        idx += 1
        prev = e
    if T > prev + 1e-3:
        add_black(T - prev)
    out = C.TMP / f"{prefix}-{node['id']}-{tag}.mp4"
    graph = ";".join(parts) + ";" + "".join(labels) + f"concat=n={idx}:v=1:a=0[v]"
    ff(("-y", *inputs, "-filter_complex", graph, "-map", "[v]",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-an", str(out)), timeout=1800)
    return out


def node_sequence_cached(node):
    """节点完整序列（启用关键帧的占位编排，黑场填缺口）带缓存：占位/启用关键帧未变直接复用；缓存于 output/。"""
    placed = placed_clips(node)
    if not placed:
        raise RuntimeError(f"节点「{node['name']}」尚无素材视频占位：先在素材视频集合中定义 [start,end]")
    kid = (Store.active_keyframe(node) or {}).get("id") or "-"
    sig = kid + "|" + "|".join(
        f"{c.get('taskId') or Path(c['file']).stem}:{float(c['start']):.2f}-{float(c['end']):.2f}"
        for c in placed)
    key = uuid.uuid5(uuid.NAMESPACE_DNS, node["id"] + "|" + sig).hex[:10]
    out = C.OUT / f"node-{node['id']}-{key}.mp4"
    if out.exists():
        return out
    for old in C.OUT.glob(f"node-{node['id']}-*.mp4"):  # 只留当前版本
        try:
            old.unlink()
        except OSError:
            pass
    seq = normalize_sequence(node, "self")
    out.write_bytes(seq.read_bytes())
    return out


def extract_frame(video, t, out_abs):
    ff(("-y", "-ss", f"{max(0.0, t):.3f}", "-i", str(video), "-frames:v", "1", str(out_abs)))
    return out_abs


def extract_thumb(video, t, out_abs, width=384):
    ff(("-y", "-ss", f"{max(0.0, t):.3f}", "-i", str(video), "-frames:v", "1",
        "-vf", f"scale={width}:-2", str(out_abs)))
    return out_abs


def extract_node_frames(node, step):
    """从节点真实成片抽素材帧（384 宽缩略），带缓存。"""
    T = float(node["duration"])
    n = max(1, int(T / step))
    times = [round(min(i * step, T - 0.05), 2) for i in range(n + 1)]
    kid = (Store.active_keyframe(node) or {}).get("id") or "-"
    fdir = C.CLIPS / node["id"] / "frames"
    fdir.mkdir(parents=True, exist_ok=True)
    missing = [t for t in times if not (fdir / f"f-{kid}-{t:.1f}.png").exists()]
    if missing:
        seq = normalize_sequence(node, "self")
        for t in missing:
            extract_thumb(seq, t, fdir / f"f-{kid}-{t:.1f}.png")
    return [{"t": t, "file": f"clips/{node['id']}/frames/f-{kid}-{t:.1f}.png"} for t in times]


def trim_exact(src, dst, start, end):
    """精确裁到 [start,end) 并重编码（时长唯一权威路径，不静默定格补齐）。"""
    ff(("-y", "-i", str(src),
        "-vf", f"trim=start={start:.3f}:end={end:.3f},setpts=PTS-STARTPTS",
        "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p", str(dst)))


def image_size(path):
    """读图片宽高（PNG/JPEG/WebP，纯 stdlib），解析失败返回 None。"""
    try:
        with open(path, "rb") as f:
            head = f.read(32)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                w, h = struct.unpack(">II", head[16:24])
                return w, h
            if head[:2] == b"\xff\xd8":  # JPEG：扫 SOF 段
                f.seek(2)
                while True:
                    b = f.read(1)
                    while b and b != b"\xff":
                        b = f.read(1)
                    marker = f.read(1)
                    while marker == b"\xff":
                        marker = f.read(1)
                    if not marker:
                        return None
                    m = marker[0]
                    if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                        f.read(2)  # 段长
                        f.read(1)  # 精度
                        h, w = struct.unpack(">HH", f.read(4))
                        return w, h
                    if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
                        continue
                    ln = struct.unpack(">H", f.read(2))[0]
                    f.seek(ln - 2, 1)
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                fourcc = head[12:16]
                if fourcc == b"VP8 ":
                    w, h = struct.unpack("<HH", head[26:30])
                    return w & 0x3FFF, h & 0x3FFF
                if fourcc == b"VP8L":
                    bits = int.from_bytes(head[21:25], "little")
                    return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
                if fourcc == b"VP8X":
                    w = int.from_bytes(head[24:27], "little") + 1
                    h = int.from_bytes(head[27:30], "little") + 1
                    return w, h
    except (OSError, struct.error):
        pass
    return None


def aspect_ok(w, h, aspect):
    """帧宽高比与比例准绳是否一致；auto/空/非法值不约束。容差 8%（768×416 是 16:9 的舍入）。"""
    try:
        a, b = (aspect or "").split(":")
        target = float(a) / float(b)
    except (ValueError, ZeroDivisionError, AttributeError):
        return True
    if not w or not h or not target:
        return True
    return abs((w / h) - target) / target <= 0.08


def size_ok(w, h, resolution):
    """帧分辨率与分辨率准绳硬匹配（如「768×416（固定）」）；无解析值时放行。"""
    m = re.search(r"(\d+)\s*[×x]\s*(\d+)", str(resolution or ""))
    if not m:
        return True
    return (w, h) == (int(m.group(1)), int(m.group(2)))


def conform_to_spec(src_abs, resolution):
    """生成图落树前 cover 对齐到视频通道画幅准绳（flf 分辨率）；准绳未配置/已达标时不处理。
    素材帧/关键帧必须与视频通道固定输出同规格，否则会被视频运行的画幅校验拒绝。"""
    m = re.search(r"(\d+)\s*[×x]\s*(\d+)", str(resolution or ""))
    if not m:
        return src_abs
    w, h = int(m.group(1)), int(m.group(2))
    if image_size(src_abs) == (w, h):
        return src_abs
    tmp = C.TMP / f"conform-{uuid.uuid4().hex[:6]}.png"
    ff(("-y", "-i", str(src_abs), "-vf",
        f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
        "-frames:v", "1", str(tmp)))
    Path(src_abs).unlink(missing_ok=True)
    tmp.replace(src_abs)
    return src_abs


def seam_diag(video_rel, times, win=0.5):
    """接缝诊断：64×36 灰度帧间差（纯 python）；times 为成片绝对时刻。"""
    w, h = 64, 36
    p = subprocess.run(
        [sys.executable, str(C.FFMPEG_PY), "-i", str(C.DATA / video_rel),
         "-vf", f"scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
        capture_output=True, timeout=600)
    buf = p.stdout
    fsz = w * h
    n = len(buf) // fsz
    diffs = []
    for i in range(1, n):
        a = buf[(i - 1) * fsz: i * fsz]
        b = buf[i * fsz: (i + 1) * fsz]
        s = 0
        for x, y in zip(a, b):
            s += abs(x - y)
        diffs.append(s / fsz)
    out = {"frames": n, "fps": 30, "mean": round(sum(diffs) / max(1, len(diffs)), 3), "seams": []}
    for t in times:
        i = int(t * 30)
        lo, hi = max(1, i - int(win * 30)), min(n - 1, i + int(win * 30))
        if lo < hi:
            seg = diffs[lo - 1: hi - 1]
            out["seams"].append({"t": t, "max": round(max(seg), 3),
                                 "mean": round(sum(seg) / len(seg), 3)})
    return out
