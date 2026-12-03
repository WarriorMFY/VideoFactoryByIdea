import subprocess
import numpy as np

FF = ["python", "../../../../../Tool/ffmpeg.py"]
W, H = 1056, 592
r = subprocess.run(FF + ["-i", "e2-15s.mp4", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                   capture_output=True)
buf = np.frombuffer(r.stdout, dtype=np.uint8)
n = len(buf) // (W * H * 3)
print("frames =", n)
v = buf[:n * W * H * 3].reshape(n, H, W, 3)
d = np.empty(n - 1, dtype=np.float32)
for i in range(n - 1):
    d[i] = np.abs(v[i].astype(np.int16) - v[i + 1].astype(np.int16)).mean()  # d[i] = diff(frame i, i+1)
seam1 = d[149]   # seg1 last -> event first
seam2 = d[299]   # event last -> seg2 first
inner = np.delete(d, [149, 299])
print("seam1 (5.0s)  = %.2f" % seam1)
print("seam2 (10.0s) = %.2f" % seam2)
print("inner max = %.2f  p95 = %.2f  mean = %.2f" % (inner.max(), np.percentile(inner, 95), inner.mean()))
print("top5 inner:", np.round(sorted(inner)[-5:], 2))
