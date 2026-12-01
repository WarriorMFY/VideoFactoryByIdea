#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文生图（t2i）单文件运行器 · 通道 2046794551444119554（全能图片G-2.0-文生图-低价渠道版）

  python t2i.py "一个人站在山脊上，逆光" --ar 16:9 --res 1k --out runs --name P1-地形
  python t2i.py --prompt-file p.txt --ar 3:4 --res 1k --out runs --name P2-竖幅
  python t2i.py --info                # 只查通道可改节点，不发任务、不扣分

产物：<out>/runs/<name>/{prompt.txt, out.png, run.json}，并追加 <out>/ledger.jsonl 一行。
Key：环境变量 RUNNINGHUB_API_KEY > 脚本同目录 credential.txt > ~/.runninghub_key
依赖：Python 3.8+ 标准库（urllib），不需要 curl / requests。
"""
import argparse
import hashlib
import json
import os
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

HOST = "https://www.runninghub.cn"
WEBAPP = "2046794551444119554"
NODES = {"prompt": ("18", "prompt"), "ar": ("18", "aspectRatio"), "res": ("18", "resolution")}
HERE = Path(__file__).resolve().parent
POLL_EVERY, POLL_MAX = 5, 600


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
                                timeout=300) as r, open(dest, "wb") as f:
        f.write(r.read())
    return dest


def main():
    ap = argparse.ArgumentParser(description="文生图单次运行（通道 %s）" % WEBAPP)
    ap.add_argument("prompt", nargs="?", help="提示词；长文用 --prompt-file")
    ap.add_argument("--prompt-file")
    ap.add_argument("--ar", default="16:9", help="比例，短形式即可（16:9 / 3:4 / 1:1）")
    ap.add_argument("--res", default="1k", choices=["1k", "2k", "4k"])
    ap.add_argument("--out", default="runs", help="产物根目录")
    ap.add_argument("--name", help="本条 id，默认按时间戳")
    ap.add_argument("--key", help="API Key（优先用环境变量）")
    ap.add_argument("--info", action="store_true", help="只打印通道节点，不发任务")
    ap.add_argument("--dry-run", action="store_true", help="只落 prompt 与记录，不提交")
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

    name = a.name or datetime.now().strftime("%m%d-%H%M%S")
    out = Path(a.out).resolve()
    run_dir = out / name
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "prompt.txt").write_text(prompt + "\n", encoding="utf-8")
    rec = {"id": name, "webapp": WEBAPP, "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "params": {"aspect_ratio": a.ar, "resolution": a.res},
           "prompt": prompt, "prompt_sha1": hashlib.sha1(prompt.encode("utf-8")).hexdigest(),
           "task_id": None, "charged": None, "file": None, "status": "dry"}

    if not a.dry_run:
        key = api_key(a.key)
        lst = node_list(key)
        set_node(lst, *NODES["prompt"], prompt)
        set_node(lst, *NODES["ar"], a.ar)
        set_node(lst, *NODES["res"], a.res)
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
        rec["file"] = str(download(url, run_dir / "out.png"))
        rec["status"] = "ok"

    (run_dir / "run.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    with open(out / "ledger.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print("%s  %s %s  charged=%s\n-> %s"
          % (rec["status"], a.ar, a.res, rec["charged"], run_dir))


if __name__ == "__main__":
    main()
