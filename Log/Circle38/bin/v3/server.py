"""TVB · treeVideoBuilder v3 — 入口。

架构：本文件只做进程装配（清 key → 起 HTTP）。
业务全部在 tvb/ 包：store / channels / rh / jobs / media / runners / compose / api。

启动：
    python server.py 8899
"""
import sys

from http.server import ThreadingHTTPServer

from tvb import VERSION
from tvb import config as C
from tvb.api import Handler
from tvb.context import RH


def scrub_keys():
    """启动清洗：任何落盘文件中的真实 key 一律脱敏为 ***。"""
    key = RH.key(required=False)
    if not key:
        return
    for jf in C.JOBS.glob("*.json"):
        try:
            txt = jf.read_text(encoding="utf-8")
            if key in txt:
                jf.write_text(txt.replace(key, "***"), encoding="utf-8")
        except OSError:
            pass


def main():
    scrub_keys()
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8899
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"TVB v{VERSION} server on http://127.0.0.1:{port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
