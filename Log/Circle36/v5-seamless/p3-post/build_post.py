"""p3-post v1 · 阶段C：把循环体铺满 1800s，输出 30 分钟音床。

输入：audio/bgm-loop-{a,b,c}.wav（各 8 小节，已等功率闭环）
      audio/roomtone-loop.wav（47s 房间底噪闭环）
输出：audio/bgm-bed-30min.wav（48k 16bit 立体声，30:00.000）

铺法：A/B/C 随机交替（禁止三连同版），换环处 0.6s 等功率交叉；
     音乐层叠 151s/67s 两条极慢增益呼吸，首 3s 淡入、末 8s 淡出；
     底噪全程 -40dBFS 垫底（比音乐低 20dB）。
用法：python Log/Circle36/v5-seamless/p3-post/build_post.py
     然后（视频流原样 copy，只加音轨；成片与 3 分钟样片）：
     py Tool/ffmpeg.py -y -i p1-mono-30min-v1.mp4 -i audio/bgm-bed-30min.wav \
        -map 0:v:0 -map 1:a:0 -c:v copy -c:a aac -b:a 192k -ar 48000 \
        -movflags +faststart -shortest p1-mono-30min-v1-bgm-v1.mp4
     （bgm-bed-30min.wav 是中间产物，实测通过后可删；循环体 wav 保留即可重建）
"""
import sys
import wave
from pathlib import Path

try:
    import numpy as np
except ImportError:
    ROOT = Path(__file__).resolve().parents[4]
    sys.path.insert(0, str(ROOT / "Tool" / "_deps"))
    import numpy as np

SR = 48000
DUR = 1800.0
N_TOTAL = int(round(DUR * SR))
BLOCK = 5 * SR
HERE = Path(__file__).resolve().parent
AUDIO = HERE / "audio"
SEED = 20261205
FADE_IN = 3.0
FADE_OUT = 8.0
XFADE = 0.6      # 不同变体相接时的等功率交叉淡化（同一循环体内已闭环）


def read_wav(path):
    with wave.open(str(path), "rb") as w:
        assert w.getframerate() == SR and w.getnchannels() == 2 and w.getsampwidth() == 2
        n = w.getnframes()
        x = np.frombuffer(w.readframes(n), dtype="<i2").astype(np.float32).reshape(-1, 2) / 32768.0
    return x


def make_sequence(n_loops, seed=SEED):
    """A/B/C 随机交替，禁止三连同版。"""
    rng = np.random.default_rng(seed)
    names = np.array(["a", "b", "c"])
    seq = []
    while len(seq) < n_loops:
        if len(seq) >= 2 and seq[-1] == seq[-2]:
            pick = rng.choice(names[names != seq[-1]])
        else:
            pick = rng.choice(names)
        seq.append(str(pick))
    return seq


def main():
    loops = {k: read_wav(AUDIO / f"bgm-loop-{k}.wav") for k in "abc"}
    room = read_wav(AUDIO / "roomtone-loop.wav")
    loop_n = len(loops["a"])
    assert all(len(v) == loop_n for v in loops.values())
    rt_n = len(room)

    n_loops = int(np.ceil(N_TOTAL / (loop_n - int(XFADE * SR)))) + 1
    seq = make_sequence(n_loops)
    print("铺法(%d 段)：%s" % (n_loops, "".join(seq)))

    xf_n = int(XFADE * SR)
    step = loop_n - xf_n            # 每次换环只前进 step，尾 0.6s 与下一个环头交叉
    kk = np.arange(xf_n, dtype=np.float64)
    win_in = np.sin(0.5 * np.pi * kk / (xf_n - 1))
    win_out = np.cos(0.5 * np.pi * kk / (xf_n - 1))

    out_path = AUDIO / "bgm-bed-30min.wav"
    peak = 0.0
    acc_sq = 0.0
    with wave.open(str(out_path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        for s0 in range(0, N_TOTAL, BLOCK):
            s1 = min(s0 + BLOCK, N_TOTAL)
            n = s1 - s0
            t = (np.arange(s0, s1, dtype=np.float64) / SR)

            # 音乐：按全局采样位置拼接 A/B/C；变体交接处 0.6s 等功率交叉
            music = np.empty((n, 2), dtype=np.float32)
            pos = s0
            i = 0
            while i < n:
                li = pos // step
                off = pos % step
                take = min(n - i, step - off)
                seg = loops[seq[li]][off:off + take]
                if li > 0 and off < xf_n:
                    prev = loops[seq[li - 1]]
                    k1 = min(off + take, xf_n)
                    seg = seg.copy()
                    seg[:k1 - off] = (prev[loop_n - xf_n + off: loop_n - xf_n + k1] * win_out[off:k1, None]
                                      + loops[seq[li]][off:k1] * win_in[off:k1, None])
                music[i:i + take] = seg
                i += take
                pos += take

            # 底噪：47s 循环直接取模
            idx = (np.arange(s0, s1) % rt_n)
            bed = room[idx]

            music_env = 1.0 + 0.05 * np.sin(2 * np.pi * t / 151.0) + 0.025 * np.sin(2 * np.pi * t / 67.0 + 1.3)
            fade = np.ones(n)
            fade = np.minimum(fade, np.clip(t / FADE_IN, 0.0, 1.0))
            fade = np.minimum(fade, np.clip((DUR - t) / FADE_OUT, 0.0, 1.0))
            mix = music * (music_env * fade)[:, None] + bed * fade[:, None]

            peak = max(peak, float(np.max(np.abs(mix))))
            acc_sq += float(np.sum(mix.astype(np.float64) ** 2))
            pcm = (np.clip(mix, -1.0, 1.0) * 32767.0).astype("<i2")
            w.writeframes(pcm.tobytes())

    rms = np.sqrt(acc_sq / (N_TOTAL * 2))
    print("-> %s" % out_path)
    print("   %.3fs  peak=%.2fdBFS  rms=%.2fdBFS" % (DUR, 20 * np.log10(max(peak, 1e-9)), 20 * np.log10(max(rms, 1e-9))))


if __name__ == "__main__":
    main()
