# Circle37 · 技能评估：shot-fingerprint（镜头指纹）

| 项 | 值 |
| --- | --- |
| 开始时间 | 2026-11-28 13:58 |
| 结束时间 | — |
| 状态 | **进行中** |
| 目标 | 用户给来一个 zip 技能包，只要求「看一下这个技能，其他不动」——读代码 + 实测，不安装、不改 `Skill/` |
| 来源 | `G:/EdgeDownload/shot-fingerprint-skill_1795844982582930507.zip` → 解包到 `refs/shot-fingerprint/` |
| 详细过程 | [`log.md`](log.md) |

## 一句话

技能是真东西：**切点扫描精确到帧、静帧/局部形变判对**；但四个外部依赖全是 Linux 假设，在 Windows 上**一处静默出错、两处直接崩**，另有材质判读阈值在本项目的 AI 生成片上必然误判。

## 技能是什么

一个镜头 = 一张表，3 个文件 29 KB：

| 文件 | 作用 |
| --- | --- |
| `SKILL.md` | 字段表（A 定位锚 / B 像素 / C 运动）+ 四条局限 + 经验值 |
| `fingerprint.py` | `--scan` 扫切点 / `--at` 自动找镜头边界 / `--in --out` 直算 → JSON |
| `render_card.py` | JSON → 1680×1120 PNG 卡（自动抽 6 帧胶片条 + 自动判读） |

设计理念与本仓库一致：**数字不带形容词**，`luma_mean = 63.96` 才可比对；数字管锚定，文字管语义。

## 实测：对的部分

测试片 = 本仓库 Circle35 的 `V10f/out.mp4`（1056×608 / 24fps / 8s 单镜到底），外加两条自造基准（4s 动态 + 4s 静帧；再来 4s 动态）。

| 能力 | 实测结果 | 判定 |
| --- | --- | --- |
| 硬切扫描 | 自造三段片报 `4.000s / f96 / 33.70` 与 `8.000s / f192 / 33.71`，两处全中，帧号零误差 | ✓ |
| 不误报 | 单镜到底的 V10f 扫出 `0 cuts`（含 `--soft`） | ✓ |
| 自动定位 | 中段 `--at 6 --window 3` → `4.000~8.000`，置信 **high** | ✓ |
| 静帧识别 | 静帧段 `diff_mean 0.0 / peak·mean 1.0 / shift [0,0]` → `STATIC·完全静止` | ✓ |
| 局部形变识别 | 锁机位段 `diff_mean 2.13 / peak·mean 8.73 / shift [-1,0]` → `LIVE·局部形变` | ✓ |
| 隐藏切点告警 | V10f `diff_mean_max 5.53 < 20`，不误报 | ✓ |

## 实测：坏的部分

**1. 四处外部依赖，全按 Linux/macOS 写死**

| # | 问题 | 在本机的表现 | 严重度 |
| --- | --- | --- | --- |
| 1 | 只找 `ffprobe` 命令，本机只有 `ffmpeg`（imageio-ffmpeg 9.0.2） | **静默出错**：`subprocess` 不 check，stdout 空 → fps 兜底 30、尺寸 `0x0`、`duration=0`；`--at` 模式窗口直接取空 | 高（不报错，只给错数） |
| 2 | 抽帧用 `-vsync 0` | ffmpeg 9.0 已删除该选项 → `CalledProcessError`，抽帧全废 | 高（直接崩） |
| 3 | 字体候选只有 `/usr/share/fonts`、`/System/Library` | `ImageFont.truetype` → `OSError: cannot open resource`，出卡全废 | 高（直接崩） |
| 4 | header 用 `src.split('/')[-1]` 取文件名 | Windows 反斜杠路径不切，整条绝对路径印上去，压住右侧「帧 96–191」并溢出画布 | 中（版式坏，不崩） |

**2. 材质三分在本项目片源上必然误判**

判据只有一条：`edge_density_pct > 8` → 线稿。实测 V10f `9.99%`、静帧 `8.44%`，**两条 AI 生成实拍风画面都被判成「线稿 / 高对比图形」**。`SKILL.md` 给的经验值「实拍 <6%」在带颗粒与压缩噪点的生成片上不成立——这正好撞上它自己列的第 1 条局限（峰均比会被线稿噪声骗），但材质这条没写进去。

**3. 片头/片尾镜的置信度恒为 low**

`locate()` 要求左右两侧都是硬切才给 high。首镜左边是窗口起点不是切点，所以 `--at 2` 明明定位对了（`0.000~4.000`），仍报 low 并提示「建议手动指定」——会把人往错方向引。

**4. 小缺陷**

- `secs = n / fps` 应为 `(n-1)/fps`，位移速度低估约 0.7%。
- `--scan` 的 `adaptive` 只调 soft 阈值，hard 的 20 不动；注释暗示能治噪声大的片源，实际只对 `--soft` 生效。

## 与现有工具的关系

与 Circle35 的 `measure.py` 不重叠：measure 是「拿成片比锚图」（`anchor_ncc / motion_max / drift_max`），fingerprint 是「给镜头自己建档 + 定切点」。后者对本项目真正有用的只有两格：**切点帧号直接喂渲染器 `--frames=`**，和**素材类型判定**（AI 生成 / 实拍 / 静帧）。

## 建议（未动手，等拍板）

1. 若要收，值得改的只有四处：`ffprobe` 换 `ffmpeg -i` 解析、`-vsync` 换 `-fps_mode`、字体加 Windows 路径、header 换 `os.path.basename`。改动量约 20 行，算法零动。
2. 材质判据要重做：`edge_density` 单阈值不可用，建议先低通再算 Sobel，或改成 `sat + edge + diff` 组合判。
3. 若只是要「给成片定切点」，现有 `Skill/` 里的分段渲染脚本可能已经够；引入这个技能前先确认缺的是哪一块。

## 加做：把「链接 → 下载 → 分段」补进 shot-repaint（2026-11-28 14:20）

用户令「我需要把它提取出来」，选「固化进 Skill」。这条链路此前只存在于历史现场：`Log/Circle15`（实跑原型，B 站 720P → 自写 `seg_scan.py` → 切点 f132/f252）、`Log/Circle20`（六层规格 + 本地网页台，分段结果可复现），而现役 `stages/01-segment/` 只从本地片起步，**下载一环缺失**。

已补：

| 产物 | 说明 |
| --- | --- |
| `Skill/chain/shot-repaint/stages/00-fetch/SKILL.md` | 新阶段文档，39 行，含「何时不用」与流拷贝截断的误差声明 |
| `Skill/chain/shot-repaint/scripts/fetch.py` | 三种来源（本地/直链/页面）→ `src/<vid>/src.mp4` + `meta.json` |
| 主 `SKILL.md` / `chain/README.md` / `01-segment/SKILL.md` | 阶段表改为五阶段、清单与边界同步 |

实测：B 站 `BV1ezx26pEs3` 8.4s 取到 1280×720 / 120.1s / 6.3MB，原始 756.23s 记入 `truncated_from_s`；带参数长链与短链落到同一 `vid`；取到的片子交给 `seg_scan.py` 45.5s 扫完、正常出表。**未提交**，等结轮一起提。

## 加做：shot-repaint 精简导出包（2026-11-28 14:50）

把 21 文件 / 9 脚本的现役链压成 2 个文件（`SKILL.md` 7KB + `shot_repaint.py` 601 行），保留本地五步（取源/切段/抽帧/度量/拼回），剔除依赖 RunningHub 凭据的生成与被删的账本。`scan` 补上自动生成段表。实测对 Circle15 素材切点复现 [4.4, 8.4]、拼回 300 帧 10.000s 等长。包：`export/shot-repaint-lite_2026-11-28.zip`。
