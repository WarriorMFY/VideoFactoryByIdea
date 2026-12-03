"""RunningHub webapp (AI app) runner - UTF-8 safe reimplementation.

Usage:
  python _rh_run.py --webapp 2086547118222827522 --first a.png --last a.png \
      --prompt-file prompt.txt --duration 5 --aspect 16:9 --out out.mp4
"""
import argparse
import json
import os
import sys
import time
import urllib.request
import uuid
from pathlib import Path

BASE = "https://www.runninghub.cn"


def load_key():
    cfg = json.loads((Path.home() / ".openclaw" / "openclaw.json").read_text(encoding="utf-8"))
    e = cfg["skills"]["entries"]["runninghub"]
    return (e.get("apiKey") or e["env"]["RUNNINGHUB_API_KEY"]).strip()


KEY = load_key()


def post(path, payload, timeout=60):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + KEY})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def remain_point():
    d = post("/uc/openapi/accountStatus", {"apikey": KEY})
    return float(d["data"]["remainPoint"])


def node_info(wid):
    url = f"{BASE}/api/webapp/apiCallDemo?apiKey={KEY}&webappId={wid}"
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read().decode("utf-8"))
    if d.get("code") != 0:
        raise SystemExit(f"NODE_INFO_FAILED: {json.dumps(d, ensure_ascii=False)[:300]}")
    return d["data"]["nodeInfoList"]


def upload(path):
    boundary = "----wf" + uuid.uuid4().hex
    name = os.path.basename(path)
    with open(path, "rb") as f:
        blob = f.read()
    parts = []
    for k, v in (("apiKey", KEY), ("fileType", "input")):
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n")
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
                 f"Content-Type: application/octet-stream\r\n\r\n")
    body = "".join(parts).encode("utf-8") + blob + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(BASE + "/task/openapi/upload", data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                                          "Authorization": "Bearer " + KEY})
    with urllib.request.urlopen(req, timeout=120) as r:
        d = json.loads(r.read().decode("utf-8"))
    if d.get("code") != 0:
        raise SystemExit(f"UPLOAD_FAILED: {json.dumps(d, ensure_ascii=False)[:300]}")
    return d["data"]["fileName"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--webapp", required=True)
    ap.add_argument("--first", required=True)
    ap.add_argument("--last", required=True)
    ap.add_argument("--prompt-file", required=True)
    ap.add_argument("--duration", default="5")
    ap.add_argument("--aspect", default="16:9")
    ap.add_argument("--first-key", default="4:image", help="nodeId:fieldName for first frame")
    ap.add_argument("--last-key", default="6:image", help="nodeId:fieldName for last frame")
    ap.add_argument("--duration-key", default="7:duration_seconds")
    ap.add_argument("--aspect-key", default="7:aspect_ratio")
    ap.add_argument("--prompt-key", default="8:prompt")
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=int, default=1500)
    args = ap.parse_args()

    prompt = Path(args.prompt_file).read_text(encoding="utf-8").strip()
    before = remain_point()
    print(f"remainPoint before = {before}")

    first_name = upload(args.first)
    last_name = upload(args.last)
    print(f"uploaded first -> {first_name}\nuploaded last  -> {last_name}")

    nodes = node_info(args.webapp)
    overrides = {args.first_key: first_name, args.last_key: last_name,
                 args.aspect_key: args.aspect, args.duration_key: str(args.duration),
                 args.prompt_key: prompt}
    for n in nodes:
        k = f"{n['nodeId']}:{n['fieldName']}"
        if k in overrides:
            n["fieldValue"] = overrides[k]
    print("nodes:", [(n["nodeId"], n["fieldName"], str(n["fieldValue"])[:30]) for n in nodes])

    payload = {"apiKey": KEY, "webappId": int(args.webapp),
               "nodeInfoList": [{"nodeId": n["nodeId"], "fieldName": n["fieldName"],
                                 "fieldValue": n["fieldValue"]} for n in nodes]}
    res = post("/task/openapi/ai-app/run", payload)
    if res.get("code") != 0:
        raise SystemExit(f"SUBMIT_FAILED: {json.dumps(res, ensure_ascii=False)[:400]}")
    task_id = res["data"]["taskId"]
    print(f"taskId = {task_id}")

    t0 = time.time()
    while time.time() - t0 < args.timeout:
        time.sleep(10)
        try:
            r = post("/openapi/v2/query", {"taskId": task_id}, timeout=30)
        except Exception as e:
            print("poll err", e)
            continue
        status = r.get("status")
        if status == "SUCCESS":
            results = (r.get("results") or (r.get("data") or {}).get("results") or [])
            urls = [it.get("url") or it.get("outputUrl") for it in results]
            urls = [u for u in urls if u]
            if not urls:
                raise SystemExit(f"NO_RESULTS: {json.dumps(r, ensure_ascii=False)[:400]}")
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(urls[0], out)
            done = time.time() - t0
            usage = r.get("usage") or {}
            after = remain_point()
            print(f"done in {done:.0f}s -> {out} ({out.stat().st_size} bytes)")
            print(f"chargedPoint={usage.get('chargedPoint')} taskCostTime={usage.get('taskCostTime')}")
            print(f"remainPoint after = {after} ; charged = {round(before - after, 2)}")
            return
        if status == "FAILED":
            raise SystemExit(f"TASK_FAILED: {json.dumps(r, ensure_ascii=False)[:600]}")
    raise SystemExit("TIMEOUT")


if __name__ == "__main__":
    main()
