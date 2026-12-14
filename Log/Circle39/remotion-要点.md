# Remotion 要点（Circle39 · 从官方 skills 与实测里摘）

> 来源：`skills-ref/`（`github.com/remotion-dev/skills`，与 remotion 4.0.549 同版本）。
> 教程（B 站「Remotion教程：从装skill到案例实操」）讲的就是这套东西：装 skill → 写 React 时间轴 → 渲 MP4。

## 一、心智模型

- 画面 = React 组件，时间 = 帧号。没有时间轴 UI，`frame` 就是唯一的时间变量。
- `useCurrentFrame()` 拿当前帧，`useVideoConfig()` 拿 `fps / durationInFrames / width / height`。
- 秒与帧的换算一律 `秒 * fps`，不要把 fps 写死成 30。

## 二、四条硬规则（官方 skills 里标了 MUST/禁）

1. 动画只能由 `useCurrentFrame() + interpolate()` 驱动。CSS `transition`/`animation`、Tailwind 动画类**渲染不出来**，必须改成帧驱动。
2. `interpolate()` 写在 JSX 的 style 里（内联），不要先算成变量：Studio 才能把它当关键帧编辑器。
3. 用 CSS 简写属性 `scale` / `translate` / `rotate`，不要拼 `transform: "scale(...)"` 字符串。
4. `useCurrentFrame()` 放在最小需要它的组件里；否则整棵树每帧重渲。

## 三、组件选型

| 需求 | 用 |
| --- | --- |
| 图片 | `staticFile()` + `<Img>` / `<CanvasImage>` |
| 视频 / 音频 | `@remotion/media` 的 `<Video>` / `<Audio>` |
| GIF / APNG / WebP | `<AnimatedImage>` |
| 字幕 | `remotion-captions` 技能（逐字高亮 / SRT 导入） |
| 多场景 | `Sequence` + `series`，时长用 `calcMetadata` 动态算 |
| 参数化 | Composition 的 `defaultProps` + zod schema，渲染时 `--props` |
| 像素级效果 | `@remotion/effects`（vignette/blur/glow/lut…），别用 CSS 近似 |
| 3D / 地图 / Lottie | `3d.md` / `remotion-maps` / `@remotion/lottie` |

## 四、渲染

```powershell
npx remotion compositions
npx remotion render <ID> out/video.mp4
npx remotion still  <ID> out/f.png --frame=75
npx remotion render <ID> out/frames --frames=0,30,90 --image-format=png
```

- 必带 composition ID，否则会弹交互选择器（非交互终端直接失败）。
- 默认用 Remotion 自带的 Chrome Headless Shell（首次渲染自动下载 131MB），**不要**随手 `--browser-executable`。
- 透明通道视频需要单独参数，见 `remotion-render/transparent-videos.md`。

## 五、本机实测（2026-12-13，Windows / Node 24.21 / npm 11.19）

- 官方源直连够用：`npm install` 241 包 3 分钟；Headless Shell 131MB 下载成功（教程里的"下载失败"坑本机没踩到）。
- 中文：无头 Chrome 直接用系统 `Microsoft YaHei`，无豆腐块，不需要 `@remotion/google-fonts`（但 Google Fonts 在墙内不稳，本机建议走系统字体或本地字体）。
- 默认输出 `yuvj420p`（full range）：要与既有 ffmpeg 流水线（yuv420p）拼接时需显式转色或 `--color-space=bt709`。
- npm 11 默认不跑依赖的 postinstall（esbuild 收到 warning），实测不影响打包与渲染。

## 六、和本仓工艺的关系（判断，未验证）

- Remotion 是**剪辑/合成类**工具（同输入重跑结果唯一），按 `Skill/README.md` 铁律应归 `hub/editing/`；但它依赖 Node 生态，与 `Tool/` 只放 Python 工具的习惯不同，落地前要先定依赖归属。
- 它真正的增益不在"再做一次 ffmpeg 拼接"，而在**需要像素级精确的图层与字幕**（字幕逐字高亮、数据动画、画中画排版）——这些用 ffmpeg 滤镜链做很痛。
- 如果要用它替 `bin/v3` 的序列拼接，等于把 TVB 的"纯结构拼接"换成"逐帧重编码"，与 Circle38 定下的工艺原则冲突，需要用户点头。
