# RunningHub 通道注册表

## `2086547118222827522` MiniMax H3 FL2VA 优化版（首尾帧）

| 项 | 值 |
|---|---|
| 类型 | AI App（`/task/openapi/ai-app/run`，webappId） |
| 实测扣费 | **16.66–43.52** 分/条（2026-12-05 慢跑 256s 实扣 43.52，按时长浮动上限高；按 `chargedPoint` / 余额差对账） |
| 输出 | 768×416 / 24fps / 5.17s / 带 AAC 音轨 |
| 可用时长 | 4–15s（`duration_seconds` FLOAT） |
| 参数位 | **`6:image` 首帧 / `4:image` 尾帧（实测 2026-12-05 异锚验证，与直觉相反）** / `7:duration_seconds` / `7:aspect_ratio`（auto/21:9/16:9/4:3/1:1/3:4/9:16）/ `8:prompt` |
| 已验用途 | v5 阶段2 事件卡 e3（首尾同锚）；e3-seg1-A 回程段（托腮→写字）动作自然、侧脸不崩（768×416 画质偏软） |

注：价格无公开渠道，报价接口 `/api/workflow/webapp-price-estimate` 需 web 登录态，只能实扣对账。

## `2120361697063030785` 图像编辑+换装+换姿势 MiniMaxH3 Image edit（图生图·关键帧）

| 项 | 值 |
|---|---|
| 类型 | AI App（`/task/openapi/ai-app/run`，webappId） |
| 实测扣费 | v1 82s→**12.75** 分/张；v2 144s→**24.14** 分/张（按时长计费随 GPU 跑时浮动，按 `chargedPoint` / 余额差对账） |
| 输出 | 1920×1088（实测 `aspect_ratio=16:9 (Widescreen)` + `megapixels=2`） |
| 可用比例 | 1:1 / 2:3 / 3:2 / 3:4 / 4:3 / 9:16 / 16:9 / 21:9（`68:aspect_ratio` COMBO） |
| 参数位 | `45:image` 图片1 / `66:image` 图片2 / `43:value` 提示词 / `68:aspect_ratio` / `68:megapixels`（0.1–16 FLOAT，目标总像素） |
| 已验用途 | v5 关键帧 kf-chinrest「托腮看窗外」（首尾帧流程前置定帧）：动作、身份成立；


