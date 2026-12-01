#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图生图（i2i）单文件运行器 · 通道 2114585366186516481（Flux3图像编辑，一次出 2 张）

  python i2i.py --anchor key.png "把远处模糊人群去掉三分之二，其他都不变" --ar 16:9 --out runs --name V1
  python i2i.py --anchor key.png --prompt-file p.txt --ar 16:9 --n 2 --out runs --name V2
  python i2i.py --info                # 只查通道节点，不发任务、不扣分

产物：<out>/<name>/{anchor.png, prompt.txt, out_1.png, out_2.png, run.json}，并追加 <out>/ledger.jsonl 一行。
Key：环境变量 RUNNINGHUB_API_KEY > 脚本同目录 credential.txt > ~/.runninghub_key
依赖：只用 Python 标准库（urllib，含 multipart 上传），不需要 curl / requests / ffmpeg。
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import time
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

HOST = "https://www.runninghub.cn"
WEBAPP = "2114585366186516481"
# 30=图1(主锚)；31=图2；71=图3 —— 提示词里用「图1/图2/图3」指代；36=提示词；72=出图数量(默认 2)；34=比例
NODES = {"anchor": ("30", "image"), "ref2": ("31", "image"), "ref3": ("71", "image"),
         "prompt": ("36", "prompt"), "count": ("72", "value"), "ar": ("34", "aspect_ratio")}
AR_MAP = {
    "1:1": "1:1 (Square)", "2:3": "2:3 (Portrait Photo)", "3:2": "3:2 (Photo)",
    "3:4": "3:4 (Portrait Standard)", "4:3": "4:3 (Standard)",
    "9:16": "9:16 (Portrait Widescreen)", "16:9": "16:9 (Widescreen)",
    "21:9": "21:9 (Ultrawide)",
}
HERE = Path(__file__).resolve().parent
POLL_EVERY, POLL_MAX = 5, 600


class Fail(Exception):
    """网络/任务失败：带上原因，让 main 先落账再退出。"""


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
    """multipart 上传锚图，返回通道要的 fileName（节点值填它，不是 URL）。"""
    p = Path(path)
    if not p.exists():
        sys.exit("锚图不存在：%s" % path)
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
        raise Fail("上传失败：%s" % json.dumps(resp, ensure_ascii=False)[:400])
    print("锚图已上传 %s（%.1f KB）" % (name, p.stat().st_size / 1024))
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
        raise Fail("提交失败：%s\n%s" % (resp.get("msg"), json.dumps(resp, ensure_ascii=False)[:400]))
    tid = (resp.get("data") or {}).get("taskId")
    if not tid:
        raise Fail("提交未返回 taskId：%s" % json.dumps(resp, ensure_ascii=False)[:400])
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
                raise Fail("连续轮询失败，任务号留着：%s" % tid)
            continue
        st = r.get("status", "")
        if st == "SUCCESS":
            print(" 完成 %.0fs" % (time.time() - t0))
            return r
        if st == "FAILED":
            raise Fail("任务失败（805 类改写节点报错常见，原参重跑可救）：%s"
                        % (r.get("errorMessage") or r.get("errorCode") or r))
        print(".", end="", flush=True)
    raise Fail("超时 %ss，任务号：%s" % (POLL_MAX, tid))


def download(url, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                                timeout=300) as r, open(dest, "wb") as f:
        f.write(r.read())
    return dest


def main():
    ap = argparse.ArgumentParser(description="图生图单次运行（通道 %s，一次出 2 张）" % WEBAPP)
    ap.add_argument("prompt", nargs="?", help="编辑提示词；长文用 --prompt-file")
    ap.add_argument("--anchor", help="图1：主锚路径（png/jpg/webp）")
    ap.add_argument("--ref", action="append", default=[], metavar="IMG",
                    help="图2/图3（可给两次）；提示词里用「图1/图2/图3」指代")
    ap.add_argument("--prompt-file")
    ap.add_argument("--ar", default="16:9", help="短形式即可：16:9 / 3:4 / 1:1 …")
    ap.add_argument("--n", type=int, default=2, help="出图数量，默认 2（通道默认档）")
    ap.add_argument("--out", default="runs", help="产物根目录")
    ap.add_argument("--name", help="本条 id，默认按时间戳")
    ap.add_argument("--key")
    ap.add_argument("--info", action="store_true", help="只打印通道节点，不发任务")
    ap.add_argument("--dry-run", action="store_true", help="只落 prompt/锚图与记录，不提交")
    a = ap.parse_args()

    if a.info:
        lst = node_list(api_key(a.key))
        print(json.dumps({"webappId": WEBAPP, "nodeCount": len(lst), "nodes": lst},
                         ensure_ascii=False, indent=2))
        return

    prompt = (Path(a.prompt_file).read_text(encoding="utf-8").strip() if a.prompt_file
              else (a.prompt or "").strip())
    if not prompt:
        sys.exit("需要提示词：位置参数、--prompt-file，或 --info 查通道")
    if not a.anchor:
        sys.exit("无锚图：必须给 --anchor（图1）；要再带图2/图3 用 --ref")
    anchor = Path(a.anchor).resolve()
    if not anchor.exists():
        sys.exit("锚图不存在：%s" % anchor)
    refs = [Path(p).resolve() for p in a.ref]
    for r in refs:
        if not r.exists():
            sys.exit("参考图不存在：%s" % r)
    if len(refs) > 2:
        sys.exit("图位只有 3 个（30/31/71）：--anchor 之外最多再给 2 张 --ref")
    ar = AR_MAP.get(a.ar.strip(), a.ar.strip())

    name = a.name or datetime.now().strftime("%m%d-%H%M%S")
    out = Path(a.out).resolve()
    run_dir = out / name
    run_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(anchor, run_dir / "anchor.png")
    for i, rp in enumerate(refs, 2):  # 参考图也留档，dry-run 同样落
        shutil.copyfile(rp, run_dir / ("ref%d%s" % (i, rp.suffix.lower() or ".png")))
    (run_dir / "prompt.txt").write_text(prompt + "\n", encoding="utf-8")
    rec = {"id": name, "webapp": WEBAPP, "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "params": {"n": a.n, "aspect_ratio": ar, "refs": 1 + len(refs)},
           "prompt": prompt, "prompt_sha1": hashlib.sha1(prompt.encode("utf-8")).hexdigest(),
           "anchor": str(anchor),
           "anchor_sha1": hashlib.sha1(anchor.read_bytes()).hexdigest(),
           "task_id": None, "charged": None, "files": [], "status": "dry"}

    if not a.dry_run:
        try:
            key = api_key(a.key)
            lst = node_list(key)
            for i, p in enumerate([anchor] + refs, 1):
                slot = {1: "anchor", 2: "ref2", 3: "ref3"}[i]
                set_node(lst, *NODES[slot], upload(key, p))
            set_node(lst, *NODES["prompt"], prompt)
            set_node(lst, *NODES["count"], a.n)
            set_node(lst, *NODES["ar"], ar)
            rec["task_id"] = submit(key, lst)
            final = wait(key, rec["task_id"])
            urls = [r.get("url") or r.get("outputUrl") for r in (final.get("results") or [])]
            urls = [u for u in urls if u]
            if not urls:
                raise Fail("任务成功但没有产物 url：%s" % json.dumps(final, ensure_ascii=False)[:400])
            usage = final.get("usage") or {}
            c = (usage.get("chargedPoint") or usage.get("consumeMoney")
                 or usage.get("thirdPartyConsumeMoney"))
            rec["charged"] = float(c) if c not in (None, "") else None
            for i, u in enumerate(urls, 1):
                rec["files"].append(str(download(u, run_dir / ("out_%d.png" % i))))
            rec["per_image"] = round(rec["charged"] / len(urls), 2) if rec["charged"] else None
            rec["status"] = "ok"
        except Fail as e:
            rec["status"] = "failed"
            rec["error"] = str(e)
            print("失败：%s" % e, file=sys.stderr)
        except Exception as e:  # 意外错误也落账，别丢任务号
            rec["status"] = "failed"
            rec["error"] = "%s: %s" % (type(e).__name__, e)
            print("异常：%s" % rec["error"], file=sys.stderr)

    (run_dir / "run.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    with open(out / "ledger.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print("%s  %s %s  charged=%s  出图=%d\n-> %s"
          % (rec["status"], ar, "%d 张" % a.n, rec["charged"], len(rec["files"]), run_dir))
    if rec["status"] == "failed":
        sys.exit(1)


if __name__ == "__main__":
    main()
