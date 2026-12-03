import json, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = "https://www.runninghub.cn"
NODE_INFO_PATH = "/api/webapp/apiCallDemo"


def api_key():
    cfg = Path.home() / ".openclaw" / "openclaw.json"
    data = json.loads(cfg.read_text(encoding="utf-8"))
    entry = data["skills"]["entries"]["runninghub"]
    k = entry.get("apiKey") or entry.get("env", {}).get("RUNNINGHUB_API_KEY")
    return k.strip()


KEY = api_key()

FRAME_PAT = re.compile(r"首帧|尾帧|首图|尾图|起始帧|结束帧|first.?frame|last.?frame|start.?frame|end.?frame|first.?image|last.?image|first_img|last_img", re.I)
TIME_PAT = re.compile(r"开始时间|结束时间|起始时间|截止时间|start.?time|end.?time", re.I)


def h3_titles():
    apps = json.loads(Path("Workspace/_apps_image.json").read_text(encoding="utf-8"))
    out = []
    for a in apps:
        t = a.get("title", "") or ""
        if re.search(r"minimax|h3|hailuo|海螺", t, re.I):
            out.append((str(a.get("id")), t))
    return out


def fetch(wid):
    url = f"{API}{NODE_INFO_PATH}?apiKey={KEY}&webappId={wid}"
    r = subprocess.run(["curl", "-s", "-S", "--max-time", "30", url], capture_output=True)
    try:
        d = json.loads(r.stdout.decode("utf-8"))
        return d.get("data", {}).get("nodeInfoList", []) if d.get("code") == 0 else []
    except Exception:
        return []


def main():
    items = h3_titles()
    print(f"H3-titled apps: {len(items)}", flush=True)
    results = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fetch, wid): (wid, t) for wid, t in items}
        for fut in futs:
            wid, t = futs[fut]
            try:
                results[wid] = (t, fut.result())
            except Exception:
                results[wid] = (t, [])

    hits_frame, hits_time = [], []
    for wid, (t, nodes) in results.items():
        fr, tm = [], []
        for n in nodes:
            text = " ".join(str(n.get(k) or "") for k in ("description", "descriptionCn", "descriptionEn", "fieldName", "nodeName"))
            label = f"{n.get('nodeId')}:{n.get('fieldName')}"
            desc = n.get("description") or n.get("descriptionCn") or ""
            if FRAME_PAT.search(text):
                fr.append((label, desc, n.get("fieldType")))
            if TIME_PAT.search(text):
                tm.append((label, desc, n.get("fieldValue")))
        if fr:
            hits_frame.append((wid, t, fr, [x for x in tm]))
    print(f"\n== frame-param hits: {len(hits_frame)}")
    for wid, t, fr, tm in hits_frame:
        print(f"\n### {wid} | {t}")
        for label, desc, ftype in fr:
            print(f"   [frame] {label} ({ftype}) - {desc}")
        for label, desc, val in tm:
            print(f"   [time ] {label} = {str(val)[:40]} - {desc}")

    # 单独再有时间参数的（非首尾帧命中）
    extra = [(w, t, [x for x in res[1] if TIME_PAT.search(" ".join(str(n2.get(k) or "") for k in ('description','descriptionCn','fieldName','nodeName')) ) ]) for w, (t, res) in []]
    print("\n== time-param only (all h3):")
    for wid, (t, nodes) in results.items():
        tm = []
        for n in nodes:
            text = " ".join(str(n.get(k) or "") for k in ("description", "descriptionCn", "descriptionEn", "fieldName", "nodeName"))
            if TIME_PAT.search(text):
                tm.append(f"{n.get('nodeId')}:{n.get('fieldName')}={str(n.get('fieldValue'))[:30]} ({n.get('description') or ''})")
        if tm and wid not in [h[0] for h in hits_frame]:
            print(f"   {wid} | {t}")
            for x in tm:
                print(f"      {x}")


if __name__ == "__main__":
    main()
