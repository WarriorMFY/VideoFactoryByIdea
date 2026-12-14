# Circle39

| 项 | 值 |
| --- | --- |
| 开始时间 | 2026-12-13 |
| 结束时间 | 2026-12-13 |
| 派生自 | **Circle38**（2026-12-13 结轮：TVB v2/v3 工艺台 + 树型结构工艺法定型） |
| 目标 | 装 Remotion（用代码做视频的开源工具）为可用工具，并跑通第一个真实渲染；Remotion 官方 skills 只作本轮参考，不入 `Skill/` |
| 产物 | `bin/remotion/`（本机实测工程：package/tsconfig/src/TitleCard，已跑通 5s 渲染）、`skills-ref/`（官方 skills 14 项 shallow clone 快照）、`remotion-要点.md`（四条硬规则 + 组件选型 + 实测坑）、`Remotion教程-视频内容报告.md`（B 站教程三轮取证） |

## 一句话

把 Remotion 在本机（Windows / Node 24）从"教程里的东西"装成了"跑得通的东西"——跑通首个真实渲染并把官方 skills 落成参考，另在 30 分钟预算内对 B 站教程做了三轮取证（含登录前后自我推翻）。

## 结论

- **工具可用已证**：remotion / @remotion/cli 4.0.549 + React 19.3.1，`npm install` 241 包 / 3 分钟官方源直连；Headless Shell 131MB 自动下载成功（教程里"下载失败要指定本地 Chrome"的坑本机没踩到）；`TitleCard` 150 帧约 40 秒出片，`render` / `still` / `--props` / 中文（系统 YaHei 无豆腐块）全通。
- **官方 skills 落成参考**：`skills-ref/` 收 14 项技能（best-practices 路由器 + markup / render / captions 等），已摘成 `remotion-要点.md`；按用户裁定只作本轮参考，不动 `Skill/` 四桶。
- **取证方法论沉淀**：B 站 412 反爬可绕（`view` / `player` / `reply` 接口 + `vchapter` 章节帧 jpg 落缓存改名即读）；弹幕 / 字幕 / 第 2 页评论能否拿到**取决于登录态**——`subtitles=[]` 是权限屏蔽不是资源不存在。
- **与本仓工艺的关系（判断，未验证）**：Remotion 属剪辑/合成类（同输入重跑结果唯一），真正增益在像素级图层与字幕而非"再拼一次 ffmpeg"；若替 `bin/v3` 的序列拼接＝把"纯结构拼接"换成"逐帧重编码"，与 Circle38 原则冲突，需用户点头。

## 对齐度（本机环境 × 教程/Skill 要求，实测）

| 项 | 结论 |
| --- | --- |
| 容易对齐 | 本机 Remotion 与官方 skills 同版本（4.0.549 / React 19.3.1），Bundle 一次通过（Qoder 环境 `NODE_OPTIONS` 为空，教程说的冲突不适用）；中文无头 Chrome 直接吃系统字体 |
| 不容易对齐 | 音符跳跃 Skill（`SyanChen7/dancing-notes`）硬锁 Remotion 4.0.518 / React 19.2.3 / Three.js 0.180 / Verovio 6.3.0，本机是 4.0.549 / 19.3.1；作者只验证 macOS arm64 + Node 22，本机属**未验证组合** |
| 不容易对齐 | Skill 需 WebGL（Three.js 3D 曲谱），本机只测过 2D；缓解线索 `--gl=angle` 来自 WorkBuddy Runtime Rules 帧（t=4:04），**未本机验证** |
| 取证通道 | 匿名可得：章节帧、弹幕全量（`fetch` 自动解 `Content-Encoding`）、评论首页；须登录 / UP 开启才有：口播字幕全文、第 2 页起评论、AI 摘要（`conclusion` 恒 -403＝UP 未开） |

## 待优化

1. `dancing-notes` Skill 未在本机跑通（版本 / WebGL / Windows 三重未验证叠加）——下一轮实测前要先定：降本机版本对齐 Skill，还是升 Skill 依赖；且先验 WebGL。
2. Remotion 默认输出 `yuvj420p`（full range），与 `bin/v3` 的 `yuv420p` 流水线拼接需显式转色（`--color-space=bt709`），此约定未固化进工具。
3. Remotion 归属未定：按铁律属剪辑/合成类应归 `hub/editing/`，但依赖 Node 生态与 `Tool/` 只放 Python 的习惯冲突，落地前先定依赖归属。
4. `skills-ref/` 是删了 `.git` 的 shallow clone 快照，不随上游更新；若转正为 Skill 需按四桶判定树重新裁剪。

## 事故与纪律

- **两个结论被登录实测推翻**：上一轮"弹幕拿不到明文""无字幕轨、口播全文拿不到"，根因是把**权限屏蔽**当成**资源不存在**。教训：接口返回空先排除登录 / 权限因素，再下"不存在"的结论。
- **取证守住预算**：三段合计约 24 分 30 秒，在 30 分钟内；未下载视频流（故无口播全文，只取到 AI 字幕）。

## 过程

原始过程日志（2026-12-13 装机、首渲、skills 落地、三轮取证）已下移 [`log.md`](log.md)，不回改。
