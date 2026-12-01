#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图生视频（i2v·首帧）单文件运行器 · 通道 2113790012012720129（MiniMax+H3+首帧，自带音轨）

  python i2v.py --frame key.png "火箭发射控制中心，所有人仰视大屏，忐忑紧张" --dur 8 --ar 16:9 --mp 0.6 --out runs --name V1
  python i2v.py --frame key.png --prompt-file p.txt --dur 5 --ar 3:4 --mp 0.6 --out runs --name V2
  python i2v.py --info                                     # 只查通道节点，不发任务、不扣分
  python i2v.py --measure runs/runs/V1/out.mp4             # 锚强度 + 时长 + 3x3 分区运动/漂移

产物：<out>/runs/<name>/{anchor.png, prompt.txt, out.mp4, run.json}，并追加 <out>/ledger.jsonl 一行。
Key：环境变量 RUNNINGHUB_API_KEY > 脚本同目录 credential.txt > ~/.runninghub_key
依赖：生成只用标准库（urllib，含 multipart 上传）；--measure 需要 ffmpeg 与 numpy。
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

HOST = "https://www.runninghub.cn"
WEBAPP = "2113790012012720129"
# 140=首帧(唯一图位，无尾帧入口)；142=提示词(字段名是 value)；133=时长(浮点秒)；115=比例+像素量
NODES = {"frame": ("140", "image"), "prompt": ("142", "value"),
         "dur": ("133", "value"), "ar": ("115", "aspect_ratio"), "mp": ("115", "megapixels")}
AR_MAP = {
    "1:1": "1:1 (Square)", "2:3": "2:3 (Portrait Photo)", "3:2": "3:2 (Photo)",
    "3:4": "3:4 (Portrait Standard)", "4:3": "4:3 (Standard)",
    "9:16": "9:16 (Portrait Widescreen)", "16:9": "16:9 (Widescreen)",
    "21:9": "21:9 (Ultrawide)",
}
HERE = Path(__file__).resolve().parent
POLL_EVERY, POLL_MAX = 5, 1800


# ---------------------------------------------------------------- 通道调用
def api_key(cli=None):
    for k in (cli, os.environ.get("RUNNINGHUB_API_KEY", "")):
        if k and k.strip():
            return k.strip()
    for p in (HERE / "credential.txt", Path.home() / ".runninghub_key"):
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    return line.split("=", 1)[-1].strip()
    sys.exit("缺 API Key：设 RUNNINGHUB_API_KEY，或在脚本旁放 credential.txt")


def call(url, payload=None, bearer=None, timeout=60):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": "Bearer " + bearer} if bearer else {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def upload(key, path):
    """multipart 上传首帧，返回通道要的 fileName（节点值填它，不是 URL）。"""
    p = Path(path)
    if not p.exists():
        sys.exit("首帧不存在：%s" % path)
    ctype = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
             ".webp": "image/webp"}.get(p.suffix.lower(), "application/octet-stream")
    b = "----rh" + uuid.uuid4().hex
    head = (f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{p.name}\"\r\n"
            f"Content-Type: {ctype}\r\n\r\n").encode("utf-8")
    body = head + p.read_bytes() + f"\r\n--{b}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        f"{HOST}/openapi/v2/media/upload/binary", data=body,
        headers={"Authorization": "Bearer " + key,
                 "Content-Type": f"multipart/form-data; boundary={b}"})
    with urllib.request.urlopen(req, timeout=180) as r:
        resp = json.loads(r.read().decode("utf-8"))
    name = (resp.get("data") or {}).get("fileName")
    if resp.get("code") != 0 or not name:
        sys.exit("上传失败：%s" % json.dumps(resp, ensure_ascii=False)[:400])
    print("首帧已上传 %s（%.1f KB）" % (name, p.stat().st_size / 1024))
    return name


def node_list(key):
    resp = call(f"{HOST}/api/webapp/apiCallDemo?apiKey={key}&webappId={WEBAPP}")
    if resp.get("code") != 0:
        sys.exit("查节点失败：%s" % resp.get("msg"))
    lst = (resp.get("data") or {}).get("nodeInfoList") or []
    if not lst:
        sys.exit("通道没有可改节点（先在网页端跑通一次）")
    return lst


def set_node(lst, nid, field, value):
    for n in lst:
        if n.get("nodeId") == nid and n.get("fieldName") == field:
            n["fieldValue"] = value
            return
    lst.append({"nodeId": nid, "fieldName": field, "fieldValue": value})


def submit(key, lst):
    resp = call(f"{HOST}/task/openapi/ai-app/run",
                {"apiKey": key, "webappId": int(WEBAPP), "nodeInfoList": lst})
    if resp.get("code") != 0:
        sys.exit("提交失败：%s\n%s" % (resp.get("msg"), json.dumps(resp, ensure_ascii=False)[:400]))
    tid = (resp.get("data") or {}).get("taskId")
    if not tid:
        sys.exit("提交未返回 taskId：%s" % json.dumps(resp, ensure_ascii=False)[:400])
    return str(tid)


def wait(key, tid):
    print("task %s 等待中" % tid, end="", flush=True)
    t0, fails = time.time(), 0
    while time.time() - t0 < POLL_MAX:
        time.sleep(POLL_EVERY)
        try:
            r = call(f"{HOST}/openapi/v2/query", {"taskId": tid}, bearer=key, timeout=30)
            fails = 0
        except Exception:
            fails += 1
            print("x", end="", flush=True)
            if fails >= 5:
                sys.exit("\n连续轮询失败，任务号留着：%s" % tid)
            continue
        st = r.get("status", "")
        if st == "SUCCESS":
            print(" 完成 %.0fs" % (time.time() - t0))
            return r
        if st == "FAILED":
            sys.exit("\n任务失败：%s" % (r.get("errorMessage") or r.get("errorCode") or r))
        print(".", end="", flush=True)
    sys.exit("\n超时 %ss，任务号：%s" % (POLL_MAX, tid))


def download(url, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                                timeout=600) as r, open(dest, "wb") as f:
        f.write(r.read())
    return dest


# ---------------------------------------------------------------- 度量（有锚）
def ffmpeg_exe():
    p = shutil.which("ffmpeg")
    if p:
        return p
    for c in (HERE / "ffmpeg.exe", HERE.parent / "ffmpeg.exe", HERE / "_deps" / "ffmpeg.exe"):
        if c.exists():
            return str(c)
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        sys.exit("找不到 ffmpeg：装一个放到 PATH，或把 ffmpeg.exe 放在脚本旁")


def probe(ff, path):
    """无 ffprobe：从 ffmpeg 的 stderr 读时长/尺寸/fps。"""
    r = subprocess.run([ff, "-hide_banner", "-i", str(path)],
                       capture_output=True, text=True, errors="replace")
    t = r.stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", t)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None
    m = re.search(r"Video:.*?,\s*(\d+)x(\d+)", t)
    size = (int(m.group(1)), int(m.group(2))) if m else None
    m = re.search(r"([\d.]+)\s*fps", t)
    fps = float(m.group(1)) if m else None
    if not dur or not size:
        sys.exit("读不出视频信息，确认路径：%s" % path)
    return dur, size, fps


def gray_frames(ff, src, w, h, fps=None):
    cmd = [ff, "-v", "error", "-i", str(src)]
    if fps:
        cmd += ["-vf", f"fps={fps},scale={w}:{h}"]
    else:
        cmd += ["-vf", f"scale={w}:{h}"]
    cmd += ["-pix_fmt", "gray", "-f", "rawvideo", "-"]
    import numpy as np
    raw = subprocess.run(cmd, capture_output=True).stdout
    fs = w * h
    return [np.frombuffer(raw[i:i + fs], dtype=np.uint8).reshape(h, w).astype(np.float32)
            for i in range(0, len(raw) - fs + 1, fs)]


def ncc(a, b):
    import numpy as np
    a = a - a.mean()
    b = b - b.mean()
    den = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / den) if den else 0.0


def zones(diff):
    import numpy as np
    h, w = diff.shape
    ys, xs = np.linspace(0, h, 4).astype(int), np.linspace(0, w, 4).astype(int)
    return np.array([[float(diff[ys[r]:ys[r + 1], xs[c]:xs[c + 1]].mean())
                      for c in range(3)] for r in range(3)])


def measure(path, step=0.2):
    try:
        import numpy as np
    except ImportError:
        sys.exit("--measure 需要 numpy：pip install numpy")
    path = Path(path)
    ff = ffmpeg_exe()
    dur, (w, h), fps = probe(ff, path)
    sw = 160
    sh = max(2, int(round(sw * h / w / 2)) * 2)
    frames = gray_frames(ff, path, sw, sh, fps=max(1, int(round(1 / step))))
    if len(frames) < 2:
        sys.exit("抽不到足够帧")

    motion = np.zeros((3, 3))
    for a, b in zip(frames, frames[1:]):
        motion = np.maximum(motion, zones(np.abs(a - b)))
    mz = motion.flatten()
    mx = float(mz.max())
    band = "静" if mx < 2 else "微" if mx < 8 else "中" if mx < 25 else "大"

    m = {"video": str(path), "fps": fps, "size": [w, h], "dur_measured": round(dur, 3),
         "motion_max": round(mx, 2), "motion_zone": int(mz.argmax()) + 1, "motion_band": band,
         "zone_motion": [round(float(v), 2) for v in mz]}

    anchor = path.with_name("anchor.png")
    if anchor.exists():
        a0 = gray_frames(ff, anchor, sw, sh)[0]
        m["anchor_ncc"] = round(ncc(frames[0], a0), 4)
        # H3 首帧是重绘不是复制：同源锚实测 0.897（160px 灰度），参考技能按 0.95/0.90 是把锚当复制体校的
        m["anchor_band"] = ("锁住" if m["anchor_ncc"] >= 0.88
                            else "松动" if m["anchor_ncc"] >= 0.78 else "锚失效")
        dz = zones(np.abs(frames[-1] - a0)).flatten()
        m["drift_max"] = round(float(dz.max()), 2)
        m["drift_zone"] = int(dz.argmax()) + 1

    g = frames[0]
    left = 0
    while left < sw and g[:, left].mean() < 2:
        left += 1
    right = 0
    while right < sw and g[:, sw - 1 - right].mean() < 2:
        right += 1
    m["black_edges_px"] = [int(left * w / sw), int(right * w / sw)]

    out = path.with_name("metrics.json")
    out.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{path.name}  {fps}fps {w}x{h} {dur:.2f}s")
    if "anchor_ncc" in m:
        print(f"锚   anchor_ncc={m['anchor_ncc']}  {m['anchor_band']}")
        print(f"漂移 drift_max={m['drift_max']}（格 {m['drift_zone']}）")
    else:
        print("锚   同目录无 anchor.png，跳过锚强度")
    print(f"运动 motion_max={m['motion_max']}（格 {m['motion_zone']}）档位={band}")
    print(f"黑边 左={m['black_edges_px'][0]}px 右={m['black_edges_px'][1]}px")
    print("分区运动: " + " ".join(f"{i + 1}:{v}" for i, v in enumerate(m["zone_motion"])))
    print(f"-> {out}")


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser(description="图生视频（首帧）单次运行（通道 %s）" % WEBAPP)
    ap.add_argument("prompt", nargs="?", help="提示词；长文用 --prompt-file")
    ap.add_argument("--frame", help="首帧图路径（png/jpg/webp）")
    ap.add_argument("--prompt-file")
    ap.add_argument("--dur", type=float, default=5.0, help="秒，浮点（5.0 / 8.0；最短约 5s）")
    ap.add_argument("--ar", default="16:9", help="短形式即可：16:9 / 9:16 / 3:4 …")
    ap.add_argument("--mp", default="0.6", help="像素量档，0.6 最便宜（还有 0.92 等）")
    ap.add_argument("--out", default="runs", help="产物根目录")
    ap.add_argument("--name", help="本条 id，默认按时间戳")
    ap.add_argument("--key")
    ap.add_argument("--info", action="store_true", help="只打印通道节点，不发任务")
    ap.add_argument("--dry-run", action="store_true", help="只落 prompt/首帧与记录，不提交")
    ap.add_argument("--measure", metavar="MP4", help="只度量一条已有视频")
    a = ap.parse_args()

    if a.measure:
        return measure(a.measure)

    if a.info:
        lst = node_list(api_key(a.key))
        print(json.dumps({"webappId": WEBAPP, "nodeCount": len(lst), "nodes": lst},
                         ensure_ascii=False, indent=2))
        return

    prompt = (Path(a.prompt_file).read_text(encoding="utf-8").strip() if a.prompt_file
              else (a.prompt or "").strip())
    if not prompt:
        sys.exit("需要提示词：位置参数、--prompt-file，或 --info 查通道")
    if not a.frame:
        sys.exit("无首帧：这条通道必须给 --frame（它没有尾帧入口）")
    frame = Path(a.frame).resolve()
    if not frame.exists():
        sys.exit("首帧不存在：%s" % frame)
    if a.dur < 4.5:
        sys.exit("时长下限约 5s（124 帧 / 5.167s）；要更短的成片用 ffmpeg 裁或 retime")
    ar = AR_MAP.get(a.ar.strip(), a.ar.strip())

    name = a.name or datetime.now().strftime("%m%d-%H%M%S")
    out = Path(a.out).resolve()
    run_dir = out / name
    run_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(frame, run_dir / "anchor.png")
    (run_dir / "prompt.txt").write_text(prompt + "\n", encoding="utf-8")
    rec = {"id": name, "webapp": WEBAPP, "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "params": {"dur": a.dur, "aspect_ratio": ar, "megapixels": a.mp},
           "prompt": prompt, "prompt_sha1": hashlib.sha1(prompt.encode("utf-8")).hexdigest(),
           "anchor": str(frame),
           "anchor_sha1": hashlib.sha1(frame.read_bytes()).hexdigest(),
           "task_id": None, "charged": None, "file": None, "status": "dry"}

    if not a.dry_run:
        key = api_key(a.key)
        lst = node_list(key)
        set_node(lst, *NODES["frame"], upload(key, frame))
        set_node(lst, *NODES["prompt"], prompt)
        set_node(lst, *NODES["dur"], a.dur)
        set_node(lst, *NODES["ar"], ar)
        set_node(lst, *NODES["mp"], a.mp)
        rec["task_id"] = submit(key, lst)
        final = wait(key, rec["task_id"])
        results = final.get("results") or []
        url = next((r.get("url") or r.get("outputUrl") for r in results
                    if r.get("url") or r.get("outputUrl")), None)
        if not url:
            rec["status"] = "failed"
            sys.exit("任务成功但没有产物 url：%s" % json.dumps(final, ensure_ascii=False)[:400])
        # 首帧通道 usage.consumeMoney 常为空，实扣落在 outputs.data[].chargedPoint
        usage = final.get("usage") or {}
        charged = (usage.get("chargedPoint") or usage.get("consumeMoney")
                   or usage.get("thirdPartyConsumeMoney"))
        if charged is None:
            for o in ((final.get("outputs") or {}).get("data") or []):
                if isinstance(o, dict) and o.get("chargedPoint") is not None:
                    charged = o["chargedPoint"]
                    break
        rec["charged"] = float(charged) if charged not in (None, "") else None
        rec["file"] = str(download(url, run_dir / "out.mp4"))
        rec["status"] = "ok"

    (run_dir / "run.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    with open(out / "ledger.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print("%s  %ss %s %smp  charged=%s\n-> %s"
          % (rec["status"], a.dur, a.ar, a.mp, rec["charged"], run_dir))


if __name__ == "__main__":
    main()
