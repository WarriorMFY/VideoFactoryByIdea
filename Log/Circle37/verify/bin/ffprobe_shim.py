"""ffprobe 垫片：本机只有 imageio-ffmpeg 的 ffmpeg.exe，没有 ffprobe.exe。

用 `ffmpeg -i` 的 stderr 解析出技能用到的四个字段，按 `-of default=nw=1` 的
key=value 格式输出。只支持 fingerprint.py 里那一种调用形态。

注意：本垫片把多次 -show_entries 当作**并集**处理。真 ffprobe 对同名选项
是否也是并集尚未在本机验证（见 log.md「未验证」）。
"""
import re
import subprocess
import sys
from pathlib import Path

FFMPEG = (Path(__file__).resolve().parents[4] / "Tool" / "_deps" /
          "imageio_ffmpeg" / "binaries" / "ffmpeg-win-x86_64-v9.0.2.exe")


def main():
    path = sys.argv[-1]
    out = subprocess.run([str(FFMPEG), "-hide_banner", "-i", path],
                         capture_output=True, text=True, encoding="utf-8",
                         errors="replace").stderr
    fields = {}
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", out)
    if m:
        h, mi, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
        fields["duration"] = f"{h * 3600 + mi * 60 + s:.6f}"
    m = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})", out)
    if m:
        fields["width"], fields["height"] = m.group(1), m.group(2)
    m = re.search(r"(\d+(?:\.\d+)?)\s*fps", out)
    if m:
        fps = float(m.group(1))
        fields["r_frame_rate"] = f"{int(round(fps))}/1" if abs(fps - round(fps)) < 1e-6 \
            else f"{int(round(fps * 1000))}/1000"
    for k, v in fields.items():
        print(f"{k}={v}")


if __name__ == "__main__":
    main()
