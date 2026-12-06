"""RunningHub HTTP 客户端：自包含 urllib 实现，不 import 任何 Skill 代码。"""
import json
import os
import urllib.request
import uuid
from pathlib import Path

from . import config as C


class RHClient:
    def __init__(self):
        self._key = None
        self._nodeinfo = {}
        self._remain_at = 0.0
        self._remain_val = None

    # ── 凭证：环境变量优先，否则读 credential.txt（只读数据文件）──
    def key(self, required=True):
        if self._key:
            return self._key
        k = os.environ.get("RUNNINGHUB_API_KEY", "").strip()
        if not k and C.CRED_FILE.exists():
            for line in C.CRED_FILE.read_text(encoding="utf-8").splitlines():
                if "=" in line:
                    k = line.split("=", 1)[1].strip()
                    if k:
                        break
        if not k and required:
            raise RuntimeError("未找到 RunningHub API Key（环境变量 RUNNINGHUB_API_KEY 或 credential.txt）")
        self._key = k
        return k

    # ── HTTP ──
    def post(self, path, payload, timeout=60):
        req = urllib.request.Request(
            C.BASE_URL + path,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.key()},
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def get(self, url, timeout=30):
        with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def remain(self, ttl=15.0):
        """账户余额（带 TTL 缓存：/api/state 高频调用不反复打网络）。"""
        import time
        if self._remain_val is not None and time.time() - self._remain_at < ttl:
            return self._remain_val
        try:
            d = self.post("/uc/openapi/accountStatus", {"apikey": self.key()}, timeout=12)
            self._remain_val = float(d["data"]["remainPoint"])
            self._remain_at = time.time()
            return self._remain_val
        except Exception:
            return self._remain_val

    def node_info(self, wid):
        if wid in self._nodeinfo:
            return self._nodeinfo[wid]
        d = self.get(f"{C.BASE_URL}/api/webapp/apiCallDemo?apiKey={self.key()}&webappId={wid}")
        if d.get("code") != 0:
            raise RuntimeError(f"节点查询失败 {wid}: {str(d)[:200]}")
        self._nodeinfo[wid] = d["data"]["nodeInfoList"]
        return self._nodeinfo[wid]

    def upload(self, path):
        boundary = "----tvb" + uuid.uuid4().hex
        blob = Path(path).read_bytes()
        parts = []
        for k, v in (("apiKey", self.key()), ("fileType", "input")):
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n")
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"{Path(path).name}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
        )
        body = "".join(parts).encode("utf-8") + blob + f"\r\n--{boundary}--\r\n".encode("utf-8")
        req = urllib.request.Request(
            C.BASE_URL + "/task/openapi/upload",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                     "Authorization": "Bearer " + self.key()},
        )
        with urllib.request.urlopen(req, timeout=120) as r:
            d = json.loads(r.read().decode("utf-8"))
        if d.get("code") != 0:
            raise RuntimeError(f"上传失败: {str(d)[:200]}")
        return d["data"]["fileName"]

    def download(self, url, out_path):
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 TVB"})
        with urllib.request.urlopen(req, timeout=180) as r, open(out_path, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
        return out_path
