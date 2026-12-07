"""三通道运行器：t2i 文生图 / i2i 图生图 / flf 首尾帧视频。

共同纪律：
- 提交前完成一切本地校验（关键帧存在、素材帧可选、画幅符合准绳），失败不扣费
- 提交 → 轮询 → 下载 → 落树 → 记账，全部经 jobs 的预算硬闸
- 连续性链：父关键帧 →（关键帧派生·图生图）→ 子关键帧 →（图生图）→ 素材帧集合 →（视频通道选参）→ 视频段
- 参考图一律走引用（父关键帧 / 自身关键帧 / 素材帧集合），不落拷贝；生成图入库前 cover 对齐视频画幅准绳
"""
import copy
import time
from pathlib import Path

from . import config as C
from . import jobs
from . import media
from .channels import ref_slots
from .context import STORE, REG, RH


def channel_overrides(ch, prm, prompt):
    """注册表 api 字段 → webapp 节点字段；valueMap 做所见值→API 值映射。"""
    api = ch.get("api") or {}
    vmap = ch.get("valueMap") or {}
    ov = {}
    if api.get("aspect") and prm.get("aspect") not in (None, ""):
        ov[api["aspect"]] = (vmap.get("aspect") or {}).get(prm["aspect"], prm["aspect"])
    if api.get("resolution") and prm.get("resolution") not in (None, ""):
        ov[api["resolution"]] = (vmap.get("resolution") or {}).get(prm["resolution"], prm["resolution"])
    if api.get("prompt"):
        ov[api["prompt"]] = prompt or ""
    return ov


def _submit_and_wait(j, ch, overrides, out_rel):
    """提交任务→轮询→下载。返回 (charged, before, after, url, usage)。"""
    before = RH.remain()
    j["meta"]["remainBefore"] = before
    nodes = copy.deepcopy(RH.node_info(ch["webappId"]))  # 深拷：防覆盖值回写缓存污染下一次
    for n in nodes:
        k = f"{n['nodeId']}:{n['fieldName']}"
        if k in overrides:
            n["fieldValue"] = overrides[k]
    payload = {
        "apiKey": RH.key(), "webappId": int(ch["webappId"]),
        "nodeInfoList": [
            {"nodeId": n["nodeId"], "fieldName": n["fieldName"], "fieldValue": n["fieldValue"]}
            for n in nodes
        ],
    }
    safe = copy.deepcopy(payload)
    safe["apiKey"] = "***"  # 落盘脱敏：key 不进任何数据文件
    j["meta"]["payload"] = safe
    res = RH.post("/task/openapi/ai-app/run", payload)
    if res.get("code") != 0:
        raise RuntimeError(f"提交失败: {str(res)[:300]}")
    tid = res["data"]["taskId"]
    j["taskId"] = tid
    j["status"] = "RUNNING"
    STORE.job_save(j)
    t0 = time.time()
    lost = 0
    while time.time() - t0 < 1800:
        if jobs.STOP:
            raise RuntimeError("紧急停止：放弃等待")
        time.sleep(10)
        try:
            r = RH.post("/openapi/v2/query", {"taskId": tid}, timeout=30)
        except Exception:
            continue
        st = r.get("status")
        j["progress"] = min(95, int((time.time() - t0) / 6))
        if not st and str(r.get("errorCode")) == "1004":
            # 平台侧任务不存在：被取消或过期。连续两次才判定，防提交刚完成时的查询延迟误伤。
            lost += 1
            if lost >= 2:
                raise RuntimeError(
                    "任务已在平台侧取消或不存在（1004）：停止等待，未取回产物")
            continue
        lost = 0
        if st == "SUCCESS":
            results = r.get("results") or (r.get("data") or {}).get("results") or []
            urls = [it.get("url") or it.get("outputUrl") for it in results]
            urls = [u for u in urls if u]
            if not urls:
                raise RuntimeError(f"无结果: {str(r)[:300]}")
            after = RH.remain()
            usage = r.get("usage") or {}
            charged = usage.get("chargedPoint")
            if charged is None and before is not None and after is not None:
                charged = round(before - after, 2)
            out_abs = C.DATA / out_rel
            RH.download(urls[0], out_abs)
            return float(charged or 0), before, after, urls[0], usage
        if st in ("FAILED", "CANCELED"):
            raise RuntimeError(f"任务失败: {str(r)[:400]}")
        STORE.job_save(j)
    raise RuntimeError("任务超时（30min）")


def _tree_of(node):
    return STORE.state["trees"][node["rootId"]]


def _spec(tree):
    """画幅准绳：视频通道栏的分辨率/比例。"""
    pick = REG.pick(tree, "flf")
    return pick.get("aspect"), pick.get("resolution")


def _guard_frame(path, tree, who):
    sz = media.image_size(path)
    if not sz:
        return
    fa, fr = _spec(tree)
    w, h = sz
    if not media.aspect_ok(w, h, fa) or not media.size_ok(w, h, fr):
        raise RuntimeError(
            f"{who} {w}×{h} 不符画幅准绳（{fr or '—'} · {fa or '—'}）：先用剪辑·全局对齐修正再运行")


def _finish(j, node, out_rel, charged, before, after, note):
    STORE.ledger_add({
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "jobId": j["id"], "nodeId": node["id"],
        "kind": j["kind"], "taskId": j["taskId"], "charged": charged,
        "remainBefore": before, "remainAfter": after, "file": out_rel, "note": note,
    })
    j["charged"] = charged
    j["file"] = out_rel
    j["status"] = "SUCCESS"
    j["progress"] = 100
    STORE.job_save(j)


def run_t2i(j):
    node = STORE.node(j["nodeId"])
    tree = _tree_of(node)
    ch = REG.get(j["meta"].get("channelId")) or REG.channel_for(tree, "t2i")
    if node["parentId"] is not None:
        raise RuntimeError("文生图仅根节点可用")
    prompt = str(j["meta"].get("prompt") or "").strip()
    if not prompt:
        raise RuntimeError("提示词为空：禁止运行（提示词必须由节点数据显式注入）")
    overrides = channel_overrides(ch, REG.effective_params(tree, "t2i", ch), prompt)
    out_rel = f"clips/{node['id']}/keyframe-{j['id']}.png"
    charged, before, after, url, usage = _submit_and_wait(j, ch, overrides, out_rel)
    media.conform_to_spec(C.DATA / out_rel, _spec(tree)[1])  # 关键帧入库前对齐视频通道画幅准绳
    # 详情字段随关键帧落盘：出处 / 生成提示词原封不动 / 参考图（引用不拷贝）
    STORE.append_keyframe(node, out_rel, {
        "origin": f"文生图（{ch['label']}）", "prompt": prompt, "refs": []})
    _finish(j, node, out_rel, charged, before, after, f"关键帧·文生图（{ch['label']}）")


def run_i2i(j):
    """图生图（一次一张）：子关键帧 / 素材帧的唯一来源。
    - mode=keyframe：关键帧派生 —— 子节点关键帧只能以父节点关键帧为参考图图生图生成（不再从父序列抽帧）
    - mode=material：素材帧 = 以自身关键帧为参考图生成，逐张追加进素材帧集合
    - 图2 槽位（api.last，如 H3 edit 的服装参考）一律覆盖为与图1 相同的文件：
      防平台默认示例图把人物换成模板服装（素材帧着装跑偏的根源）
    """
    node = STORE.node(j["nodeId"])
    tree = _tree_of(node)
    meta = j["meta"]
    mode = meta.get("mode") or ("keyframe" if node["parentId"] and not node.get("assetImage") else "material")
    ch = REG.get(meta.get("channelId")) or REG.channel_for(tree, "i2i")
    api = ch.get("api") or {}
    if not api.get("first"):
        raise RuntimeError(f"通道「{ch['label']}」未配置参考图字段（api.first）")
    # 提示词：必须由节点数据显式注入（全局提示词概念已废除；空词禁止运行）
    prompt = str(meta.get("prompt") or "").strip()
    if not prompt:
        raise RuntimeError("提示词为空：禁止运行（提示词必须由节点数据显式注入）")
    overrides = channel_overrides(ch, REG.effective_params(tree, "i2i", ch), prompt)

    if mode == "keyframe":
        if node["parentId"] is None:
            raise RuntimeError("根节点关键帧由文生图 / 本地挂载产生；关键帧派生只用于子节点（父关键帧图生图）")
        parent = STORE.node(node["parentId"])
        if not parent or not parent.get("assetImage"):
            raise RuntimeError("父节点尚无关键帧：子关键帧只能经「关键帧派生」生成（以父关键帧为参考图图生图）")
        ref_rel = parent["assetImage"]
        out_rel = f"clips/{node['id']}/keyframe-{j['id']}.png"
        note = f"关键帧派生·图生图（参考父关键帧｜{ch['label']}）"
    else:
        if not node.get("assetImage"):
            raise RuntimeError("本节点尚无关键帧：素材帧只能以自身关键帧为参考图图生图生成")
        ref_rel = node["assetImage"]
        out_rel = f"clips/{node['id']}/material-{j['id']}.png"
        note = f"素材帧·图生图（参考自身关键帧｜{ch['label']}）"
    meta["refImage"] = ref_rel  # 参考图 = 输入锚点（引用，不拷贝）
    ref_fn = RH.upload(C.DATA / ref_rel)  # 只上传一次，图1/图2 共用同一文件
    overrides[api["first"]] = ref_fn
    if api.get("last"):  # 图2 槽（H3 edit 的服装参考）：不覆盖会沿用平台默认示例图 → 换装跑偏
        overrides[api["last"]] = ref_fn
    charged, before, after, url, usage = _submit_and_wait(j, ch, overrides, out_rel)
    media.conform_to_spec(C.DATA / out_rel, _spec(tree)[1])  # 入库前对齐画幅准绳（素材帧必须可喂视频通道）
    if mode == "keyframe":
        STORE.append_keyframe(node, out_rel, {
            "origin": f"图生图·关键帧派生（{ch['label']}）", "prompt": prompt, "refs": [ref_rel]})
    else:
        STORE.add_material(node, out_rel, j["id"], {
            "origin": f"图生图·素材帧（{ch['label']}）", "prompt": prompt, "refs": [ref_rel]})
    _finish(j, node, out_rel, charged, before, after, note)


def run_flf(j):
    node = STORE.node(j["nodeId"])
    tree = _tree_of(node)
    meta = j["meta"]
    duration = int(meta.get("duration") or 5)
    ch = REG.get(meta.get("channelId")) or REG.channel_for(tree, "flf")
    api = ch.get("api") or {}
    prompt = str(meta.get("prompt") or "").strip()
    if not prompt:
        raise RuntimeError("提示词为空：禁止运行（提示词必须由节点数据显式注入）")
    overrides = channel_overrides(ch, REG.effective_params(tree, "flf", ch), prompt)
    if api.get("duration"):
        overrides[api["duration"]] = str(duration)
    first_key = api.get("first") or "4:image"
    last_key = api.get("last") or "6:image"

    # 参考图只从本节点素材帧集合选（根/子一致；首尾帧工艺废止后不再从父序列抽帧）
    mats = STORE.node_materials(node)
    if not mats:
        raise RuntimeError("本节点尚无素材帧集合：先产出关键帧（集合第一帧），再生成素材帧")
    slots = ref_slots(ch)[:2]
    idxs = meta.get("refs") if meta.get("refs") is not None else [0]
    if not isinstance(idxs, list) or not idxs:
        raise RuntimeError("参考图选择无效（refs 不能为空）")
    if len(idxs) > len(slots):
        raise RuntimeError(f"通道「{ch['label']}」最多支持 {len(slots)} 张参考图，收到 {len(idxs)} 张")
    picked = []
    for i in idxs:
        i = int(i)
        if i < 0 or i >= len(mats):
            raise RuntimeError(f"参考图索引 {i} 越界（素材帧集合共 {len(mats)} 张）")
        picked.append(mats[i]["file"])
    for rel in picked:
        _guard_frame(C.DATA / rel, tree, "素材帧")
    fn1 = RH.upload(C.DATA / picked[0])
    overrides[first_key] = fn1
    if last_key:  # 单张=自环（尾帧同锚）；两张=首/尾各一
        overrides[last_key] = fn1 if len(picked) == 1 else RH.upload(C.DATA / picked[1])
    out_rel = f"clips/{node['id']}/flf-{j['id']}.mp4"
    charged, before, after, url, usage = _submit_and_wait(j, ch, overrides, out_rel)
    # 自环画像：入库即测（供「剪辑·自环拓展」预判与段详情引用；失败不阻断出片）
    try:
        self_loop = media.loop_profile(out_rel)
    except (RuntimeError, OSError):
        self_loop = None
    # 素材视频入集合：默认自动接尾占位（接在已占末尾之后；放不下则留作未占位）
    T = float(node["duration"])
    tail = max((float(c["end"]) for c in media.node_clips(node) if c.get("end") is not None), default=0.0)
    start, end = tail, min(tail + duration, T)
    if end - start < 0.3:
        start, end = None, None
    STORE.add_clip(node, {
        "file": out_rel, "seconds": duration, "taskId": j["taskId"],
        "charged": charged, "jobId": j["id"], "refs": picked,
        "origin": f"首尾帧视频（{ch['label']}）", "prompt": prompt,
        "start": start, "end": end, "selfLoop": self_loop,
    })
    pos = f"占位 {start:g}–{end:g}s" if start is not None else "未占位（序列已满，手动调整）"
    _finish(j, node, out_rel, charged, before, after,
            f"首尾帧段 {duration}s（素材帧 {len(picked)} 张 · {'自环同锚' if len(picked) == 1 else '首/尾各一'} · {pos}）")
