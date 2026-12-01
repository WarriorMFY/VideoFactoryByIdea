---
name: stage-00-fetch
description: 把一条分享链接、http 直链或本地文件取成本地统一格式的源片（H.264 mp4，≤720p、≤120s），供切段使用。当源片还在网上、或手头文件格式/时长不适配通道时使用；源片已在本机且格式合规、或需要登录才可看的会员片与直播流时不适用。
---

# ⓪ 取源
一切下游阶段都只认 `src/<vid>/src.mp4` 这一份文件。本阶段只解决「片从哪来、多长、什么规格」，不碰内容。

## 步骤

1. **判定来源**：本地文件直接复制；`http(s)` 且后缀是视频则当直链流式下载；其余（`b23.tv` 短链、`bilibili.com/video/...`、`youtu.be/...`）交给 `yt-dlp`。
2. **取片**：`python scripts/fetch.py <url|path> --work <循环目录>`。页面类先选 `height<=720` 的 H.264 视频流，再带音频流合并成 mp4。
3. **探元**：用 ffmpeg 头解析 fps／宽高／时长写进 `meta.json`（本机无 ffprobe，脚本内自解）。
4. **截长**：超 `--max-secs`（默认 120s）时从 0 秒流拷贝截前段，原始时长记 `truncated_from_s`，**不静默丢**。
5. **交接**：把 `vid` 与 `src` 路径交给 `stages/01-segment/`，段表 `source` 字段写相对路径。

## 判据

| 项 | 值 | 理由 |
| --- | --- | --- |
| 分辨率 / 时长上限 | 720p（可 `--quality 1080`）、120s | 与生成端 0.6MP 同量级；超长部分这段链路用不上 |
| 编码 | H.264 + AAC 的 mp4 | 下游 cv2 与 ffmpeg 都不挑，h265/av1 兼容性差 |
| `vid` | 规范 id 的 SHA1 前 8 位 | 短链与长链落到同一目录，重跑不打架 |

## 通过线

- `src.mp4` 能解出 fps 与时长、宽高非 0；`duration_s` 与播放器读到的一致（±0.2s）。
- 被截断的片子，`truncated_from_s` 有值且大于 `max_secs`。

## 产物

`<work>/src/<vid>/src.mp4`、`<work>/src/<vid>/meta.json`。stdout 打一行「vid 尺寸 时长 体积 来源类型」，直接贴进循环记录。依赖 `Tool/_deps/yt-dlp.exe`（PyPI 版对 B 站失效，须独立 exe）与 `Tool/_deps/imageio_ffmpeg` 的 ffmpeg。

## 边界

- **要登录/大会员的片**：不追，本阶段不带凭据；直播流、DRM、人机验证一律报错退出，不重试不绕。
- **直链有时效**（B 站 `deadline` 参数）：拿到就下，别存着。
- **本地文件是 h265/av1**：只复制不转码；下游解不开时先自行转一道，不在这里加分支。
- **流拷贝截断落在最近关键帧**：实测 +0.1s 内，不要把 `max_secs` 当精确切点。
