#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文生视频（t2v）单文件运行器 · 通道 2085304953094107137（加速版-MiniMax H3）

  python t2v.py "航拍雪原，镜头缓慢前推" --dur 5 --res 480p --ar 16:9 --out runs --name V1-雪原
  python t2v.py --prompt-file p.txt --dur 9 --res 720p --ar 9:16 --out runs --name V2
  python t2v.py --info                       # 只查通道节点，不发任务、不扣分
  python t2v.py --measure runs/runs/V1-雪原/out.mp4   # 时长 + 3x3 分区运动

产物：<out>/runs/<name>/{prompt.txt, out.mp4, run.json}，并追加 <out>/ledger.jsonl 一行。
Key：环境变量 RUNNINGHUB_API_KEY > 脚本同目录 credential.txt > ~/.runninghub_key
依赖：生成只用 Python 标准库（urllib）；--measure 需要 ffmpeg 与 numpy。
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
from datetime import datetime
from pathlib import Path

HOST = "https://www.runninghub.cn"
WEBAPP = "2085304953094107137"
# 节点：(nodeId, fieldName)。250=提示词；205=时长索引(1..11 → 5s..15s)；225=分辨率(1=480P,2=720P)；115=比例
NODES = {"prompt": ("250", "prompt"), "dur": ("205", "select"),
         "res": ("225", "select"), "ar": ("115", "aspect_ratio")}
RES_MAP = {"480p": "1", "720p": "2"}
AR_MAP = {
    "1:1": "1:1 (Square)", "2:3": "2:3 (Portrait Photo)", "3:2": "3:2 (Photo)",
    "3:4": "3:4 (Portrait Standard)", "4:3": "4:3 (Standard)",
    "9:16": "9:16 (Portrait Widescreen)", "16:9": "16:9 (Widescreen)",
    "21:9": "21:9 (Ultrawide)",
}
HERE = Path(__file__).resolve().parent
POLL_EVERY, POLL_MAX = 5, 1200          # 视频比图片慢，最长等 20 分钟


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


# ---------------------------------------------------------------- 度量（无锚）
def ffmpeg_exe():
    p = shutil.which("ffmpeg")
    if p:
        return p
    for c in (HERE / "ffmpeg.exe", HERE.parent / "ffmpeg.exe",
              HERE / "_deps" / "ffmpeg.exe"):
        if c.exists():
            return str(c)
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        sys.exit("找不到 ffmpeg：装一个放到 PATH，或把 ffmpeg.exe 放在脚本旁")


def probe(ff, path):
    """无 ffprobe：从 ffmpeg 的 stderr 里读时长/尺寸/fps。"""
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


def measure(path, step=0.2):
    try:
        import numpy as np
    except ImportError:
        sys.exit("--measure 需要 numpy：pip install numpy")
    ff = ffmpeg_exe()
    dur, (w, h), fps = probe(ff, path)
    sw = 160
    sh = max(2, int(round(sw * h / w / 2)) * 2)
    n = max(1, int(round(1 / step)))
    cmd = [ff, "-v", "error", "-i", str(path), "-vf", f"fps={n},scale={sw}:{sh}",
           "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    fs = sw * sh
    frames = [np.frombuffer(raw[i:i + fs], dtype=np.uint8).reshape(sh, sw)
              for i in range(0, len(raw) - fs + 1, fs)]
    if len(frames) < 2:
        sys.exit("抽不到足够帧")
    ys = np.linspace(0, sh, 4).astype(int)
    xs = np.linspace(0, sw, 4).astype(int)
    zone = np.zeros((3, 3))
    for a, b in zip(frames, frames[1:]):
        d = np.abs(a.astype(np.int16) - b.astype(np.int16)).astype(np.float32)
        for r in range(3):
            for c in range(3):
                zone[r, c] = max(zone[r, c], float(d[ys[r]:ys[r + 1], xs[c]:xs[c + 1]].mean()))
    z = zone.flatten()
    mx = float(z.max())
    band = "静" if mx < 2 else "微" if mx < 8 else "中" if mx < 25 else "大"
    g = frames[0].astype(np.float32)
    left = 0
    while left < sw and g[:, left].mean() < 2:
        left += 1
    right = 0
    while right < sw and g[:, sw - 1 - right].mean() < 2:
        right += 1
    left_px, right_px = int(left * w / sw), int(right * w / sw)
    m = {"video": str(path), "fps": fps, "size": [w, h], "dur_measured": round(dur, 3),
         "frames_sampled": len(frames), "black_edges_px": [left_px, right_px],
         "motion_max": round(mx, 2), "motion_zone": int(z.argmax()) + 1, "motion_band": band,
         "zone_motion": [round(float(v), 2) for v in z]}
    out = Path(path).with_name("metrics.json")
    out.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{Path(path).name}  {fps}fps {w}x{h} {dur:.2f}s")
    print(f"黑边 左={left_px}px 右={right_px}px")
    print(f"运动 motion_max={m['motion_max']}（格 {m['motion_zone']}）档位={band}")
    print("分区运动: " + " ".join(f"{i + 1}:{v}" for i, v in enumerate(m["zone_motion"])))
    print(f"-> {out}")


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser(description="文生视频单次运行（通道 %s）" % WEBAPP)
    ap.add_argument("prompt", nargs="?", help="提示词；长文用 --prompt-file")
    ap.add_argument("--prompt-file")
    ap.add_argument("--dur", type=int, default=5, help="整秒 5-15（通道只有这些档）")
    ap.add_argument("--res", default="480p", choices=sorted(RES_MAP))
    ap.add_argument("--ar", default="16:9", help="短形式即可：16:9 / 9:16 / 1:1 …")
    ap.add_argument("--out", default="runs", help="产物根目录")
    ap.add_argument("--name", help="本条 id，默认按时间戳")
    ap.add_argument("--key")
    ap.add_argument("--info", action="store_true", help="只打印通道节点，不发任务")
    ap.add_argument("--dry-run", action="store_true", help="只落 prompt 与记录，不提交")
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
    if not 5 <= a.dur <= 15:
        sys.exit("时长只支持 5-15 整秒（索引 1-11）；更短先出图再走 i2v")
    dur_index = str(a.dur - 4)
    ar = AR_MAP.get(a.ar.strip(), a.ar.strip())

    name = a.name or datetime.now().strftime("%m%d-%H%M%S")
    out = Path(a.out).resolve()
    run_dir = out / name
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "prompt.txt").write_text(prompt + "\n", encoding="utf-8")
    rec = {"id": name, "webapp": WEBAPP, "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "params": {"dur": a.dur, "dur_index": dur_index, "res": a.res, "aspect_ratio": ar},
           "prompt": prompt, "prompt_sha1": hashlib.sha1(prompt.encode("utf-8")).hexdigest(),
           "task_id": None, "charged": None, "file": None, "status": "dry"}

    if not a.dry_run:
        key = api_key(a.key)
        lst = node_list(key)
        set_node(lst, *NODES["prompt"], prompt)
        set_node(lst, *NODES["dur"], dur_index)
        set_node(lst, *NODES["res"], RES_MAP[a.res])
        set_node(lst, *NODES["ar"], ar)
        rec["task_id"] = submit(key, lst)
        final = wait(key, rec["task_id"])
        results = final.get("results") or []
        url = next((r.get("url") or r.get("outputUrl") for r in results
                    if r.get("url") or r.get("outputUrl")), None)
        if not url:
            rec["status"] = "failed"
            sys.exit("任务成功但没有产物 url：%s" % json.dumps(final, ensure_ascii=False)[:400])
        usage = final.get("usage") or {}
        c = (usage.get("chargedPoint") or usage.get("consumeMoney")
             or usage.get("thirdPartyConsumeMoney"))
        rec["charged"] = float(c) if c not in (None, "") else None
        rec["file"] = str(download(url, run_dir / "out.mp4"))
        rec["status"] = "ok"

    (run_dir / "run.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    with open(out / "ledger.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print("%s  %ss %s %s  charged=%s\n-> %s"
          % (rec["status"], a.dur, a.res, a.ar, rec["charged"], run_dir))


if __name__ == "__main__":
    main()
