import subprocess
import sys

FF = ["python", "../../../../../Tool/ffmpeg.py"]


def run(args, tag):
    r = subprocess.run(FF + args, capture_output=True)
    ok = r.returncode == 0
    print(tag, "OK" if ok else "FAIL")
    if not ok:
        print(r.stderr.decode("utf-8", "ignore")[-400:])
        sys.exit(1)


# 1) event seg: scale to 1056x592, 30fps, cut 5.0s, no audio
run(["-y", "-i", "out.mp4", "-t", "5.0",
     "-vf", "scale=1056:592:flags=lanczos,fps=30",
     "-c:v", "libx264", "-crf", "17", "-preset", "fast",
     "-pix_fmt", "yuv420p", "-an", "event.mp4"], "event")

# 2) hard-cut concat
with open("list.txt", "w", encoding="utf-8") as f:
    for x in ["seg1.mp4", "event.mp4", "seg2.mp4"]:
        f.write("file '%s'\n" % x)
run(["-y", "-f", "concat", "-safe", "0", "-i", "list.txt", "-c", "copy", "e2-15s.mp4"], "concat")

# 3) probe
r = subprocess.run(FF + ["-i", "e2-15s.mp4"], capture_output=True)
s = r.stderr.decode("utf-8", "ignore")
for line in s.splitlines():
    if "Duration" in line or "Stream" in line:
        print(line.strip())
