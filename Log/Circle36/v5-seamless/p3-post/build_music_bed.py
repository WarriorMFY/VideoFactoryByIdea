# -*- coding: utf-8 -*-
"""阶段 C（v2，真实音乐版）：把网上的成片音乐铺到 p1 底片上。

与 v1 的区别：v1 用 make_audio.py 程序合成；v2 按用户要求直接取现成录音，
不再合成任何声音。

素材（B 站，30280 音频流，AAC 122k）：
    https://www.bilibili.com/video/BV1S7pF6gEzb
    《循环一整晚！适合深夜聆听的轻音乐……》
    34:20 连续钢琴曲，曲目含：夜空的寂静 / 安妮的仙境 / 童年记忆 /
    雪之梦 / 夜的钢琴曲 / 梦中的婚礼 / 雨的印记（Kiss the Rain）等。
    下载：py -3.12 -m yt_dlp -f 30280 <url>   （需要 Tool/_deps 里的 yt-dlp）

做法：只取前 30:00。原合集的响度起伏有 14 dB（LRA 13.8），直接铺会
“前 3 分钟听不见、18 分钟又偏响”，所以先过一道温和压缩（-28dB / 2.0:1）
再用 loudnorm 把整体收到 -19 LUFS、LRA≈6、TP≈-3 dBTP；3s 淡入 / 10s 淡出。
视频流 -c:v copy 不动。版权归原作者，仅本循环内部试验用，不得对外发布。

用法：
    python build_music_bed.py --src music/mix-34min-bv1S7pF6gEzb.m4a
"""

import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]  # Log/Circle36/v5-seamless/p3-post -> 仓库根
FFMPEG = ROOT / "Tool" / "ffmpeg.py"

DUR = 1800.0
FADE_IN = 3.0
FADE_OUT = 10.0
COMPRESSOR = "acompressor=threshold=-28dB:ratio=2.0:attack=30:release=700"
LOUDNORM = "loudnorm=I=-19:LRA=9:TP=-3.5"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(HERE / "music" / "mix-34min-bv1S7pF6gEzb.m4a"))
    ap.add_argument("--video", default=str(HERE.parent / "p1-mono" / "loop" / "p1-mono-30min-v1.mp4"))
    ap.add_argument("--out", default=str(HERE / "p1-mono-30min-v1-bgm-v2.mp4"))
    args = ap.parse_args()

    src = Path(args.src)
    video = Path(args.video)
    out = Path(args.out)
    for p in (src, video):
        if not p.is_file():
            sys.exit("missing input: %s" % p)

    fade_out_start = DUR - FADE_OUT
    chain = (
        "[1:a]atrim=end=%g,asetpts=PTS-STARTPTS,%s,%s,"
        "afade=t=in:st=0:d=%g,afade=t=out:st=%g:d=%g,aresample=48000[a]"
        % (DUR, COMPRESSOR, LOUDNORM, FADE_IN, fade_out_start, FADE_OUT)
    )
    cmd = [
        sys.executable, str(FFMPEG), "-y", "-hide_banner",
        "-i", str(video), "-i", str(src),
        "-filter_complex", chain,
        "-map", "0:v:0", "-map", "[a]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-movflags", "+faststart", "-shortest", str(out),
    ]
    print(" ".join(cmd))
    subprocess.check_call(cmd)
    print("done: %s (%.2f MB)" % (out, out.stat().st_size / 1048576.0))


if __name__ == "__main__":
    main()
