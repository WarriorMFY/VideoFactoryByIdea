# Circle38 · v3 重构过程日志（2026-12-06）

> 本文件记录 v2 → v3 专项重构当日现场。时间约为本地时钟，如实记录，不回改。

## 任务

用户指令：v2 全量复制到 `bin/v3`，以资深架构师身份重构前后端全部脚本，必须落实《树型结构工艺法-需求稿.md》；其他目录不动；时间驱动 1 小时（16:41:50 起，不早于 17:41:50 结束）。

## 过程（按时序）

1. 16:41–16:50 v2 → v3 robocopy /E 全量复制（357MB 含 data/tmp 缓存），通读 v2 前后端与 tvb 包。
2. 16:50–17:00 架构落地：后端 tvb 包 10 业务模块（config/store/channels/rh/jobs/media/runners/compose/api/context 单向依赖）；前端 js/ 九模块 ES Module 装配；channels.json → v3 注册表；README 重写。
3. 17:00–17:05 API 冒烟 + 两轮浏览器 E2E 修复（tree-actions 换行、room-title 竖排、通道卡留白、弹窗破图、残差小数、旧产物警告）。
4. 17:05–17:12 事故处理 + 终轮复验（见下）。

## 事故记录（重要 · 如实）

- **16:58:51 误提交真实任务**：验证 STOP 拦截时 PowerShell 内联 JSON 转义失败（`-Body "{\"on\":true}"` 被解析成位置参数），`/api/stop` 未执行而随后的 `/api/run`（n12, flf, 5s）真实提交成功。
  - job `jfd4e6a9072` / 平台 taskId `2129500815482900482`；预算预留 est=50（remainBefore 11502.67）。
- **17:03 止损**：用 Python 脚本（规避 PowerShell 转义）调 `POST /task/openapi/cancel` `{apiKey,taskId}` 返回 code=0 success。
  - cancel 后 `/openapi/v2/query` 返回 `errorCode=1004 Task not found` → **暴露轮询容错缺口**：runners 只识别 SUCCESS/FAILED，会空转到 30min 超时并长期占用在途预留。
- **修复**：`runners._submit_and_wait` 增加 1004 连续两次判定失败（防提交初查延迟误伤）、`CANCELED` 状态识别；job 手工标 FAILED（重启后无轮询线程管理）。
- **后果核验**：balance 11502.67 与取消前 remainBefore 完全一致 → **零扣费**；n12 仍 3 clips（未追加第 4 段）；ledger spent 217.42 未变（10 条）；reserved 归零。
- **教训**：一切会触发真实扣费的 API 验证必须走脚本文件（python urllib），禁止 PowerShell 内联 JSON；验证 STOP 应先查 `/api/state.stop` 再提交任何 run。

## 终轮复验（17:05–17:12，全部通过）

- STOP 拦截三通道（t2i/i2i/flf）：stop=on 时全部 `{ok:false,"紧急停止已触发"}` HTTP 200。
- 浏览器 E2E A–E：合成口语义文案（整树 DFS）、合成按钮成功后可二次点击、全局参数「保存提示词」按钮+回执、树操作「进入节点 →」短文案不换行、console 0 报错。
- 新建根→级联删除链路：创建自动选中、合成口切空树、删除弹窗列出级联范围、删除后回落剩余树，原树数据零变化。
- 空树文案 bug：隐藏的 #final-video 在 removeAttribute(src)+load() 时异步 timeupdate 覆盖预演文案 → 监听器增加 hidden 守卫，复验稳定显示「预演（非成片）」。
- 交互二轮（用户要求不干等、继续优化）：
  · 帧图灯箱（点关键帧/首尾帧/插槽预览放大，点遮罩或 Esc 关闭）；
  · 键盘：全局页 Enter 进节点、单节点页 Esc 返回全局（弹窗/灯箱优先，互不误触）；
  · 内联 SVG favicon；树节点悬停 title 汇总（时长/插槽/关键帧/段数/操作提示）；
  · 开插槽弹窗自动聚焦名称框 + Enter 直接创建；全局参数折叠（卡片更紧凑）；
  · toast 停留时长随文案长度自适应（长错误 6s）；runChannel 成功后显式恢复按钮（不依赖重渲染时机）。
  · 视频页段 chip 点击跳转（段起点 seek + 播放，验证 5.000/15.000 精确对齐）；树内无成片时合成按钮禁用并 title 说明原因。
  · 浏览器复验 v=34/36 全部 Pass，console 0 报错。
- 后端补强：`/api/child` 插槽 ≥0.5s 下限（与前端双重校验）；`channel_overrides` 分辨率回退用 prm 原值；state_json 的 RH.remain() 移出状态锁；spend_guard 拒绝统一 200 化。
- 全 JS `node --check` 通过；全 py `py_compile` 通过。

## v3 相对 v2 的改动清单（摘要）

- 后端：tvb 包化（10 业务模块）、channels.json v3 注册表（三栏 + seamProfile 残差画像）、DFS 递归合成 seams 带绝对时刻、at-frame 只读抽帧、node-video 序列缓存、cancel/1004 容错、spend_guard 200 化、锁外取余额。
- 前端：js/ 九模块（main/core/scene/tree-view/compose-view/global-room/node-view/channel-cards/modals）、统一四段式通道卡、单节点页两 tab、全局树图双击进节点、开插槽真实抽帧预览+非法冻结、级联删除说明、紧急停止按钮、60s 静默同步。
- 数据：沿用 v2 的 tree.json/ledger.json（n12 根 25s + n13 子插槽 8–13s），未重建、未扣费。
