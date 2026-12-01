---
name: h3-edit
description: 图生图（锚图 + 编辑提示词 → 图）的原子管线与对照实验台，底座 MiniMax-H3-Image。双通道：single 单图编辑 4K 精修（≈9.7 积分，默认）、multi 多图参考编辑（图1+图2 参考）。锚固定、一条只改一个变量，实跑落任务号、prompt 快照、实扣与度量。
---

# h3-edit · 锚图 + 编辑提示词 → 图（MiniMax-H3-Image）

**只跑一步**：锚图 + 一段编辑提示词 → 一张 png；不拼图、不接视频链、不批量刷。全部价值在**对照**——锚不动，只有目标变量在变，看「只改该改的」边界落在哪一档。
位置 `Skill/hub/generation/workflow/image-to-image/`；**不是第二个网络出口**，提交转发给 `runninghub/scripts/runninghub_app.py`。

## 通道（写死）

| 通道 | webappId | 节点 | 单价（实测 2026-12-01） |
| --- | --- | --- | --- |
| `single`（默认） | `2124664476476731393` H3 单图编辑·4K精修 | 锚 `501:image`／提示词 `644:value` | 9.69 积分／张 |
| `multi` | `2124387543985778689` H3 多图参考·三张图 | 图1 `501:image`／图2 `502:image`／图3 `503:image`／提示词 `644:value` | 12.92 积分／张（chargedPoint） |

两通道均只暴露 image+prompt（multi 为 3 图位），seed／步数全在图内不可调；输出放大（single 2160×3840、multi 3360×5024）。multi 三图必填：`--anchor` 图1 + `--ref` 图2 + `--ref2` 图3。
已验证未接入：Sigma `2120316002675286017`（18.87，单图）、多图编辑 `2120378135433801730`（2 图位，未实测价）。

## 两条命令

```bash
P=Skill/hub/generation/workflow/image-to-image/h3-edit
python $P/scripts/run.py --channel single --id A-V1-近 --group A-V1 --var 景别 --level 近景 \
  --anchor Log/<轮次>/anchors/A-scene.png --prompt-file Log/<轮次>/prompts/A-V1-近.txt \
  --out Log/<轮次> --budget 600
python $P/scripts/run.py --channel multi --id M-V1-换发 --anchor <图1> --ref <图2> --ref2 <图3> \
  --prompt-file Log/<轮次>/prompts/M-V1-换发.txt --out Log/<轮次> --budget 600
python $P/scripts/measure.py --run Log/<轮次>/runs/A-V1-近
```

## 记录契约

`runs/<id>/`：`anchor.png`、`ref.png`／`ref2.png`（multi 才有）、`prompt.txt`、`out.png`、`run.json`、`metrics.json`。
`run.json` 必含 `id/group/variable/level/ts/channel/webapp/params/prompt_sha1/anchor_sha1/ref_sha1/ref2_sha1/task_id/charged/files[]/status`；缺 `task_id` 或 `charged` 作废。

## 铁律

单变量（一条只改一个维度）／锚不换（同组逐字节一致）／一条一账（不并发）／先量后看（先 `metrics.json` 再看图）／失败也是结果（写成边界点，不重跑）。
