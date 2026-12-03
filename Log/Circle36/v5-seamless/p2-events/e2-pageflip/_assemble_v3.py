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


# 1) event v3: 2560x1440 -> 1056x592 lanczos, 30fps, 5.0s, no audio
run(["-y", "-i", "out-v3.mp4", "-t", "5.0",
     "-vf", "scale=1056:592:flags=lanczos,fps=30",
     "-c:v", "libx264", "-crf", "17", "-preset", "fast",
     "-pix_fmt", "yuv420p", "-an", "event-v3.mp4"], "event-v3")

# 2) xfade: seg1 -> event-v3 -> seg2 (0.3s crossfades)
fc = ("[0:v][1:v]xfade=transition=fade:duration=0.3:offset=4.7[x1];"
      "[x1][2:v]xfade=transition=fade:duration=0.3:offset=9.4[out]")
run(["-y", "-i", "seg1.mp4", "-i", "event-v3.mp4", "-i", "seg2.mp4",
     "-filter_complex", fc, "-map", "[out]",
     "-c:v", "libx264", "-crf", "17", "-preset", "fast",
     "-pix_fmt", "yuv420p", "e2-15s-v3.mp4"], "xfade")

r = subprocess.run(FF + ["-i", "e2-15s-v3.mp4"], capture_output=True)
s = r.stderr.decode("utf-8", "ignore")
for line in s.splitlines():
    if "Duration" in line or "Stream" in line:
        print(line.strip())
