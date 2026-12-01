---
name: shot-fingerprint
description: 镜头指纹（Shot Fingerprint）——把一个视频镜头量化成一张可复算的信息表：切点/帧号定位、像素与色彩统计、帧间差分与位移，用于分镜还原、素材类型判定（静帧/线稿动画/实拍视频）、复刻保真度比对。当需要"给镜头建档案""锚定切点""判断这段是照片还是视频""对比两条片子某个镜头差多少"时使用。
version: "1.0.0"
author: "CodeBuddy AI"
created: "2026-11-28"
---

# 镜头指纹 Shot Fingerprint

**一个镜头 = 一张表。** 上半是纯数字（可复算、可比对、可触发告警），下半是文字描述（人读、指导复刻）。

核心原则：**数字部分不写任何形容词。**「偏暗」没法比对，`luma_mean = 67.49` 才能和另一条片子逐项对差。

## 何时用

- 要还原/复刻一条参考片，需要把每个镜头钉成可执行参数
- 判断某个镜头是**静帧**、**线条动画**还是**实拍视频**（肉眼看单帧会错）
- 需要精确切点帧号，用于 Remotion `--frames=` 之类的分段渲染
- 对比原片与成片同一镜头差多少

## 快速开始

```bash
# 1) 已知边界 → 直接算
python3 fingerprint.py --video ref.mp4 --in 17.40 --out 19.633 --json seg14.json

# 2) 只知某一时刻 → 自动找它所在镜头的起止
python3 fingerprint.py --video ref.mp4 --at 18.5 --window 3 --json seg14.json

# 3) 扫全片切点（硬切，已做非极大值抑制）
python3 fingerprint.py --video ref.mp4 --scan 0 60 --json cuts.json
python3 fingerprint.py --video ref.mp4 --scan 0 60 --soft --json cuts.json   # 连淡入/叠化一起

# 4) 填好 JSON 里的 description 后渲染成卡片
python3 render_card.py --json seg14.json --out card.png --title "SEG-14 加加林头盔特写"
```

依赖：`ffmpeg` / `ffprobe`、`numpy`、`pillow`。

## 标准工作流

1. **扫切点**：`--scan` 拿到硬切列表。若切点数远少于肉眼所见，说明这段大量使用叠化/淡入，加 `--soft` 重扫。
2. **定位**：对每个切点区间，`--at <中点> --window <段长/2+1>` 自动取边界；不放心就用 `--in/--out` 手动指定。
3. **算指纹**：命令一次产出 A/B/C 三组数字 + 空描述模板。
4. **写描述**：填 `description` 的 8 个字段（内容/镜头语言/材质判定/色彩/复刻·取景/复刻·调色/易错点/边界修正）。
5. **出卡**：`render_card.py` 渲成 PNG，或直接把 JSON 当档案存。

## 字段速查

### A 定位锚 LOCATOR

| 字段 | 算法 | 判读 |
|---|---|---|
| `t_in` / `t_out` | 切点帧 ÷ fps | 精度 1 帧 |
| `frame_in` / `frame_out` | 同上取整 | 直接喂给渲染器的 `--frames=` |
| `frames` / `duration_s` | 帧数 / fps | |
| `cut_in_strength` | 入点前后两帧差分 `mean` | **>20 硬切**；5–20 叠化/淡入；<5 连续 |
| `cut_out_strength` | 出点前后两帧差分 `mean` | 同上 |
| `nearby_cuts` | `--at` 模式附带的候选切点 | 复核边界有没有取错 |

### B 像素指纹 PIXEL

| 字段 | 算法 | 判读 |
|---|---|---|
| `luma_mean` / `luma_std` | Y=0.299R+0.587G+0.114B 的均值/标准差 | std>40 高反差 |
| `luma_p05/p50/p95` | 分位数 | 看暗部死黑、高光溢出 |
| `black_pct` / `white_pct` | `Y<16` / `Y>235` 占比 | >15% 大黑场；>2% 溢出 |
| `sat_mean` | `(max−min)/max` 逐像素均值 | 做旧片 0.25–0.40 |
| `warm_r_minus_b` | `mean(R)−mean(B)` | >+15 暖调，<−5 冷调 |
| `edge_mean` / `edge_density_pct` | Sobel 梯度均值 / >20 占比 | **线稿 >8%，实拍 <6%** |
| `palette` | 量化 4 色 + 占比 | 直接对色 |

### C 运动指纹 MOTION

| 字段 | 算法 | 判读 |
|---|---|---|
| `diff_mean_median` | 相邻帧 `abs(ΔY).mean()` 中位 | <5 静帧/微动 |
| `diff_mean_max` | 同上最大值 | **>20 说明段内有未识别切点，边界错了** |
| `diff_peak_median` | 差异前 5% 像素均值 | 局部运动强度 |
| `peak_over_mean` | `peak_median / mean_median` | **>3 局部形变**（人脸/火焰）；≈1 整幅运动 |
| `global_shift_px` | 相位相关逐帧求和 | 推拉/横移总量 |
| `shift_per_sec_px` | 除时长 | <5 px/s 视为几乎固定 |

`render_card.py` 会据这三个量自动给判读：`LIVE · 局部形变` / `STATIC · 完全静止` / `MOVE · 整幅运动` / `GOLD · 缓慢生长`。

## 四个必须知道的局限

1. **`peak/mean` 会误判高对比线稿。** 实测某登月舱线稿段是 13.02，比实拍人物段的 8.00 还高——线条边缘和颗粒噪声同样拉高 peak。判"有无形变"要先把 ROI 框到主体，全图算不可靠。
2. **相位相关只测刚性平移。** 推近会被近似成一个大位移（实测缓推段得到 Σ(276,−429) px）。
3. **`diff_mean_max > 20` 是报警不是结论。** 它只能告诉你"这段里还有切点"，得回去重扫。
4. **数字判不了语义。** `luma 67.5 / 色温 +18` 只说明"暖调中灰画面"，是不是"加加林微笑"只能靠文字。数字管锚定，文字管意义。

## 判读经验值

| 现象 | 典型组合 |
|---|---|
| 实拍人物特写、镜头固定 | `peak/mean 6–12`、`shift ≈ 0`、`edge 4–6%` |
| 静帧 + 缓推 | `diff_mean 1.5–2.5`、`shift 20–90 px/s`、`peak/mean 1–2` |
| 金线生长动画 | `diff_mean 2–4`、`edge >8%`、`peak/mean 2–4` |
| 火焰/烟实拍 | `diff_mean >8`、`peak 50+`、`peak/mean 3–6` |

## 文件

| 文件 | 作用 |
|---|---|
| `SKILL.md` | 本文档：何时用、怎么用、字段与阈值 |
| `fingerprint.py` | 算数字：`--scan` / `--at` / `--in --out` → JSON |
| `render_card.py` | 出卡：JSON → PNG（自动抽 6 帧胶片条、自动判读） |
