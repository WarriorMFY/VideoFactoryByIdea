# TVB · treeVideoBuilder v3

树型结构工艺法的 v3 专项优化版：后端拆分 `tvb/` 包（10 业务模块，分层单向依赖），前端拆分为原生 ES Module（`js/` 九模块），
落实《树型结构工艺法-需求稿.md》：节点 = 一组关键帧（生成即追加、同时只启用一帧；启用帧 = 素材帧集合第一帧）、子关键帧只能经「关键帧派生」（父关键帧图生图，做镜头变化）、视频参考图只从自身素材帧集合选、DFS 递归合成、统一四段式通道卡。
所有生成动作必须经后端任务系统 → RunningHub 真实通道，预算硬闸 500 积分。

## 启动

```powershell
cd Log/Circle38/bin/v3
python server.py 8899
# 打开 http://127.0.0.1:8899/
```

- 纯 stdlib（http.server + urllib），无第三方依赖；Python 3.12
- ffmpeg 通过 `Tool/ffmpeg.py` 寻址；画布归化 768×416 / 30fps
- 凭证：环境变量 `RUNNINGHUB_API_KEY` 优先，否则读
  `Skill/hub/generation/runninghub/credential.txt`（只读数据，不 import Skill 代码）

## 后端结构（tvb/ 包，单向依赖）

```
server.py          薄入口：清洗 job 里的 apiKey，main(port)
tvb/config.py      路径常量 / 画布 / 预算 / 通道文件
tvb/store.py       状态持有：tree.json / ledger.json / jobs / 原子落盘
tvb/channels.py    通道注册表：校验、默认通道、三栏统一判定（比例以 flf 为准绳）
tvb/rh.py          RunningHub 客户端：post/get/remain(15s 缓存)/upload/download
tvb/jobs.py        任务队列（2 线程）：spend_guard 预算硬闸、STOP、失败回写
tvb/media.py       ffmpeg 媒体层：归化 / concat / 精确裁切 / 抽帧 / 画幅对齐 / 接缝诊断
tvb/runners.py     生成运行器：run_t2i / run_i2i / run_flf（真实通道提交）
tvb/compose.py     DFS 递归合成器：多子多级插槽融合 → output/final.mp4
tvb/api.py         HTTP：静态（Range/206）+ 全部 JSON API
tvb/context.py     单例装配：STORE / REG / RH
```

## 前端结构（js/ 原生 ES Module）

```
js/main.js          装配：事件编排、视图分流、顶栏实时、初始同步
js/core.js          状态 / API / 选择 / 画幅判定（唯一共享层）
js/scene.js         预演画布（缺成片时的"非成片"占位）
js/tree-view.js     全局树结构图：根左向右、双击进节点、图标=关键帧
js/compose-view.js  DFS 预演 / 成片播放 / 合成导出（seamcheck 接缝诊断）
js/global-room.js   全局页左侧抽屉栏（合成播放/通道配置/全局约束）+ 通道配置三栏位、画幅准绳
js/node-view.js     单节点页：左侧关键帧列表 + 帧页 / 视频页两 tab
js/channel-cards.js 统一四段式通道卡 + 运行/挂载/对齐
js/modals.js        开插槽（插槽定位预览）/ 新建根 / 级联删除
```

## 工艺纪律（需求稿落实）

| 纪律 | 实现 |
| --- | --- |
| 节点 = 一组关键帧 + 启用一帧 | `keyframes` 列表 + `activeKeyframeId` 唯一启用指针；启用帧 = 素材帧集合第一帧（同一文件引用）；`run_flf` 要求启用帧素材集合非空，缺帧明确拒绝（不扣费） |
| 根节点关键帧：文生图 / 本地挂载 | `run_t2i` 仅根；`/api/mount` 仅根；落树走 `Store.append_keyframe` 追加进列表（列表为空时首个自动启用，否则不自动切换） |
| 关键帧派生（子关键帧唯一来源） | `/api/run` i2i `mode=keyframe`：校验父启用帧存在；派生 = 在父关键帧基础上做「镜头变化」（同场景/同人物/同装束，仅景别·构图·焦点变化，如 笔尖特写、专注·脸部特写）；产物追加进子节点关键帧列表（不自动切换启用）；不再从父序列抽帧；根节点禁止派生 |
| 素材帧 = 自身关键帧图生图（一次一张） | `/api/run` i2i `mode=material`：参考自身关键帧；提示词必填（空词禁止运行：前端拦截 + 后端前置校验，不扣费）；图1/图2 槽同锚同一文件（不覆盖图2 会带平台默认服装参考图 → 换装跑偏）；`conform_to_spec` 入库对齐后逐张追加进集合；落盘记录详情字段（origin 出处 / prompt 提示词原文 / refs 参考图路径） |
| 提示词唯一来源 = 节点数据（全局提示词已废除） | 每次运行必须显式注入提示词；任何通道空词禁止运行（`/api/run` 前置校验 + 前端拦截，不扣费）；脚本内零提示词文案；通用提示词按钮词来自 prompts.json（配置文件，非脚本硬编码），启用即在提示词输入框末尾追加（界面联动），提交时只有一段字符串 |
| 视频参考图只从自身素材帧集合选 | `run_flf` 按 `meta.refs` 取素材帧（张数 ≤ `refSlots`）；单张=自环同锚，两张=首/尾各一；每张过画幅校验 |
| 关键帧只追加、切换启用 | 一切生成（t2i / i2i-keyframe / 本地挂载）经 `Store.append_keyframe` 追加新帧（初始素材帧 = [自己]，不挤旧帧）；切换启用走 `/api/keyframe-pick`（帧页/视频页按启用帧重导入）；剪辑对齐只更新启用帧（`Store.update_active_keyframe`，素材帧集合重置） |
| 插槽 2–5s 最佳、同级不交叉、可全覆盖 | `/api/child` 与开插槽弹窗双重校验；compose 再校验 |
| DFS 递归合成、多子多级 | `compose.compose_tree` 只做「裁剪 + 顺序拼接」：单段整段满覆盖 → **直通复制源文件（零编码）**；多段/多子 → 一次 filter（trim+concat，无 scale/无 fps/无任何滤镜）。段间规格（宽高/帧率/像素格式/SAR）不一致直接报错，不做静默归一；`seams` 带成片绝对时刻 |
| 合成直接混流 | `media.audio_edit` 按音轨占位裁剪+拼接（缺口补静音），`media.mux_audio` 以 `-c copy` 封装 —— **视频流不重编**；无音轨则保持纯视频直通；结果行标注「含音轨/无音轨 · 直通复制」 |
| 首尾帧通道“语义级锚定” | `channels.json` 的 `seamProfile`（firstResid/lastResid）随注册表下发并在卡片展示；不做后期溶解掩盖 |
| 素材视频集合·占位纪律 | `run_flf` 每次生成入集合（`clips` 逐段含 `start/end`，默认自动接尾占位）；未占位段不进入节点序列（只入集合、可试看）；占位须在 [0,T] 内、互不重叠、时长 ≤ 段实际时长（`/api/clip-place` 校验）；预览黑场填缺口，合成要求 [0,T] 全程占满（缺口报错） |
| 画幅准绳 | 比例/分辨率以 flf 栏为准绳；t2i/i2i 产物入库自动 cover 对齐；选中素材帧不符锁运行（前端预判 + 后端校验） |

## 通道注册表（channels.json · 唯一来源）

生成通道（t2i/i2i/flf）与剪辑通道（align，本地 ffmpeg、零积分、无 webappId）同文件管理。
`channels[].resolutions/aspects/fps` 是界面下拉的唯一来源；`api` 为语义键 → webapp 节点字段；
`valueMap` 为所见值 → API 值；`seamProfile` 为通道残差画像（语义级验收用）。改注册文件后重启生效。

## 通用提示词注册表（prompts.json · 唯一来源）

按通道类别（t2i/i2i/flf）配提示词按钮：`{id,label,prompt,default}`；当前只配 i2i 两个（风格一致默认开 / 固定镜头默认关）。
按钮位于「3 · 提示词」栏内（标题下、输入框上），与输入框界面联动：启用即在输入框末尾追加对应文案（“，”连接）、
关闭即移除；默认开启的按钮输入框初始值即含其文案。拼接只发生在界面——提交给 `/api/run` 的永远是一段字符串
（输入框所见即所传），后端不再按按钮 id 二次拼接；空词判定 = 输入框最终内容为空；脚本内零提示词文案（文案改动只改 prompts.json，重启生效）。

| 通道 | webappId | 说明 | 可用身份 |
| --- | --- | --- | --- |
| t2i 文生图 | 2046794551444119554 | 出根节点锚帧，约 11 积分/张 | 仅根节点 |
| i2i 图生图 | 2120361697063030785（H3）/ 2114585366186516481（Flux3） | 双模式：`keyframe`=子关键帧（参考父关键帧）/ `material`=素材帧（参考自身关键帧，一次一张） | 全部（子节点主用） |
| flf 首尾帧视频 | 2086547118222827522 | 5s≈19–33 积分 / 10s≈30–33 积分；`refSlots=[first,last]`；参考图从自身素材帧集合选 | 全部 |
| align 剪辑·全局对齐 | —（本地 ffmpeg） | 零积分：关键帧 cover 缩放裁切到目标画幅 | 全部 |
| loop 剪辑·自环拓展 | —（本地 ffmpeg） | 零积分：**仅自环段**（复制区间首帧 vs 末帧 64×36 灰度差 `mean ≤ 2.0` 且 `max ≤ 10`，阈值在 `channels.json` 的 `loopGate`）可帧级复制 n 份（2–20）：区间裁切一次 → `-stream_loop -c copy` 复制，总长 = n×区间，且须 `n×区间 ≤ 节点时长`；产物入素材视频集合并自动接尾占位 | 全部 |

## API 摘要

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/state` | 全量状态（nodes/trees+unified/channels/ledger/balance/reserved/stop/composeBusy/final/canvas） |
| GET | `/api/job/{id}` `/api/jobs` | 任务 |
| POST | `/api/boot` | 建根节点 `{name,duration}`（允许多根成林） |
| POST | `/api/child` | 建子节点 `{parentId,name,slotStart,slotEnd}`（后端双重校验：≥0.5s、不交叉、不越界） |
| POST | `/api/chpick` | 通道配置 `{rootId,kind,channelId,resolution,aspect[,fps]}`（按通道能力校验） |
| POST | `/api/run` | 跑通道 `{nodeId,channel,prompt,duration?,count?,mode?,refs?}`（prompt 必填，空词禁止运行；i2i: mode=keyframe/material；flf: refs=素材帧索引数组；前置校验 + 预算硬闸） |
| POST | `/api/at-frame` | 只读引用：抽节点序列指定时刻帧（插槽定位预览；384 宽缩略，带缓存，不拷贝）`{nodeId,t}` |
| POST | `/api/mount` | 本地挂载（仅根，零积分）：追加为新关键帧（不自动切换启用） |
| POST | `/api/keyframe-pick` | 切换启用关键帧 `{nodeId,keyframeId}`：校验后切换启用指针，帧页/视频页按新启用帧重导入 |
| POST | `/api/align` | 剪辑对齐（零积分）：只作用于启用关键帧，对齐后其素材帧集合重置 |
| POST | `/api/mount-audio` | 本地挂载音轨（零积分）：`{nodeId,dataUrl}`（≤200MB）或 `{nodeId,path}`（仅限仓库内）→ 落盘 `clips/<node>/mounted-audio-*.ext`，入素材音轨集合并自动接尾占位 |
| POST | `/api/audio-place` | 素材音轨占位编辑 `{nodeId,index,start,end}` / `{clear:true}`：区间须在 [0,T] 内、互不重叠、时长 ≤ 段时长（不拉伸） |
| POST | `/api/loopcheck` | 自环判定（只读 · 零积分）`{nodeId,index,start?,end?}` → 首尾灰度差画像 `{mean,max,over20,frames}` + 是否过 `loopGate` |
| POST | `/api/repeat` | 剪辑·自环拓展（零积分）`{nodeId,index,factor,start?,end?}`：非自环/倍数越界/超节点时长一律拒绝且不产物 |
| POST | `/api/node-video` | 节点序列预览（按占位编排：占位段裁到 [start,end]、缺口黑场填充，缓存 output/node-*.mp4） |
| POST | `/api/clip-place` | 素材视频占位编辑 `{nodeId,index,start,end}` 或 `{nodeId,index,clear:true}`：区间须在 [0,T] 内、互不重叠、时长 ≤ 段实际时长（不拉伸不定格） |
| POST | `/api/compose` | **DFS 递归合成** `{rootId?}` → output/final.mp4 + seams（绝对时刻） |
| POST | `/api/seamcheck` | 接缝诊断 `{file,times:[s...]}`（64×36 灰度帧间差） |
| POST | `/api/stop` `/api/delete` `/api/reset` | 紧急停止 / 级联删除 / 清空 |

## 数据布局

```
data/
  tree.json      # nodes + trees{picks}
  ledger.json    # budget/spent/entries（以 usage.chargedPoint 为准）
  jobs/*.json    # 任务（apiKey 脱敏为 ***）
  clips/<node>/  # 关键帧 png / 素材帧 material-*.png / 段 mp4 / frames/at-<kf>-*.png（插槽预览抽帧缓存，按关键帧隔离）
  output/final.mp4 + final.meta.json（treeId/seams/engine=dfs/duration）
  output/node-<id>-<hash>.mp4  # 节点序列缓存（hash 按启用关键帧隔离）
  tmp/           # 归化中间件（唯一后缀，允许并发，concat 列表用完即删）
```

## 硬闸与安全

- `spend_guard`：`spent + 在途预留 + est > budget` 直接拒绝；`stop=on` 拒绝一切新任务（三通道统一返回 `{ok:false}`，HTTP 200）
- 提交前落 `remainBefore`，完成后按 `usage.chargedPoint` 记账；平台侧取消/过期（`query` 返回 1004）连续两次即判 FAILED，不空转到超时
- 静态文件 HTTP Range/206 + HEAD；路径穿越用 `commonpath` 防护；HTML/JS/CSS no-store
- 合成互斥锁：同一时刻只允许一个 compose（跨标签页按钮同步置灰）；合成成功后按钮即时恢复可二次点击

## UI 语义备忘

- 合成播放口始终展示**当前树的整树 DFS 成片**（与选中节点无关）；单节点序列在单节点页「视频」tab
- 全局页左侧抽屉栏：最左缘竖向把手（合成播放 / 通道配置 / 全局约束），点把手从左侧滑出对应抽屉（内部 = 原控制室区块），再点收起；同一时刻只展开一栏，全部收起时树结构图占满；默认展开「合成播放」（内存态）
- 全局参数区：仅画幅准绳（取自首尾帧视频通道配置）；全局提示词概念已废除，提示词由各通道卡片在每次运行时注入（空词禁止运行）
- 树操作区：「进入节点 →」短文案（title 带节点全名，不换行不撑破树面板）
- 开插槽弹窗：非法插槽时预览图**变暗（dim）但不清空**，caption 显示「插槽非法 · 预览冻结」；合法时用父序列真实 at-frame 抽帧，仅作插槽定位示意（子关键帧不再引用这些帧）；子节点 = 父关键帧的一次「关键帧派生」（镜头变化）
- 左侧关键帧列表（单节点页固定竖条，可 ◀ 收起）：条目 = 缩略图 + 「启用」角标（当前启用帧）+ 「N帧·M段」徽章；顶部虚线「＋ 新建」打开新建关键帧弹窗（子节点 = 「图生图·关键帧派生」卡；根节点 = 文生图 + 本地挂载两张卡）；点击生成 → 弹窗关闭 → 列表插入「生成中」条目（spinner，完成前点击无效，不自动切换启用；成功转正、失败移除）；点击条目 = 切换启用关键帧 → 帧页与视频页整页重导入
- 帧页右栏通道卡（缩略条收起态）：第一张 = 「图生图 · 素材帧」（参考自身启用关键帧，追加素材帧的唯一入口；提示词必填空词禁止运行），第二张 = 「剪辑 · 全局对齐」；关键帧生成入口唯一 = 左侧「＋ 新建」弹窗（子节点 = 「图生图·关键帧派生」卡；根节点 = 文生图 + 本地挂载）
- 素材帧集合区：启用关键帧固定居首（同一文件引用、边框高亮），其余由「图生图 · 素材帧」卡逐张追加（i2i `mode=material`，一次一张，入库自动对齐视频画幅）；卡片右下角「详情」悬停浮层 = 出处 / 提示词原文 / 本地地址 / 参考图地址（旧数据无记录显示「—」，行结构可拓展）
- 视频页参考图网格：点选素材帧（1–2 张，上限 = 通道 `refSlots`），选中序号即槽位顺序；选中帧画幅不符准绳 → 锁死运行报红
- 通用提示词开关：位于图生图卡「3 · 提示词」栏内（标题下、输入框上，prompts.json 驱动，默认态来自 `default`）；按钮与输入框界面联动——开启即在输入框末尾追加文案、关闭即移除；开关状态为内存态（重渲染保持、刷新恢复默认，输入框初始值 = 已开启按钮的文案）
- 素材视频集合区（视频页下方，对照素材帧集合）：每段缩略悬停预览 + [start,end] 占位编辑 + 占位/清除，右下角「详情」悬停浮层同素材帧（出处/提示词/本地地址/参考图地址/首尾一致性）；新生成段自动接尾占位；未占位段置灰 chips（点击试看，不进入节点序列），试看中显示「⏹ 返回序列」；播放器段 chips 按占位时间序，点击跳转段起点
- 剪辑·自环拓展卡（视频页第二张，本地 ffmpeg 零积分）：源段下拉 + 复制区间 [a,b]（默认整段，段内秒）+「检查区间」（`/api/loopcheck` 只读判定，按 `file|a|b` 缓存）→ 自环绿字 / 非自环红字且运行按钮置灰 + 总倍率 n（2–20）实时回显「源区间 × n = 总长」；产物不扣积分、不改源段，只追加新段
- 音轨页（单节点第三页，与视频页同构）：左「全局音轨播放口」（已占位段按 `start` 顺序连续播放、chip 跳段、进度条 seek、空态 ▶ 置灰）+ 右「本地挂载 · 音轨」卡与「音频生成通道（暂留空）」+ 下「素材音轨集合」（波形卡 + 时长 + 占位编辑/清除 + 详情）；数据来自节点投影 `audios`（段结构同 clips）；音频生成/剪辑通道待接入

## 已知边界

- 模型输出段长略长于标称（5s→5.12s）：段文件入集合保留完整时长（试看可看全段）；节点序列按占位编排 trim 到 [start,end]，尾部超出部分丢弃（不拉伸不定格）；段实际短于占位时合成报错「序列不足」（不补帧、不静默定格）
- 旧树（单关键帧结构）启动时由 `Store._migrate` 迁移为 `keyframes[0]` 并自动启用（实测 n12/n13/n18/n19 全部无损保留）；子节点无关键帧时需先经「＋ 新建」派生（参考父关键帧），v3 的 flf 纪律会拦截无素材帧集合的运行
- 「生成中」关键帧条目是界面内存态（不落盘）：生成期间刷新页面条目消失但任务继续，完成后刷新可见新帧（不自动启用）
- 关键帧删除本期不做（列表只增不减）
- i2i 两个通道已接运行器，但真实节点参数（参考图槽位）以渠道页面为准，首次运行请小段验证
- 关键帧/素材帧入库自动 cover 对齐（`conform_to_spec`），旧图不追溯；旧素材帧可点「剪辑·全局对齐」重建（会重置集合）
