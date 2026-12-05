"""p3-post 音轨 v1：自习室「播放轻音乐」基础背景音（零积分，纯 numpy 合成）。

工艺对齐 v5 三阶段（p1 单调底片 / p2 事件 / p3 后处理）的构建方式：
  A 循环体：8 小节 63BPM 轻音乐（A/B/C 三变体）+ 47s 房间底噪，等功率折叠成无缝循环
  B 规整：房间混响 + 音箱频响 EQ + 响度/峰值标定（音乐 RMS -20dBFS，峰值 <= -3dBFS）
  C 扩版：交给 build_post.py，把循环体随机交替铺满 1800s 并封装进 p1 底片

用法：python Log/Circle36/v5-seamless/p3-post/make_audio.py（本机 py3.7 + numpy 1.21）
输出：p3-post/audio/bgm-loop-{a,b,c}.wav / roomtone-loop.wav（48k 16bit 立体声）
"""
import sys
import wave
from pathlib import Path

# ---- 依赖：本机 py3.7 自带 numpy 1.21；若换 py3.13 则从 Tool/_deps 取 ----
ROOT = Path(__file__).resolve().parents[4]
DEPS = ROOT / "Tool" / "_deps"
try:
    import numpy as np
except ImportError:
    sys.path.insert(0, str(DEPS))
    import numpy as np

SR = 48000
BPM = 63.0
BEAT = 60.0 / BPM
BAR = 4 * BEAT
BARS = 8
LOOP_SEC = BARS * BAR          # 30.476s = 8 小节
TAIL = 2.5                     # 混响/延音尾巴，折叠进循环头
FADE = 1.4                     # 等功率折叠长度
LOOP_N = int(round(LOOP_SEC * SR))
RENDER_N = int(round((LOOP_SEC + TAIL) * SR))

OUT_DIR = Path(__file__).resolve().parent / "audio"
OUT_DIR.mkdir(parents=True, exist_ok=True)

MUSIC_RMS_DB = -20.0
MUSIC_PEAK_DB = -3.0
ROOM_RMS_DB = -40.0
ROOM_PEAK_DB = -12.0

# 和弦（每个 2 小节）：(低音 MIDI, pad MIDI, 琶音 MIDI)
CHORDS = [
    (48, [48, 55, 59, 64], [60, 64, 67, 71, 74]),   # Cmaj9
    (43, [55, 59, 62, 67], [59, 62, 67, 71, 74]),   # G6
    (45, [57, 60, 64, 67], [60, 64, 67, 72, 76]),   # Am7
    (41, [53, 57, 60, 64], [57, 60, 64, 67, 72]),   # Fmaj7
]

# 旋律：(拍, MIDI, 拍长)。三个变体，同一和声进行，AB 交替时周期被拉长。
MELODIES = {
    "a": [(2.0, 76, 1.0), (3.5, 79, 1.5), (6.0, 81, 1.0),
          (8.5, 79, 1.5), (11.0, 76, 1.5),
          (16.5, 74, 1.0), (18.0, 76, 1.5),
          (24.5, 79, 1.5), (26.5, 76, 1.5), (28.5, 72, 2.5)],
    "b": [(1.0, 72, 1.5), (4.0, 74, 1.0),
          (8.0, 76, 1.5), (10.5, 79, 2.0),
          (17.0, 81, 1.0), (19.0, 79, 1.5),
          (24.0, 76, 1.5), (27.0, 74, 1.0), (29.0, 72, 2.0)],
    "c": [(3.0, 67, 2.0), (6.0, 72, 1.5),
          (9.0, 76, 2.0), (13.5, 74, 1.5),
          (20.0, 72, 1.0), (22.0, 67, 2.0),
          (25.0, 69, 2.0), (28.0, 67, 2.5)],
}
ARP_PROB = {"a": 0.60, "b": 0.45, "c": 0.50}
ARP_STEP = {"a": 0.5, "b": 0.5, "c": 1.0}   # 拍；c 为半速琶音，更稀


def midi_hz(m):
    return 440.0 * 2.0 ** ((m - 69) / 12.0)


def fft_filter(x, f_lo=None, f_hi=None, slope=1):
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1.0 / SR)
    H = np.ones_like(f)
    if f_lo:
        r = f / f_lo
        H *= (r ** slope) / (1.0 + r ** slope)
    if f_hi:
        r = f / f_hi
        H *= 1.0 / (1.0 + r ** slope)
    return np.fft.irfft(X * H, len(x))


def db2lin(db):
    return 10.0 ** (db / 20.0)


def rms_db(x):
    return 20.0 * np.log10(max(np.sqrt(np.mean(np.square(x))), 1e-12))


def peak_db(x):
    return 20.0 * np.log10(max(np.max(np.abs(x)), 1e-12))


def norm_rms_peak(x, rms_target_db, peak_ceiling_db):
    """先按 RMS 标定，再保证峰值不超过 ceiling。"""
    g = db2lin(rms_target_db) / max(np.sqrt(np.mean(np.square(x))), 1e-12)
    g = min(g, db2lin(peak_ceiling_db) / max(np.max(np.abs(x)), 1e-12))
    return x * g


# ---------------- 音色 ----------------
def ep_note(f, dur, vel, rng):
    """软电钢 / 八音盒：2 算子 FM，指数衰减。"""
    n = int((dur + 1.8) * SR)
    t = np.arange(n) / SR
    idx = 1.45 * np.exp(-t / 0.28) + 0.15
    mod = np.sin(2 * np.pi * (2.0 * f) * t + rng.uniform(0, 6.283))
    s = np.sin(2 * np.pi * f * t + idx * mod)
    s += 0.16 * np.sin(2 * np.pi * 3.01 * f * t + rng.uniform(0, 6.283)) * np.exp(-t / 0.22)
    env = (1.0 - np.exp(-t / 0.005)) * np.exp(-t / 1.5)
    # 毡琴式的软击弦噪声：只给起音 30ms，补 1-5k 的存在感
    ka = int(0.03 * SR)
    tn = np.arange(ka) / SR
    tick = fft_filter(rng.standard_normal(ka), 700, 5200, 1) * np.exp(-tn / 0.006)
    s[:ka] += 0.55 * tick
    k = int(dur * SR)
    if k < n:
        env[k:] *= np.exp(-(t[k:] - dur) / 0.22)
    return s * env * vel


def pad_note(f, dur, vel, rng):
    """暖垫：6 谐波 × 双失谐，慢起慢落。"""
    n = int((dur + 2.2) * SR)
    t = np.arange(n) / SR
    s = np.zeros(n)
    for det in (0.9984, 1.0016):
        for h, amp in enumerate((1.0, 0.55, 0.32, 0.20, 0.13, 0.09), start=1):
            s += amp * np.sin(2 * np.pi * f * det * h * t + rng.uniform(0, 6.283))
    env = np.minimum(1.0, t / 1.2)
    k = int(dur * SR)
    if k < n:
        env[k:] *= np.exp(-(t[k:] - dur) / 1.8)
    return s * env * vel / 4.0


def bass_note(f, dur, vel):
    n = int((dur + 1.5) * SR)
    t = np.arange(n) / SR
    s = np.sin(2 * np.pi * f * t) + 0.22 * np.sin(2 * np.pi * 2 * f * t) + 0.07 * np.sin(2 * np.pi * 3 * f * t)
    env = (1.0 - np.exp(-t / 0.12))
    k = int(dur * SR)
    if k < n:
        env[k:] *= np.exp(-(t[k:] - dur) / 0.5)
    return s * env * vel


def place(buf_l, buf_r, sig, t0, pan, gain):
    i0 = max(0, int(round(t0 * SR)))
    n = min(len(sig), len(buf_l) - i0)
    if n <= 0:
        return
    th = (pan + 1.0) * np.pi / 4.0
    buf_l[i0:i0 + n] += sig[:n] * gain * np.cos(th)
    buf_r[i0:i0 + n] += sig[:n] * gain * np.sin(th)


# ---------------- 混响 / EQ ----------------
def make_ir(seed):
    rng = np.random.default_rng(seed)
    n = int(1.8 * SR)
    t = np.arange(n) / SR
    ir = rng.standard_normal(n) * np.exp(-t / 0.52)
    ir = fft_filter(ir, 90, 5200, 1)
    for d, a in ((0.017, 0.50), (0.029, 0.35), (0.047, 0.22), (0.071, 0.12)):
        k = int(d * SR)
        if k < n:
            ir[k] += a * (1.0 if rng.random() < 0.5 else -1.0)
    ir[: int(0.012 * SR)] = 0.0
    ir /= np.sqrt(np.sum(ir ** 2))
    return ir


def convolve(x, ir):
    n = 1 << int(np.ceil(np.log2(len(x) + len(ir) - 1)))
    return np.fft.irfft(np.fft.rfft(x, n) * np.fft.rfft(ir, n), n)[: len(x)]


def speaker_eq(x):
    """"房间里一台小音箱"的频响：低切、10k 以上衰减、2k 附近一点临场度。"""
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1.0 / SR)
    lg = np.log2(np.maximum(f, 1.0) / 2200.0)
    H = np.ones_like(f)
    H *= (f / 60.0) ** 2 / (1.0 + (f / 60.0) ** 2)
    H *= 1.0 / (1.0 + (f / 11000.0) ** 2)
    H *= 1.0 + 0.50 * np.exp(-(lg ** 2) / 0.35)
    H *= 0.75 + 0.25 * (f / 160.0) ** 2 / (1.0 + (f / 160.0) ** 2)
    return np.fft.irfft(X * H, len(x))


def fold_loop(sig, loop_n, fade_n):
    """把头尾用等功率交叉淡化接上：loop[-1] -> loop[0] 连续。"""
    w = np.sin(0.5 * np.pi * np.linspace(0.0, 1.0, fade_n))
    out = sig[:loop_n].copy()
    out[:fade_n] = (sig[:fade_n] * w[:, None]
                    + sig[loop_n:loop_n + fade_n] * np.cos(0.5 * np.pi * np.linspace(0.0, 1.0, fade_n))[:, None])
    return out


# ---------------- 变体渲染 ----------------
def render_variant(name, seed):
    rng = np.random.default_rng(seed)
    bl = np.zeros(RENDER_N)
    br = np.zeros(RENDER_N)

    # 垫 + 低音：4 个和弦，各 2 小节
    for ci, (bass, pcs, _arp) in enumerate(CHORDS):
        t0 = ci * 2 * BAR
        dur = 2 * BAR
        place(bl, br, bass_note(midi_hz(bass), dur, 0.42), t0, 0.0, 0.85)
        for pi, m in enumerate(pcs):
            pan = (-0.45, 0.35, -0.2, 0.5)[pi % 4]
            place(bl, br, pad_note(midi_hz(m), dur, 0.5, rng), t0, pan, 0.34)

    # 琶音：8 分/4 分网格，随机稀疏
    step = ARP_STEP[name]
    total_slots = int(BARS * 4 / step)
    last_m = None
    for s in range(total_slots):
        if s % int(4 / step) == 0:      # 每小节第一拍留白，让和声呼吸
            continue
        if rng.random() > ARP_PROB[name]:
            continue
        beat = s * step
        ci = min(int(beat // (2 * 4)), 3)
        tones = CHORDS[ci][2]
        m = int(rng.choice(tones[1:]))
        if m == last_m:
            m = int(rng.choice([x for x in tones if x != m]))
        last_m = m
        if name == "b" and rng.random() < 0.3:
            m += 12
        vel = 0.22 + 0.16 * rng.random() + (0.10 if s % int(4 / step) == 2 else 0.0)
        jitter = rng.normal(0.0, 0.012)
        pan = np.clip((m - 66) / 40.0, -0.6, 0.6)
        place(bl, br, ep_note(midi_hz(m), 1.2, vel, rng), beat * BEAT + jitter, pan, 0.78)

    # 旋律
    for beat, m, dur_beats in MELODIES[name]:
        vel = 0.42 + 0.08 * rng.random()
        place(bl, br, ep_note(midi_hz(m), dur_beats * BEAT, vel, rng),
              beat * BEAT + rng.normal(0.0, 0.010), 0.05, 0.92)

    # 混响（房间）+ 音箱 EQ
    ir_l, ir_r = make_ir(seed + 11), make_ir(seed + 23)
    wl = convolve(bl, ir_l)
    wr = convolve(br, ir_r)
    wl *= 0.38 / max(np.max(np.abs(wl)), 1e-9)
    wr *= 0.38 / max(np.max(np.abs(wr)), 1e-9)
    sl = speaker_eq(bl + wl)
    sr = speaker_eq(br + wr)

    loop = fold_loop(np.stack([sl, sr], axis=1), LOOP_N, int(FADE * SR))
    return norm_rms_peak(loop, MUSIC_RMS_DB, MUSIC_PEAK_DB)


# ---------------- 房间底噪 ----------------
def render_roomtone(seed=404):
    dur = 47.0
    fade_n = int(2.0 * SR)
    n = int(dur * SR) + fade_n      # 多算一段尾巴，供等功率折叠
    t = np.arange(n) / SR
    rng = np.random.default_rng(seed)
    chans = []
    for ch in range(2):
        brown = fft_filter(rng.standard_normal(n), 28, 380, 1)
        air = fft_filter(rng.standard_normal(n), 1800, 7000, 1)
        x = brown + 0.20 * air
        x *= 1.0 + 0.10 * np.sin(2 * np.pi * 0.071 * t + ch * 1.7) + 0.06 * np.sin(2 * np.pi * 0.031 * t + 1.2)
        chans.append(x)
    hum = (0.012 * np.sin(2 * np.pi * 50 * t) + 0.006 * np.sin(2 * np.pi * 100 * t) + 0.003 * np.sin(2 * np.pi * 150 * t))
    hum *= 0.85 + 0.15 * np.sin(2 * np.pi * 0.043 * t)
    x = np.stack([chans[0] + hum, chans[1] + hum], axis=1)
    loop = fold_loop(x, int(dur * SR), fade_n)
    return norm_rms_peak(loop, ROOM_RMS_DB, ROOM_PEAK_DB)


# ---------------- 写盘 ----------------
def write_wav(path, x):
    pcm = (np.clip(x, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    print(f"-> {path.name}  {len(x) / SR:.2f}s  rms={rms_db(x):.2f}dBFS  peak={peak_db(x):.2f}dBFS")


def main():
    for name, seed in (("a", 101), ("b", 202), ("c", 303)):
        write_wav(OUT_DIR / f"bgm-loop-{name}.wav", render_variant(name, seed))
    write_wav(OUT_DIR / "roomtone-loop.wav", render_roomtone())


if __name__ == "__main__":
    main()
