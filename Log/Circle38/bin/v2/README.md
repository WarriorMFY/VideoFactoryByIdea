# TVB · treeVideoBuilder v2

树型构建工艺软件的 v2 交付版：前端（index/app/style）+ 后端（server.py）+ 数据目录 `data/`。
所有生成动作必须经后端任务系统 → RunningHub 真实通道，预算硬闸 500 积分。

## 启动

```powershell
cd Log/Circle38/bin/v2
python server.py 8899
# 打开 http://127.0.0.1:8899/
```

- 纯 stdlib（http.server + urllib），无第三方依赖
- ffmpeg 通过 `Tool/ffmpeg.py` 寻址（自动找 `Tool/_deps/imageio_ffmpeg/binaries/ffmpeg-*.exe`）
- 凭证：环境变量 `RUNNINGHUB_API_KEY` 优先，否则读
  `Skill/hub/generation/runninghub/credential.txt`（只读数据，不 import Skill 代码）

## 通道注册表（channels.json · 唯一来源）

两类通道同一注册文件管理：**生成通道**（t2i/i2i/flf 三栏位）与**剪辑通道**（align，本地 ffmpeg、零积分、无 webappId）。三栏位的通道下拉与每栏的参数选项（图片通道：分辨率/比例；视频通道：分辨率/比例/帧率），以及剪辑通道的分辨率/比例选项，全部来自 `channels.json`，前后端不硬编码：

- `channels[].id/kind/label/webappId`：通道身份；`webappId=null` 为预留（可选中，运行会被明确拒绝）
- `resolutions / aspects / fps`：该通道允许的参数选项（界面下拉的唯一来源）；图片通道不写 `fps` 字段（无帧率参数）
- `api`：语义键 → webapp 节点字段（如 `aspect → 18:aspectRatio`）
- `valueMap`：所见参数值 → 通道 API 值（如 Flux3 的 `16:9 → 16:9 (Widescreen)`）

联动规则：每棵树独立保存 `picks`（三栏所选通道 + 各自参数）。**全局参数只保留全局提示词**（对所有通道生效、始终可编辑）；分辨率/比例/帧率不再在全局重复，由各栏按各自通道能力选择。**比例以首尾帧（视频）栏为准绳**：run 时 t2i/i2i 强制取 flf 栏已选的比例（值不在该通道选项内如 `auto` 除外），判定同步按生效值比较，保证锚帧/关键帧与成片比例一致、接缝不变形。三栏齐选且每个参数在「拥有它的所有栏」上取值一致时，状态提示显示「三栏参数已统一」（帧率只由首尾帧栏决定，图片通道无此参数）。run 取参：该栏 picks 优先，旧树缺参数时回退历史全局字段。改注册文件后重启 `server.py` 生效。

## 通道（固定三类，具体下拉以 channels.json 为准）

| 通道 | webappId | 说明 | 可用身份 |
| --- | --- | --- | --- |
| t2i 文生图 | 2046794551444119554 | 1k 最低档，出根节点关键帧（素材帧集合第一帧），约 11 积分/张 | 仅根节点 |
| i2i 图生图 | 2120361697063030785 / 2114585366186516481 | 单图参考（api.first）：mode=keyframe 子关键帧=参考父关键帧；mode=material 素材帧=参考自身关键帧（一次一张，入库自动对齐视频准绳） | 根（仅 material）/ 子（两种） |
| flf 首尾帧视频 | 2086547118222827522 | 5s≈19–33 积分 / 10s≈30–33 积分，输出 768×416；参考图只从本节点素材帧集合选，槽位 refSlots=[first,last]，第 1 张→首帧槽、第 2 张→尾帧槽，单张=自环同锚 | 全部 |
| align 剪辑·全局对齐 | —（本地 ffmpeg） | 零积分：关键帧 cover 缩放裁切到目标画幅（分辨率/比例默认取视频通道全局值）；对齐=关键帧变更，会重置素材帧集合 | 全部 |

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/state` | 全量状态（nodes/trees/ledger/balance/budgetLeft/reserved/stop/composeBusy/final + 通道注册表 channels + 每棵树 picks/unified） |
| GET | `/api/jobs` `/api/job/{id}` | 任务列表/单任务 |
| POST | `/api/boot` | 建根节点 `{name,duration}`（每棵树独立全局参数） |
| POST | `/api/child` | 建子节点 `{parentId,name,slotStart,slotEnd}`（插槽不可交叉） |
| POST | `/api/gp` | 改全局提示词 `{rootId,prompt}`（全局参数只剩提示词；旧页面传入的分辨率/比例/帧率一律忽略） |
| POST | `/api/chpick` | 保存某棵树栏位通道与参数 `{rootId,kind,channelId,resolution,aspect[,fps]}`；参数按该通道能力校验（图片通道无 fps）；`channelId=""` 清空该栏 |
| POST | `/api/run` | 跑通道 `{nodeId,channel,mode?,duration?,count?,refs?,prompt?}` → `{jobs:[...]}`；i2i 的 mode=keyframe/material；flf 的 refs 为素材帧索引数组（张数≤通道槽位，第 1 张→首帧槽、第 2 张→尾帧槽） |
| POST | `/api/frames` | 从节点成片真实抽素材帧（384 宽缩略，带缓存）`{nodeId,step?}` |
| POST | `/api/at-frame` | 旧工艺遗留（界面已不用）：抽节点序列指定时刻帧（384 宽缩略，带缓存，不拷贝存档）`{nodeId,t}` |
| POST | `/api/mount` | 本地挂载：上传本地图片作为根节点关键帧=素材帧集合第一帧（png/jpg/webp dataURL，≤30MB，落盘原文件、同一文件引用不复制）`{nodeId,dataUrl}` |
| POST | `/api/align` | 剪辑通道·全局对齐（本地 ffmpeg，零积分）：当前关键帧 cover 缩放裁切到目标画幅并设为关键帧，返回 `materialsCleared`（被重置的素材帧数）`{nodeId,resolution,aspect,channelId?}` |
| POST | `/api/node-video` | 节点完整序列（多段归化 concat，缓存于 output/node-*.mp4）`{nodeId}` |
| POST | `/api/compose` | 纯结构拼接：根序列 + 子段精确替换插槽区间（子段裁/校验到插槽长，无任何后期溶解）→ `output/final.mp4`（精确根时长） |
| POST | `/api/seamcheck` | 接缝诊断 `{file,times:[s...]}`（64×36 灰度帧间差） |
| POST | `/api/stop` | 紧急停止开关（开=拒绝一切新任务） |
| POST | `/api/delete` `/api/reset` | 级联删节点 / 清空树 |

## 数据布局

```
data/
  tree.json      # 树 + 全局参数 + picks（三栏通道选择，每棵树独立）
  ledger.json    # 账本：budget/spent/entries（以 usage.chargedPoint 为准）
  jobs/*.json    # 任务（payload 中 apiKey 已脱敏为 ***）
  clips/<node>/  # 关键帧 png / 素材帧 png / 对齐图 / 段 mp4
  output/final.mp4
  output/final.meta.json   # 成片归属树/接缝/生成时间（缺失时由当前树自动推导补写）
  output/node-<id>-<hash>.mp4  # 节点完整序列缓存（单节点页播放用）
  tmp/           # 归化与中间件（文件名带唯一后缀，允许并发）
```

## 节点页（两页：帧 / 视频）

- **帧页**：第一排 = 关键帧展示 + 生成通道卡（根：文生图 / 本地挂载 + 对齐；子：仅图生图·参考父关键帧 + 对齐）；第二排 = **素材帧集合**（`materials`，第一帧恒等于关键帧同一文件引用；其余素材帧全部以自身关键帧为参考图图生图生成，一次一张，入库自动 cover 对齐到视频通道准绳）+ 生成素材帧按钮。关键帧任何变更（t2i/挂载/对齐/i2i keyframe）都会重置集合（旧素材帧失效，已花积分不退回）。
- **视频页**：节点序列播放器 + 「通道」区（首尾帧视频卡：参考图从本节点素材帧集合点选，张数由通道 refSlots 决定；选中帧画幅不符准绳 → 锁死报红不可运行；时长 5/10s、生成提示词、运行生成）。参数统一取自全局通道配置。
- 连续性链：父关键帧 →（图生图）→ 子关键帧 →（图生图）→ 素材帧集合 →（视频通道选参）→ 视频段。

## 硬闸

- `spend_guard`：`spent + 在途预留 + est > budget` 直接拒绝提交；`stop=on` 拒绝一切新任务
- 提交前落 `remainBefore`，完成后以 `usage.chargedPoint` 记账，缺失时用余额差补记
- 启动时清洗所有 job 文件中的真实 key
- 静态文件支持 HTTP Range/206 与 HEAD（视频拖动/段条 seek 必需）

## 已知限制

- 素材帧一次只生成一张（不批量）；关键帧变更即重置素材帧集合（旧图不删，但不再入集合）
- compose 目前支持“根 + 1 个子节点”的插槽替换；≥2 个子节点会明确报错（不静默丢段），多子/多级递归待做
- 模型输出段长略长于标称（10s→10.13s）：单节点预览按真实序列时长，compose 按根节点时长精确裁剪
