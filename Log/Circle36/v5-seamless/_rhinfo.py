import json, subprocess, sys
from pathlib import Path

API = "https://www.runninghub.cn"
NODE_INFO_PATH = "/api/webapp/apiCallDemo"


def api_key():
    cfg = Path.home() / ".openclaw" / "openclaw.json"
    if cfg.exists():
        data = json.loads(cfg.read_text(encoding="utf-8"))
        entry = data.get("skills", {}).get("entries", {}).get("runninghub", {})
        k = entry.get("apiKey") or entry.get("env", {}).get("RUNNINGHUB_API_KEY")
        if k:
            return k.strip()
    raise SystemExit("no api key")


def fetch(wid):
    url = f"{API}{NODE_INFO_PATH}?apiKey={api_key()}&webappId={wid}"
    r = subprocess.run(["curl", "-s", "-S", "--fail-with-body", "--max-time", "30", url], capture_output=True)
    return json.loads(r.stdout.decode("utf-8"))


def main():
    for wid in sys.argv[1:]:
        print(f"===== {wid}")
        try:
            resp = fetch(wid)
        except Exception as e:
            print("  ERR", e)
            continue
        if resp.get("code") != 0:
            print("  code", resp.get("code"), resp.get("msg"))
            continue
        for n in resp.get("data", {}).get("nodeInfoList", []):
            fv = str(n.get("fieldValue", ""))
            fv = fv.replace("\n", " ")[:55]
            desc = n.get("description") or n.get("descriptionCn") or ""
            print(f"  {n.get('nodeId')}:{n.get('fieldName')} = {fv}  ## {desc}")
        print()


if __name__ == "__main__":
    main()
