"""ffmpeg 媒体层：归化、拼接、抽帧、精确裁切、图片尺寸与接缝诊断。

画布统一 768×416 / 30fps：与首尾帧视频通道（flf）固定输出一致；
关键帧/素材帧入库前 cover 对齐到视频通道画幅准绳，保证参考图规格不变形。
"""
import re
import shutil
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


def video_spec(path):
    """读视频流规格（编码/像素格式/宽高/SAR/帧率），供拼接前同规格校验；解析失败返回 None。"""
    p = subprocess.run([sys.executable, str(C.FFMPEG_PY), "-i", str(path)],
                       capture_output=True, timeout=120)
    s = p.stderr.decode("utf-8", "replace")
    m = re.search(r"Video:\s*([\w-]+).*?,\s*([a-z0-9]+)(?:\([^)]*\))?,\s*(\d{2,5})x(\d{2,5})", s)
    if not m:
        return None
    fps = re.search(r"([\d.]+)\s*tbr", s) or re.search(r"([\d.]+)\s*fps", s)
    sar = re.search(r"\[SAR (\d+):(\d+)", s)
    return {"codec": m.group(1), "pix": m.group(2),
            "w": int(m.group(3)), "h": int(m.group(4)),
            "fps": round(float(fps.group(1)), 3) if fps else None,
            "sar": f"{sar.group(1)}:{sar.group(2)}" if sar else "1:1"}


def spec_key(sp):
    """拼接兼容性键：宽高 + 帧率 + 像素格式 + SAR（concat 滤镜的硬条件）。"""
    return (sp["w"], sp["h"], sp["fps"], sp["pix"], sp["sar"]) if sp else None


def spec_text(sp):
    if not sp:
        return "无法解析"
    return f"{sp['w']}×{sp['h']} / {sp['fps']}fps / {sp['pix']} / SAR {sp['sar']}"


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


def sequence_edit(node, prefix):
    """按占位编排做「裁剪 + 顺序拼接」（剪辑导出）：只 trim/setpts/concat，**不缩放、不变帧率、不加任何滤镜**。
    段间规格不一致直接报错（不静默归一）；缺口填黑场（黑场规格跟随首段，仅预览会出现，合成前已拒绝缺口）。"""
    placed = placed_clips(node)
    if not placed:
        raise RuntimeError(f"节点「{node['name']}」尚无素材视频占位：先在素材视频集合中定义 [start,end]")
    T = float(node["duration"])
    tag = uuid.uuid4().hex[:6]
    specs = [video_spec(C.DATA / c["file"]) for c in placed]
    base = specs[0]
    if not base:
        raise RuntimeError(f"节点「{node['name']}」首段视频规格解析失败：{placed[0]['file']}")
    for i, sp in enumerate(specs[1:], start=2):
        if spec_key(sp) != spec_key(base):
            raise RuntimeError(
                f"节点「{node['name']}」第 {i} 段规格与首段不一致"
                f"（{spec_text(sp)} vs {spec_text(base)}）：只做拼接剪辑，不缩放/不变帧率/不做后期")
    w, h = base["w"], base["h"]
    rate = base["fps"] or 30
    inputs, parts, labels, idx = [], [], [], 0
    prev = 0.0

    def add_black(dur):
        nonlocal idx
        inputs.extend(["-f", "lavfi", "-i",
                       f"color=c=black:s={w}x{h}:r={rate}:d={dur:.3f},format={base['pix']},setsar={base['sar']}"])
        parts.append(f"[{idx}:v]setpts=PTS-STARTPTS[g{idx}]")
        labels.append(f"[g{idx}]")
        idx += 1

    for c in placed:
        s, e = float(c["start"]), float(c["end"])
        if s > prev + 1e-3:
            add_black(s - prev)
        inputs.extend(["-i", str(C.DATA / c["file"])])
        parts.append(f"[{idx}:v]trim=start=0:end={(e - s):.3f},setpts=PTS-STARTPTS[c{idx}]")
        labels.append(f"[c{idx}]")
        idx += 1
        prev = e
    if T > prev + 1e-3:
        add_black(T - prev)
    out = C.TMP / f"{prefix}-{node['id']}-{tag}.mp4"
    graph = ";".join(parts) + ";" + "".join(labels) + f"concat=n={idx}:v=1:a=0[v]"
    ff(("-y", *inputs, "-filter_complex", graph, "-map", "[v]",
        "-t", f"{T:.3f}",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", base["pix"], "-an", str(out)), timeout=7200)
    return out


def audio_edit(node, T=None):
    """按占位编排做音轨「裁剪 + 顺序拼接」：只 atrim/concat，缺口补静音；不调音量、不加任何效果。
    返回临时音频路径；无已占位音轨时返回 None。"""
    kf = Store.active_keyframe(node)
    audios = [a for a in (kf or {}).get("audios") or []
              if a.get("start") is not None and a.get("end") is not None]
    if not audios:
        return None
    audios.sort(key=lambda a: float(a["start"]))
    T = float(T or node["duration"])
    rate, layout = 44100, "stereo"
    inputs, parts, labels, idx = [], [], [], 0
    prev = 0.0

    def silence(dur, tag):
        nonlocal idx
        inputs.extend(["-f", "lavfi", "-i", f"anullsrc=r={rate}:cl={layout}:d={dur:.3f}"])
        parts.append(f"[{idx}:a]aformat=sample_rates={rate}:channel_layouts={layout}[{tag}]")
        labels.append(f"[{tag}]")
        idx += 1

    for a in audios:
        s, e = float(a["start"]), float(a["end"])
        if s > prev + 1e-3:
            silence(s - prev, f"g{idx}")
        inputs.extend(["-i", str(C.DATA / a["file"])])
        parts.append(f"[{idx}:a]atrim=0:{(e - s):.3f},asetpts=PTS-STARTPTS,"
                     f"aformat=sample_rates={rate}:channel_layouts={layout}[a{idx}]")
        labels.append(f"[a{idx}]")
        idx += 1
        prev = e
    if T > prev + 1e-3:
        silence(T - prev, f"g{idx}")
    out = C.TMP / f"mix-{node['id']}-{uuid.uuid4().hex[:6]}.m4a"
    graph = ";".join(parts) + ";" + "".join(labels) + f"concat=n={idx}:v=0:a=1[outa]"
    ff(("-y", *inputs, "-filter_complex", graph, "-map", "[outa]",
        "-t", f"{T:.3f}", "-c:a", "aac", "-b:a", "192k", str(out)), timeout=7200)
    return out


def mux_audio(video_path, audio_path, dst, T=None):
    """混流：视频流原样拷贝（-c:v copy，不重编、不截断 GOP），只把音轨封装进去。"""
    ff(("-y", "-i", str(video_path), "-i", str(audio_path),
        "-map", "0:v:0", "-map", "1:a:0", "-c", "copy",
        "-movflags", "+faststart", str(dst)), timeout=7200)
    return dst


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
    # 直通：单段整段覆盖 [0,T] 且无缺口 → 直接复制源文件（零编码、零后期）
    if len(placed) == 1 and not placement_gaps(node):
        c0 = placed[0]
        T = float(node["duration"])
        d0 = clip_duration(C.DATA / c0["file"]) or 0.0
        if (float(c0["start"]) <= 1e-6 and float(c0["end"]) >= T - 1e-6
                and abs(d0 - T) <= 0.12):
            shutil.copyfile(C.DATA / c0["file"], out)
            return out
    seq = sequence_edit(node, "self")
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
        seq = sequence_edit(node, "self")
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


# ── 剪辑·自环拓展：首尾一致性画像 + 帧级复制（本地 ffmpeg，零积分） ──
def loop_profile(video_rel, start=None, end=None, w=64, h=36):
    """自环画像：只比「复制区间首帧 vs 区间末帧」的 64×36 灰度差（与 seam_diag 同一口径）。
    返回 {mean, max, over20, frames, w, h, range}；可用帧不足 2 帧抛 RuntimeError。"""
    s = max(0.0, float(start or 0.0))
    e = float(end) if end is not None else None
    if e is not None and e <= s:
        raise RuntimeError(f"复制区间无效：{s:.2f}–{e:.2f}s")
    vf = f"scale={w}:{h},format=gray"
    if s > 1e-3 or e is not None:
        vf = (f"trim=start={s:.3f}" + (f":end={e:.3f}" if e is not None else "")
              + ",setpts=PTS-STARTPTS," + vf)
    p = subprocess.run(
        [sys.executable, str(C.FFMPEG_PY), "-i", str(C.DATA / str(video_rel)),
         "-vf", vf, "-f", "rawvideo", "-"], capture_output=True, timeout=600)
    if p.returncode != 0:
        err = p.stderr.decode("utf-8", "replace")[-400:]
        raise RuntimeError(f"首尾判定解码失败: {err}")
    buf, fsz = p.stdout, w * h
    n = len(buf) // fsz
    if n < 2:
        raise RuntimeError(f"可用帧不足 2 帧（{n}）：无法判定首尾一致性")
    a, b = buf[:fsz], buf[(n - 1) * fsz: n * fsz]
    d = [abs(x - y) for x, y in zip(a, b)]
    return {"mean": round(sum(d) / fsz, 3), "max": max(d),
            "over20": round(sum(1 for x in d if x > 20) / fsz, 4),
            "frames": n, "w": w, "h": h,
            "range": [round(s, 3), round(e, 3) if e is not None else None]}


def loop_gate(prof, gate=None):
    """自环硬闸：mean ≤ meanMax 且 max ≤ maxMax（阈值唯一来源 = channels.json loopGate）。"""
    g = gate or {}
    mm, xm = float(g.get("meanMax", 2.0)), float(g.get("maxMax", 10.0))
    ok = prof["mean"] <= mm and prof["max"] <= xm
    why = "" if ok else (f"首尾差 mean {prof['mean']} / max {prof['max']} 超过自环阈值"
                         f"（mean ≤ {mm:g} 且 max ≤ {xm:g}）")
    return ok, why


def repeat_extend(video_rel, dst_abs, n, start=None, end=None):
    """帧级复制：取 [start,end] 区间（None = 整段），复制 n 份首尾相接，总长 = n×区间。
    两步：① 区间精确裁切一次（crf 14，时长严格等于区间，顺手丢掉模型段超出名义时长的尾部漂移）；
          ② -stream_loop + -c copy 帧级复制（不重复重编码、帧数精确）。
    返回 (实测总时长, 裁切时长)。"""
    src = C.DATA / str(video_rel)
    dur = clip_duration(src) or 0.0
    s = max(0.0, float(start or 0.0))
    e = float(end) if end is not None else dur
    d = e - s
    if d < 0.3:
        raise RuntimeError(f"复制区间过短（{d:.2f}s < 0.3s）：不拉伸、不定格")
    n = int(n)
    cut = C.TMP / f"loopcut-{uuid.uuid4().hex[:6]}.mp4"
    try:
        ff(("-y", "-i", str(src), "-ss", f"{s:.3f}", "-t", f"{d:.3f}",
            "-map", "0:v:0", "-map", "0:a?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "14",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(cut)), timeout=1800)
        cut_dur = clip_duration(cut)
        if cut_dur is None or abs(cut_dur - d) > max(0.2, d * 0.05):
            raise RuntimeError(f"区间裁切异常：实测 {cut_dur}s，期望 {d:.2f}s")
        ff(("-y", "-stream_loop", str(max(0, n - 1)), "-i", str(cut),
            "-c", "copy", "-movflags", "+faststart", str(dst_abs)), timeout=1800)
    finally:
        Path(cut).unlink(missing_ok=True)
    out = clip_duration(dst_abs)
    if out is None or abs(out - d * n) > max(0.3, d * n * 0.03):
        raise RuntimeError(f"拓展结果时长异常：实测 {out}s，期望 {d * n:.2f}s")
    return round(out, 3), round(cut_dur, 3)
