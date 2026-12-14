# bin/remotion · 本地 Remotion 实测工程（Circle39）

用代码（React + TypeScript）描述画面与时间轴，由 Remotion 逐帧渲染成 MP4/PNG。本工程只为验证「装得上、渲得出、可参数化」，不是一个生产项目。

## 重建

```powershell
cd Log/Circle39/bin/remotion
npm install          # 约 3 分钟，241 个包；node_modules 不入库
```

## 常用命令

```powershell
npx remotion compositions                            # 列出 Composition（ID/帧率/尺寸/时长）
npx remotion render TitleCard out/title-card.mp4     # 渲染整片（必带 composition ID）
npx remotion still TitleCard out/title-f75.png --frame=75
npx remotion still TitleCard out/props.png --frame=75 --props=./props.json
npx remotion studio                                  # 起 Studio 预览（默认 3000）
```

> JSON 参数一律走 `props.json` 文件，禁止在 PowerShell 里内联 JSON（转义会翻车，Circle38 已付过学费）。

## 文件

| 文件 | 作用 |
| --- | --- |
| `src/index.ts` | `registerRoot` 入口 |
| `src/Root.tsx` | 注册 `<Composition>`：`TitleCard` 1280×720 / 30fps / 150 帧（5s） |
| `src/TitleCard.tsx` | 标题卡：`spring` 入场、细线展开、副标题浮起、末段整体淡出 |
| `props.json` | 参数化示例（title / subtitle / tag） |

## 实测（2026-12-13）

- `npm install`：241 包 / 3 分钟，官方源直连可用。
- Chrome Headless Shell（131MB）由 `remotion.media` 自动下载成功，**本机无需 `--browser-executable`**。
- `render`：150 帧约 40 秒，产出 `out/title-card.mp4` 254KB；`5.00s / 1280×720 / h264 High / 30fps / yuvj420p`。
- `still` 与 `--props` 均正常；中文（Microsoft YaHei）在无头 Chrome 下渲染正常，无豆腐块。
- 注意：默认编码输出 `yuvj420p`（full range）。若要与 `bin/v3` 那套 ffmpeg 拼接流水线对齐，需加 `--color-space=bt709` 或渲染后转 `yuv420p`。
