"""TVB · treeVideoBuilder v2 — 树型构建工艺软件后端。

通道两类，同一注册文件管理：生成通道 t2i 文生图 / i2i 图生图 / flf 首尾帧视频（三栏位）；剪辑通道 align 全局对齐（本地 ffmpeg，零积分）。
- 帧页面工艺（首尾帧工艺废止）：节点 = 关键帧 + 素材帧集合。关键帧 = 集合第一帧（同一文件引用）；
  其余素材帧全部以自身关键帧为参考图走图生图生成（一次一张）；子节点关键帧只能以父节点关键帧为参考图图生图生成
- 视频生成的参考图只从本节点素材帧集合选（根/子一致），张数由通道参考图槽位（refSlots）决定
- 通道注册表 channels.json 是通道清单与参数选项的唯一来源；三栏位参数一致即“已统一”，全局参数三项随之只读
- 真实 RunningHub 调用（自包含 urllib 实现，不 import Skill 代码，只读凭证数据）
- 预算硬闸（默认 500 积分）：提交前按预估检查，超预算即拒绝
- 账本 data/ledger.json：usage.chargedPoint 为准，缺省用余额差补记
- 合成：ffmpeg 归化 768x416/30fps + 根拼接 + 子插槽替换（纯结构拼接，接缝按语义级连贯验收）
- 树/节点/任务全部落盘 data/，制作过程严格经 TVB 管控
"""
import json
import base64
import copy
import os
import re
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# ── 路径 ──
V2 = Path(__file__).resolve().parent
DATA = V2 / "data"
CLIPS = DATA / "clips"
JOBS = DATA / "jobs"
TMP = DATA / "tmp"
OUT = DATA / "output"
REPO = V2.parents[3]  # v2 -> bin -> Circle38 -> Log -> 仓库根
FFMPEG_PY = REPO / "Tool" / "ffmpeg.py"
TREE_FILE = DATA / "tree.json"
LEDGER_FILE = DATA / "ledger.json"
CHANNEL_FILE = V2 / "channels.json"
CRED_FILE = REPO / "Skill" / "hub" / "generation" / "runninghub" / "credential.txt"
for d in (DATA, CLIPS, JOBS, TMP, OUT):
    d.mkdir(parents=True, exist_ok=True)

# ── RunningHub 通道注册表（channels.json 为唯一来源）──
BASE = "https://www.runninghub.cn"
GEN_KINDS = ("t2i", "i2i", "flf")  # 生成通道（三栏位）
KINDS = GEN_KINDS + ("align",)  # 注册表全部类别：生成 + 剪辑（同一注册文件管理）
PARAMS = ("resolution", "aspect", "fps")
DEFAULT_OPTION_KEYS = {"resolution": "resolutions", "aspect": "aspects", "fps": "fps"}
DEFAULT_PARAM_LABELS = {"resolution": "分辨率", "aspect": "比例", "fps": "帧率"}
BUDGET = 500.0
CANVAS = (768, 416)  # 全树统一画布：与视频通道（flf）固定输出一致，保证子节点归化抽帧命中全局画幅准绳


def load_channels():
    """读取并校验通道注册表：三类别齐全、id 唯一、resolution/aspect 非空；fps 可选（图片通道没有）。"""
    if not CHANNEL_FILE.exists():
        raise SystemExit("缺少通道注册文件 channels.json（通道配置唯一来源）")
    d = json.loads(CHANNEL_FILE.read_text(encoding="utf-8"))
    chans = d.get("channels") or []
    ids = set()
    for c in chans:
        if c.get("kind") not in KINDS:
            raise SystemExit(f"channels.json：通道 {c.get('id')} 的 kind 非法")
        if not c.get("id") or c["id"] in ids:
            raise SystemExit("channels.json：通道 id 缺失或重复")
        ids.add(c["id"])
        for p in PARAMS:
            if p == "fps" and p not in c:
                continue  # 帧率可选：图片通道没有该参数
            if not c.get(DEFAULT_OPTION_KEYS[p]):
                raise SystemExit(f"channels.json：通道 {c['id']} 缺 {DEFAULT_OPTION_KEYS[p]} 选项")
    for k in GEN_KINDS:
        if not [c for c in chans if c["kind"] == k]:
            raise SystemExit(f"channels.json：缺少 {k} 类别通道")
    return d


CHANNELS_REG = load_channels()
CHANNELS_BY_ID = {c["id"]: c for c in CHANNELS_REG["channels"]}
OPTION_KEYS = {**DEFAULT_OPTION_KEYS, **(CHANNELS_REG.get("paramOptionKeys") or {})}
PARAM_LABELS = {**DEFAULT_PARAM_LABELS, **(CHANNELS_REG.get("paramLabels") or {})}

STOP = False
LOCK = threading.RLock()
COMPOSE_LOCK = threading.Lock()  # 合成互斥：防止并发写同一 final.mp4
EXECUTOR = ThreadPoolExecutor(max_workers=2)  # RH 并发上限 3，留余量
NODEINFO_CACHE = {}


# ── 凭证（读数据文件，不 import Skill 代码）──
def load_key():
    k = os.environ.get("RUNNINGHUB_API_KEY", "").strip()
    if k:
        return k
    if CRED_FILE.exists():
        for line in CRED_FILE.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                k = line.split("=", 1)[1].strip()
                if k:
                    return k
    raise SystemExit("未找到 RunningHub API Key（环境变量或 credential.txt）")


KEY = load_key()


# ── RH HTTP 层 ──
def rh_post(path, payload, timeout=60):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def rh_get(url, timeout=30):
    with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def rh_remain():
    try:
        d = rh_post("/uc/openapi/accountStatus", {"apikey": KEY})
        return float(d["data"]["remainPoint"])
    except Exception:
        return None


def rh_nodeinfo(wid):
    if wid in NODEINFO_CACHE:
        return NODEINFO_CACHE[wid]
    d = rh_get(f"{BASE}/api/webapp/apiCallDemo?apiKey={KEY}&webappId={wid}")
    if d.get("code") != 0:
        raise RuntimeError(f"节点查询失败 {wid}: {str(d)[:200]}")
    NODEINFO_CACHE[wid] = d["data"]["nodeInfoList"]
    return NODEINFO_CACHE[wid]


def rh_upload(path):
    boundary = "----tvb" + uuid.uuid4().hex
    blob = Path(path).read_bytes()
    parts = []
    for k, v in (("apiKey", KEY), ("fileType", "input")):
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n")
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
        f"filename=\"{Path(path).name}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
    )
    body = "".join(parts).encode("utf-8") + blob + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        BASE + "/task/openapi/upload",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "Authorization": "Bearer " + KEY},
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        d = json.loads(r.read().decode("utf-8"))
    if d.get("code") != 0:
        raise RuntimeError(f"上传失败: {str(d)[:200]}")
    return d["data"]["fileName"]


def rh_download(url, out_path):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 TVB"})
    with urllib.request.urlopen(req, timeout=180) as r, open(out_path, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    return out_path


# ── JSON 持久化 ──
def jload(path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def jsave(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


# ── 树状态 ──
def default_gp():
    # 界面上的全局参数只剩提示词；三项参数已归三栏通道配置。旧字段仅作旧树/缺省兜底。
    return {
        "prompt": "固定镜头，机位全程锁死，无推拉、摇移、旋转、变焦与镜头震动，画面构图与人物比例全程不变。"
        "安静日系自习室内景，午后窗光，一位黑发女生坐在窗边木质书桌前低头用钢笔写字。光影稳定，纸张与笔迹清晰。",
    }


STATE = jload(TREE_FILE, {"trees": {}, "nodes": [], "seq": 1})
LEDGER = jload(LEDGER_FILE, {"budget": BUDGET, "spent": 0.0, "entries": []})
JOBS_DB = {}
for jf in JOBS.glob("*.json"):
    try:
        j = jload(jf, None)
        if j:
            JOBS_DB[j["id"]] = j
    except Exception:
        pass


def save_tree():
    jsave(TREE_FILE, STATE)


def get_node(nid):
    for n in STATE["nodes"]:
        if n["id"] == nid:
            return n
    return None


def children_of(nid):
    return [n for n in STATE["nodes"] if n.get("parentId") == nid]


# ── 通道选择与“统一参数”判定（每棵树独立）──
def channel_def(cid):
    return CHANNELS_BY_ID.get(cid or "")


def default_channel(kind):
    """该类别首个已绑定 webappId 的通道；全部未绑定时退回第一条（用于兼容未选通道的旧树）。"""
    all_of = [c for c in CHANNELS_REG["channels"] if c["kind"] == kind]
    live = [c for c in all_of if c.get("webappId")]
    return (live or all_of)[0] if all_of else None


def pick_channel(tree, kind):
    """该树该栏位选中的注册通道；未选时回退到该类别默认通道（旧树兼容）。"""
    pick = (tree.get("picks") or {}).get(kind) or {}
    return channel_def(pick.get("channelId")) or default_channel(kind)


def channel_params(ch):
    """该通道真实拥有的参数子集（如 t2i/i2i 图片通道无帧率）。"""
    return [p for p in PARAMS if ch and ch.get(OPTION_KEYS[p])]


def pick_params(tree, kind):
    """该栏位的参数：picks 优先；旧树缺参数时回退全局参数（历史字段，界面不再展示）。"""
    pick = (tree.get("picks") or {}).get(kind) or {}
    gp = tree.get("globalParams") or {}
    return {p: (pick.get(p) if pick.get(p) not in (None, "") else gp.get(p)) for p in PARAMS}


def effective_params(tree, kind, ch):
    """运行时生效参数：非视频通道的比例强制跟随首尾帧栏（视频通道是整片规格准绳，
    保证锚帧/关键帧与成片比例一致，接缝不变形）。
    仅当该比例值在目标通道的 aspects 列表内才覆盖（如 flf 的 auto 不强行下发）。"""
    prm = pick_params(tree, kind)
    if kind == "flf":
        return prm
    fa = ((tree.get("picks") or {}).get("flf") or {}).get("aspect")
    if fa and fa in ((ch or {}).get("aspects") or []):
        prm["aspect"] = fa
    return prm


def tree_unified(tree):
    """三栏位齐选，且每个参数在「拥有它的所有栏」上取值一致 → ready。
    参数按通道能力参与比较：图片通道无帧率，帧率只由首尾帧栏决定；
    比例按生效值比较（t2i/i2i 运行时强制取 flf 比例，判定同步）。"""
    picks = tree.get("picks") or {}
    missing = [k for k in GEN_KINDS if not (picks.get(k) or {}).get("channelId")]
    if missing:
        return {"ready": False, "unified": None, "missing": missing, "diff": {}}
    diff, uni = {}, {}
    flf_aspect = (picks.get("flf") or {}).get("aspect")
    for p in PARAMS:
        vals = {}
        for k in GEN_KINDS:
            pk = picks.get(k) or {}
            ch = channel_def(pk.get("channelId"))
            if p not in channel_params(ch):
                continue
            v = pk.get(p)
            # 比例以视频通道为准绳：运行时 t2i/i2i 强制取 flf 比例，判定按生效值比较
            if p == "aspect" and k != "flf" and flf_aspect and flf_aspect in (ch.get("aspects") or []):
                v = flf_aspect
            vals[k] = v
        if not vals:
            continue
        uniq = set(vals.values())
        if len(uniq) == 1 and None not in uniq:
            uni[p] = next(iter(uniq))
        else:
            diff[p] = vals
    if diff:
        return {"ready": False, "unified": None, "missing": [], "diff": diff}
    return {"ready": True, "unified": uni, "missing": [], "diff": {}}


def new_node(name, parent=None, slot=None, duration=10.0):
    nid = "n" + str(STATE["seq"])
    STATE["seq"] += 1
    n = {
        "id": nid,
        "name": name,
        "parentId": parent["id"] if parent else None,
        "rootId": parent["rootId"] if parent else nid,
        "duration": float(duration),
        "slot": slot,
        "keyframeT": float(duration) / 2,
        "assetImage": None,   # 关键帧（节点图标 / 素材帧集合第一帧，同一文件引用）
        "materials": [],      # 素材帧集合 [{file, source, jobId, created}]；[0] 恒等于关键帧
        "clips": [],          # flf 产出段 [{file, seconds, taskId, charged, refs}]
        "firstFrame": None,   # 旧字段（首尾帧工艺已废止，保留兼容旧树）
        "lastFrame": None,
    }
    STATE["nodes"].append(n)
    if parent is None:
        STATE["trees"][nid] = {"globalParams": default_gp(), "picks": {}}
    save_tree()
    return n


def node_materials(node):
    """素材帧集合的有效视图：第一帧恒等于关键帧（同一文件引用）；旧树按关键帧合成。"""
    mats = node.get("materials") or []
    key = node.get("assetImage")
    if key and (not mats or mats[0].get("file") != key):
        return [{"file": key, "source": "keyframe"}] + [m for m in mats if m.get("file") != key]
    return list(mats)


def set_keyframe(node, rel):
    """关键帧落树：素材帧集合重置为 [关键帧]（关键帧变更 → 旧素材帧失效）。"""
    node["assetImage"] = rel
    node["materials"] = [{"file": rel, "source": "keyframe",
                          "created": time.strftime("%Y-%m-%d %H:%M:%S")}]
    save_tree()


def ref_slots(ch):
    """通道参考图槽位：注册表 refSlots 优先；否则按 api.first/last 推导。"""
    slots = (ch or {}).get("refSlots")
    if slots:
        return list(slots)
    api = (ch or {}).get("api") or {}
    if api.get("first"):
        return ["first", "last"] if api.get("last") else ["first"]
    return []


def reserved_points():
    """在途任务（QUEUED/RUNNING）的预估点之和：预算硬闸必须把并发预留算进去。"""
    tot = 0.0
    with LOCK:
        for j in JOBS_DB.values():
            if j.get("status") in ("QUEUED", "RUNNING"):
                tot += float((j.get("meta") or {}).get("est") or 0)
    return round(tot, 2)


def spend_guard(est):
    if STOP:
        raise RuntimeError("紧急停止已触发：拒绝新任务")
    reserved = reserved_points()
    left = float(LEDGER["budget"]) - float(LEDGER["spent"]) - reserved
    if est > left:
        raise RuntimeError(
            f"预算硬闸：可用 {left:.1f}（已花 {LEDGER['spent']:.2f} + 在途预留 {reserved:.2f}）< 预估 {est:.1f}，拒绝提交"
        )


def ledger_add(entry):
    with LOCK:
        LEDGER["entries"].append(entry)
        LEDGER["spent"] = round(float(LEDGER["spent"]) + float(entry.get("charged") or 0), 2)
        jsave(LEDGER_FILE, LEDGER)


# ── 任务系统 ──
def job_new(node_id, kind, **meta):
    jid = "j" + uuid.uuid4().hex[:10]
    j = {
        "id": jid, "nodeId": node_id, "kind": kind,
        "status": "QUEUED", "progress": 0, "error": None,
        "taskId": None, "charged": None, "file": None,
        "createdAt": time.strftime("%Y-%m-%d %H:%M:%S"), "meta": meta,
    }
    with LOCK:
        JOBS_DB[jid] = j
    jsave(JOBS / f"{jid}.json", j)
    return j


def job_upd(j):
    with LOCK:
        jsave(JOBS / f"{j['id']}.json", j)


def job_run(fn, j):
    def wrapper():
        try:
            fn(j)
        except Exception as e:
            j["status"] = "FAILED"
            j["error"] = str(e)[:500]
            job_upd(j)
    EXECUTOR.submit(wrapper)


def rh_submit_and_wait(j, wid, overrides, out_rel):
    """提交任务→轮询→下载。返回 (charged, before, after, url)。"""
    before = rh_remain()
    j["meta"]["remainBefore"] = before
    nodes = copy.deepcopy(rh_nodeinfo(wid))  # 深拷：防止覆盖值回写缓存污染下一次任务
    for n in nodes:
        k = f"{n['nodeId']}:{n['fieldName']}"
        if k in overrides:
            n["fieldValue"] = overrides[k]
    payload = {
        "apiKey": KEY, "webappId": int(wid),
        "nodeInfoList": [
            {"nodeId": n["nodeId"], "fieldName": n["fieldName"], "fieldValue": n["fieldValue"]}
            for n in nodes
        ],
    }
    safe = json.loads(json.dumps(payload))
    safe["apiKey"] = "***"  # 落盘脱敏：key 不进任何数据文件
    j["meta"]["payload"] = safe
    res = rh_post("/task/openapi/ai-app/run", payload)
    if res.get("code") != 0:
        raise RuntimeError(f"提交失败: {str(res)[:300]}")
    tid = res["data"]["taskId"]
    j["taskId"] = tid
    j["status"] = "RUNNING"
    job_upd(j)
    t0 = time.time()
    while time.time() - t0 < 1800:
        if STOP:
            raise RuntimeError("紧急停止：放弃等待")
        time.sleep(10)
        try:
            r = rh_post("/openapi/v2/query", {"taskId": tid}, timeout=30)
        except Exception:
            continue
        st = r.get("status")
        j["progress"] = min(95, int((time.time() - t0) / 6))
        if st == "SUCCESS":
            results = r.get("results") or (r.get("data") or {}).get("results") or []
            urls = [it.get("url") or it.get("outputUrl") for it in results]
            urls = [u for u in urls if u]
            if not urls:
                raise RuntimeError(f"无结果: {str(r)[:300]}")
            after = rh_remain()
            usage = r.get("usage") or {}
            charged = usage.get("chargedPoint")
            if charged is None and before is not None and after is not None:
                charged = round(before - after, 2)
            out_abs = DATA / out_rel
            rh_download(urls[0], out_abs)
            return float(charged or 0), before, after, urls[0], usage
        if st == "FAILED":
            raise RuntimeError(f"任务失败: {str(r)[:400]}")
        job_upd(j)
    raise RuntimeError("任务超时（30min）")


def channel_overrides(ch, prm, prompt):
    """按注册表的 api 字段生成 override：prm 提供该栏参数（aspect/resolution）→ webapp 节点字段。"""
    api = ch.get("api") or {}
    vmap = ch.get("valueMap") or {}
    ov = {}
    if api.get("aspect") and prm.get("aspect") not in (None, ""):
        ov[api["aspect"]] = (vmap.get("aspect") or {}).get(prm["aspect"], prm["aspect"])
    if api.get("resolution") and prm.get("resolution") not in (None, ""):
        ov[api["resolution"]] = (vmap.get("resolution") or {}).get(prm["resolution"]) or "1k"  # 无映射时保持最低档
    if api.get("prompt"):
        ov[api["prompt"]] = prompt or ""
    return ov


def run_t2i(j):
    node = get_node(j["nodeId"])
    tree = STATE["trees"][node["rootId"]]
    gp = tree["globalParams"]
    ch = channel_def((j.get("meta") or {}).get("channelId")) or pick_channel(tree, "t2i")
    overrides = channel_overrides(ch, effective_params(tree, "t2i", ch),
                                  (j.get("meta") or {}).get("prompt") or gp.get("prompt"))  # 卡片提示词优先
    out_rel = f"clips/{node['id']}/anchor-{j['id']}.png"
    charged, before, after, url, usage = rh_submit_and_wait(j, ch["webappId"], overrides, out_rel)
    conform_to_spec(DATA / out_rel, tree)  # 关键帧入库前对齐视频通道画幅准绳
    set_keyframe(node, out_rel)
    ledger_add({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "jobId": j["id"], "nodeId": node["id"],
                "kind": "t2i", "taskId": j["taskId"], "charged": charged,
                "remainBefore": before, "remainAfter": after, "file": out_rel,
                "note": f"锚帧·文生图（{ch['label']}）"})
    j["charged"] = charged
    j["file"] = out_rel
    j["status"] = "SUCCESS"
    j["progress"] = 100
    job_upd(j)


def run_i2i(j):
    """图生图（一次一张）：子关键帧 / 素材帧的唯一来源。
    - mode=keyframe：子节点关键帧 = 以父节点关键帧为参考图生成（不再从父序列抽帧）
    - mode=material：素材帧 = 以自身关键帧为参考图生成，逐张追加进素材帧集合
    """
    node = get_node(j["nodeId"])
    tree = STATE["trees"][node["rootId"]]
    gp = tree["globalParams"]
    meta = j["meta"]
    mode = meta.get("mode") or ("keyframe" if node["parentId"] and not node.get("assetImage") else "material")
    ch = channel_def(meta.get("channelId")) or pick_channel(tree, "i2i")
    api = ch.get("api") or {}
    if not api.get("first"):
        raise RuntimeError(f"通道「{ch['label']}」未配置参考图字段（api.first）")
    overrides = channel_overrides(ch, effective_params(tree, "i2i", ch),
                                  meta.get("prompt") or gp.get("prompt"))
    if mode == "keyframe":
        if node["parentId"] is None:
            raise RuntimeError("根节点关键帧由文生图 / 本地挂载产生；图生图只用于素材帧")
        parent = get_node(node["parentId"])
        if not parent or not parent.get("assetImage"):
            raise RuntimeError("父节点尚无关键帧：子关键帧只能以父关键帧为参考图图生图生成")
        ref_rel = parent["assetImage"]
        out_rel = f"clips/{node['id']}/keyframe-{j['id']}.png"
        note = f"关键帧·图生图（参考父关键帧｜{ch['label']}）"
    else:
        if not node.get("assetImage"):
            raise RuntimeError("本节点尚无关键帧：素材帧只能以自身关键帧为参考图图生图生成")
        ref_rel = node["assetImage"]
        out_rel = f"clips/{node['id']}/material-{j['id']}.png"
        note = f"素材帧·图生图（参考自身关键帧｜{ch['label']}）"
    meta["refImage"] = ref_rel  # 参考图 = 输入锚点（引用，不拷贝）
    overrides[api["first"]] = rh_upload(DATA / ref_rel)
    charged, before, after, url, usage = rh_submit_and_wait(j, ch["webappId"], overrides, out_rel)
    conform_to_spec(DATA / out_rel, tree)  # 入库前对齐画幅准绳（素材帧必须可喂视频通道）
    if mode == "keyframe":
        set_keyframe(node, out_rel)  # 关键帧变更 → 素材帧集合重置（集合第一帧=关键帧）
    else:
        mats = node_materials(node)
        mats.append({"file": out_rel, "source": "material",
                     "created": time.strftime("%Y-%m-%d %H:%M:%S"), "jobId": j["id"]})
        node["materials"] = mats
        save_tree()
    ledger_add({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "jobId": j["id"], "nodeId": node["id"],
                "kind": "i2i", "taskId": j["taskId"], "charged": charged,
                "remainBefore": before, "remainAfter": after, "file": out_rel, "note": note})
    j["charged"] = charged
    j["file"] = out_rel
    j["status"] = "SUCCESS"
    j["progress"] = 100
    job_upd(j)


def extract_frame(video_abs, t, out_abs):
    ff(("-y", "-ss", f"{max(0, t):.3f}", "-i", str(video_abs), "-frames:v", "1", str(out_abs)))
    return out_abs


def parent_sequence_video(node):
    """父节点序列（clips 顺序 concat，归化后）到 tmp。返回路径。"""
    clips = node.get("clips") or []
    if not clips:
        raise RuntimeError(f"父节点「{node['name']}」尚无视频段，无法抽帧")
    tag = uuid.uuid4().hex[:6]  # 唯一后缀：避免与并发合成写同一临时文件
    normed = []
    for c in clips:
        src = DATA / c["file"]
        dst = TMP / f"norm-{node['id']}-{Path(c['file']).stem}-{tag}.mp4"
        normalize_clip(src, dst)
        normed.append(dst)
    out = TMP / f"parent-{node['id']}-{tag}.mp4"
    concat_files(normed, out)
    return out


def node_sequence_video(node):
    """节点自身序列（clips 顺序 concat，归化后）到 tmp。返回路径。"""
    clips = node.get("clips") or []
    if not clips:
        raise RuntimeError(f"节点「{node['name']}」尚无视频段，无法抽帧")
    tag = uuid.uuid4().hex[:6]
    normed = []
    for c in clips:
        src = DATA / c["file"]
        dst = TMP / f"self-{node['id']}-{Path(c['file']).stem}-{tag}.mp4"
        normalize_clip(src, dst)
        normed.append(dst)
    out = TMP / f"self-{node['id']}-{tag}.mp4"
    concat_files(normed, out)
    return out


def node_sequence_cached(node):
    """节点完整序列（clips 归一化 concat）带缓存：clips 未变直接复用。"""
    clips = node.get("clips") or []
    if not clips:
        raise RuntimeError(f"节点「{node['name']}」尚无视频段")
    sig = "|".join(str(c.get("taskId") or Path(c["file"]).stem) for c in clips)
    key = uuid.uuid5(uuid.NAMESPACE_DNS, node["id"] + "|" + sig).hex[:10]
    out = OUT / f"node-{node['id']}-{key}.mp4"
    if out.exists():
        return out
    for old in OUT.glob(f"node-{node['id']}-*.mp4"):  # 清旧版本，只留当前序列
        try:
            old.unlink()
        except OSError:
            pass
    tag = uuid.uuid4().hex[:6]
    normed = []
    for c in clips:
        dst = TMP / f"self-{node['id']}-{Path(c['file']).stem}-{tag}.mp4"
        normalize_clip(DATA / c["file"], dst)
        normed.append(dst)
    concat_files(normed, out)
    return out


def extract_node_frames(node, step):
    """从节点真实成片抽素材帧（384 宽缩略），带缓存：已抽过的帧不重抽。"""
    T = float(node["duration"])
    n = max(1, int(T / step))
    times = [round(min(i * step, T - 0.05), 2) for i in range(n + 1)]
    fdir = CLIPS / node["id"] / "frames"
    fdir.mkdir(parents=True, exist_ok=True)
    missing = [t for t in times if not (fdir / f"f-{t:.1f}.png").exists()]
    if missing:
        seq = node_sequence_video(node)
        for t in missing:
            ff(("-y", "-ss", f"{t:.3f}", "-i", str(seq), "-frames:v", "1",
                "-vf", "scale=384:-2", str(fdir / f"f-{t:.1f}.png")))
    return [{"t": t, "file": f"clips/{node['id']}/frames/f-{t:.1f}.png"} for t in times]


def image_size(path):
    """读图片宽高（PNG/JPEG/WebP，纯 stdlib），解析失败返回 None。"""
    try:
        with open(path, "rb") as f:
            head = f.read(32)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                w, h = struct.unpack(">II", head[16:24])
                return w, h
            if head[:2] == b"\xff\xd8":  # JPEG：扫 SOF 段
                f.seek(2)
                while True:
                    b = f.read(1)
                    while b and b != b"\xff":
                        b = f.read(1)
                    marker = f.read(1)
                    while marker == b"\xff":
                        marker = f.read(1)
                    if not marker:
                        return None
                    m = marker[0]
                    if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                        f.read(2)  # 段长
                        f.read(1)  # 精度
                        h, w = struct.unpack(">HH", f.read(4))
                        return w, h
                    if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
                        continue
                    ln = struct.unpack(">H", f.read(2))[0]
                    f.seek(ln - 2, 1)
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                fourcc = head[12:16]
                if fourcc == b"VP8 ":
                    w, h = struct.unpack("<HH", head[26:30])
                    return w & 0x3FFF, h & 0x3FFF
                if fourcc == b"VP8L":
                    bits = int.from_bytes(head[21:25], "little")
                    return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
                if fourcc == b"VP8X":
                    w = int.from_bytes(head[24:27], "little") + 1
                    h = int.from_bytes(head[27:30], "little") + 1
                    return w, h
    except (OSError, struct.error):
        pass
    return None


def aspect_ok(w, h, aspect):
    """帧宽高比与全局比例（视频通道栏）是否一致；auto/空/非法值不约束。容差 8%（768×416 是 16:9 的舍入）。"""
    try:
        a, b = (aspect or "").split(":")
        target = float(a) / float(b)
    except (ValueError, ZeroDivisionError):
        return True
    if not w or not h or not target:
        return True
    return abs((w / h) - target) / target <= 0.08


def size_ok(w, h, resolution):
    """帧分辨率与全局分辨率（视频通道栏，如「768×416（固定）」）硬匹配；无解析值时放行。"""
    m = re.search(r"(\d+)\s*[×x]\s*(\d+)", str(resolution or ""))
    if not m:
        return True
    return (w, h) == (int(m.group(1)), int(m.group(2)))


def run_flf(j):
    node = get_node(j["nodeId"])
    tree = STATE["trees"][node["rootId"]]
    gp = tree["globalParams"]
    meta = j["meta"]
    duration = int(meta.get("duration") or 5)
    ch = channel_def(meta.get("channelId")) or pick_channel(tree, "flf")
    api = ch.get("api") or {}
    overrides = channel_overrides(ch, effective_params(tree, "flf", ch),
                                  meta.get("prompt") or gp.get("prompt"))
    if api.get("duration"):
        overrides[api["duration"]] = str(duration)
    first_key = api.get("first") or "4:image"
    last_key = api.get("last") or "6:image"
    # 参考图只从本节点素材帧集合选（根/子一致；首尾帧工艺废止后不再从父序列抽帧）
    mats = node_materials(node)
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
    prm = effective_params(tree, "flf", ch) or {}
    fa, fr = prm.get("aspect"), prm.get("resolution")
    for rel in picked:
        sz = image_size(DATA / rel)
        if sz and (not aspect_ok(sz[0], sz[1], fa) or not size_ok(sz[0], sz[1], fr)):
            raise RuntimeError(f"素材帧 {sz[0]}×{sz[1]} 不符画幅准绳（{fr} · {fa}）：先重新生成素材帧（入库自动对齐）或用剪辑对齐修正")
    fn1 = rh_upload(DATA / picked[0])
    overrides[first_key] = fn1
    if last_key:  # 单张=自环（尾帧同锚）；两张=首/尾各一
        overrides[last_key] = fn1 if len(picked) == 1 else rh_upload(DATA / picked[1])
    out_rel = f"clips/{node['id']}/flf-{j['id']}.mp4"
    charged, before, after, url, usage = rh_submit_and_wait(j, ch["webappId"], overrides, out_rel)
    node["clips"].append({
        "file": out_rel, "seconds": duration, "taskId": j["taskId"],
        "charged": charged, "jobId": j["id"], "refs": picked,
    })
    save_tree()
    ledger_add({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "jobId": j["id"], "nodeId": node["id"],
                "kind": "flf", "taskId": j["taskId"], "charged": charged,
                "remainBefore": before, "remainAfter": after, "file": out_rel,
                "note": f"首尾帧段 {duration}s（素材帧 {len(picked)} 张 · {'自环同锚' if len(picked) == 1 else '首/尾各一'}）"})
    j["charged"] = charged
    j["file"] = out_rel
    j["status"] = "SUCCESS"
    j["progress"] = 100
    job_upd(j)


# ── ffmpeg ──
def ff(args, timeout=900):
    p = subprocess.run([sys.executable, str(FFMPEG_PY), *args],
                       capture_output=True, timeout=timeout)
    if p.returncode != 0:
        err = p.stderr.decode("utf-8", "replace")[-800:]
        raise RuntimeError(f"ffmpeg 失败: {err}")


def conform_to_spec(src_abs, tree):
    """生成图落树前 cover 对齐到视频通道画幅准绳（flf 分辨率）；准绳未配置时不处理。
    素材帧/关键帧必须与视频通道固定输出同规格，否则会被视频运行的画幅校验拒绝。"""
    prm = pick_params(tree, "flf")
    m = re.search(r"(\d+)\s*[×x]\s*(\d+)", str(prm.get("resolution") or ""))
    if not m:
        return src_abs
    w, h = int(m.group(1)), int(m.group(2))
    if image_size(src_abs) == (w, h):
        return src_abs
    tmp = TMP / f"conform-{uuid.uuid4().hex[:6]}.png"
    ff(("-y", "-i", str(src_abs), "-vf",
        f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
        "-frames:v", "1", str(tmp)))
    Path(src_abs).unlink(missing_ok=True)
    tmp.replace(src_abs)
    return src_abs


def clip_duration(path):
    """解析视频时长（秒），失败返回 None。"""
    p = subprocess.run([sys.executable, str(FFMPEG_PY), "-i", str(path)],
                       capture_output=True, timeout=120)
    m = re.search(rb"Duration:\s*(\d+):(\d+):([\d.]+)", p.stderr)
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def normalize_clip(src, dst):
    w, h = CANVAS
    ff(("-y", "-i", str(src),
        "-vf", f"scale={w}:{h}:flags=lanczos,fps=30,setsar=1,format=yuv420p",
        "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "18", str(dst)))


def concat_files(files, dst):
    lst = TMP / f"concat-{uuid.uuid4().hex[:6]}.txt"
    lst.write_text("\n".join(f"file '{Path(f).as_posix()}'" for f in files), encoding="utf-8")
    ff(("-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(dst)))


def compose_tree():
    """根 clips 顺序拼接 → 子节点插槽段替换 → final.mp4。"""
    with LOCK:  # 快照：合成期间允许继续建/删节点，不因共享列表变化崩溃
        nodes = copy.deepcopy(STATE["nodes"])
    roots = [n for n in nodes if n["parentId"] is None]
    if len(roots) != 1:
        raise RuntimeError(f"当前 {len(roots)} 棵树：合成需恰好 1 棵")
    root = roots[0]
    if not root.get("clips"):
        raise RuntimeError("根节点尚无视频段")
    tree_ids = {root["id"]}

    def collect(nid):
        for k in children_of(nid):
            tree_ids.add(k["id"])
            collect(k["id"])
    collect(root["id"])
    with LOCK:
        active = [j for j in JOBS_DB.values()
                  if j.get("status") in ("QUEUED", "RUNNING") and j.get("nodeId") in tree_ids]
    if active:
        raise RuntimeError(f"有 {len(active)} 个任务未完成，不能合成（防止用到不完整素材）")
    tag = uuid.uuid4().hex[:6]  # 唯一后缀：避免与并发任务写同一临时文件
    normed = []
    for c in root["clips"]:
        dst = TMP / f"norm-{root['id']}-{Path(c['file']).stem}-{tag}.mp4"
        normalize_clip(DATA / c["file"], dst)
        normed.append(dst)
    base = TMP / f"base-{root['id']}-{tag}.mp4"
    concat_files(normed, base)
    T = float(root["duration"])  # 交付规格：成片精确到根节点时长（模型段常略长于标称）
    kids = [k for k in nodes if k.get("parentId") == root["id"]]
    if len(kids) > 1:
        raise RuntimeError(f"根下已有 {len(kids)} 个插槽子节点：当前合成器一次只支持 1 个，请先删除多余子节点")
    if not kids:
        final = OUT / "final.mp4"
        ff(("-y", "-i", str(base), "-vf", f"trim=0:{T},setpts=PTS-STARTPTS",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-an", str(final)))
        jsave(OUT / "final.meta.json", {"treeId": root["id"], "created": time.strftime("%Y-%m-%d %H:%M:%S"), "seams": []})
        return "output/final.mp4", []
    kid = kids[0]
    if not kid.get("clips"):
        raise RuntimeError(f"子节点「{kid['name']}」尚无视频段")
    knorm = []
    for c in kid["clips"]:
        dst = TMP / f"norm-{kid['id']}-{Path(c['file']).stem}-{tag}.mp4"
        normalize_clip(DATA / c["file"], dst)
        knorm.append(dst)
    child_v = TMP / f"child-{kid['id']}-{tag}.mp4"
    concat_files(knorm, child_v)
    s, e = kid["slot"]["start"], kid["slot"]["end"]
    dur = clip_duration(child_v)
    if dur is not None and dur < (e - s) - 0.05:
        raise RuntimeError(f"子段时长 {dur:.2f}s 不足插槽 {e - s:.2f}s：需补段或调整插槽（不静默定格补齐）")
    final = OUT / "final.mp4"
    # 纯结构拼接（TVB 原则：无缝由工艺保证——子首尾帧=父插槽时刻帧；不做任何后期溶解）：
    # base[0:s] + 子段[0:e-s]（模型段常略长，裁到插槽长）+ base[e:T] → 总长 = T
    ff(("-y", "-i", str(base), "-i", str(child_v),
        "-filter_complex",
        f"[0:v]trim=0:{s},setpts=PTS-STARTPTS[b0];"
        f"[1:v]trim=0:{e - s},setpts=PTS-STARTPTS[c];"
        f"[0:v]trim=start={e}:end={T},setpts=PTS-STARTPTS[bt];"
        f"[b0][c][bt]concat=n=3:v=1:a=0[out]",
        "-map", "[out]", "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-an", str(final)))
    seams = [{"node": kid["id"], "seamIn": s, "seamOut": e, "blend": 0}]
    jsave(OUT / "final.meta.json", {"treeId": root["id"], "created": time.strftime("%Y-%m-%d %H:%M:%S"), "seams": seams})
    return "output/final.mp4", seams


def seam_diag(video_rel, times, win=0.5):
    """接缝诊断：抽帧灰度 64x36 raw，纯 python 计算相邻帧平均绝对差。"""
    w, h = 64, 36
    p = subprocess.run(
        [sys.executable, str(FFMPEG_PY), "-i", str(DATA / video_rel),
         "-vf", f"scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
        capture_output=True, timeout=600)
    buf = p.stdout
    fsz = w * h
    n = len(buf) // fsz
    diffs = []
    for i in range(1, n):
        a = buf[(i - 1) * fsz: i * fsz]
        b = buf[i * fsz: (i + 1) * fsz]
        s = 0
        for x, y in zip(a, b):
            s += abs(x - y)
        diffs.append(s / fsz)
    out = {"frames": n, "fps": 30, "mean": round(sum(diffs) / max(1, len(diffs)), 3), "seams": []}
    for t in times:
        i = int(t * 30)
        lo, hi = max(1, i - int(win * 30)), min(n - 1, i + int(win * 30))
        if lo < hi:
            seg = diffs[lo - 1: hi - 1]
            out["seams"].append({"t": t, "max": round(max(seg), 3),
                                 "mean": round(sum(seg) / len(seg), 3)})
    return out


# ── HTTP ──
def state_json():
    fm = OUT / "final.mp4"
    final = None
    if fm.exists():
        meta = jload(OUT / "final.meta.json", {}) or {}
        with LOCK:
            roots = [n for n in STATE["nodes"] if n["parentId"] is None]
            tree_id = meta.get("treeId") or (roots[0]["id"] if len(roots) == 1 else None)
            seams = meta.get("seams")
            if seams is None and tree_id:  # 旧版成片无 meta：按当前树推导并补写，避免 UI 误判“无成片”
                kids = [n for n in STATE["nodes"] if n.get("parentId") == tree_id]
                seams = [{"node": k["id"], "seamIn": k["slot"]["start"], "seamOut": k["slot"]["end"],
                          "blend": 0} for k in kids[:1]] if kids else []
            meta = {"treeId": tree_id, "created": meta.get("created") or time.strftime(
                "%Y-%m-%d %H:%M:%S", time.localtime(fm.stat().st_mtime)), "seams": seams or []}
            jsave(OUT / "final.meta.json", meta)
        final = {"file": "output/final.mp4", "mtime": int(fm.stat().st_mtime),
                 "size": fm.stat().st_size, "treeId": meta.get("treeId"),
                 "seams": meta.get("seams") or [], "created": meta.get("created")}
    with LOCK:
        trees_out = {}
        for rid, t in STATE["trees"].items():
            view = dict(t)
            view["unified"] = tree_unified(t)
            trees_out[rid] = view
        return {
            "ok": True,
            "nodes": [{**n, "materials": node_materials(n)} for n in STATE["nodes"]],
            "trees": trees_out,
            "channels": CHANNELS_REG["channels"],
            "params": list(PARAMS),
            "paramLabels": PARAM_LABELS,
            "paramOptionKeys": OPTION_KEYS,
            "seq": STATE["seq"],
            "ledger": LEDGER,
            "balance": rh_remain(),
            "budgetLeft": round(float(LEDGER["budget"]) - float(LEDGER["spent"]), 2),
            "reserved": reserved_points(),
            "stop": STOP,
            "composeBusy": COMPOSE_LOCK.locked(),
            "canvas": list(CANVAS),
            "final": final,
        }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, head_only=False):
        path = Path(path)
        try:  # 防路径穿越：只允许 V2 与 data/ 之内（commonpath 防同前缀绕过）
            rp = path.resolve()
            if not any(os.path.commonpath([str(rp), str(r)]) == str(r)
                       for r in (V2.resolve(), DATA.resolve())):
                raise ValueError("forbidden")
        except Exception:
            self._json({"ok": False, "error": "forbidden"}, 403)
            return
        if not path.exists() or not path.is_file():
            self._json({"ok": False, "error": "not found"}, 404)
            return
        size = path.stat().st_size
        ctype = {"html": "text/html; charset=utf-8", "js": "application/javascript; charset=utf-8",
                 "css": "text/css; charset=utf-8", "json": "application/json; charset=utf-8",
                 "png": "image/png", "mp4": "video/mp4"}.get(path.suffix.lstrip("."), "application/octet-stream")
        # HTTP Range（video 拖动/seamless seek 必需，缺它浏览器 seekable 永远 [0,0]）
        start, end, code = 0, size - 1, 200
        rng = (self.headers.get("Range") or "").strip()
        m = re.match(r"bytes=(\d*)-(\d*)$", rng) if rng else None
        if m and size > 0 and (m.group(1) or m.group(2)):
            a, b = m.group(1), m.group(2)
            if a:
                start = int(a)
                end = min(int(b), size - 1) if b else size - 1
            else:  # bytes=-N 后缀区间
                start = max(0, size - int(b))
            if start >= size or start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(max(0, end - start + 1)))
        if path.suffix.lstrip(".") in ("html", "js", "css"):
            self.send_header("Cache-Control", "no-store")  # 防旧版前端缓存错配
        self.end_headers()
        if head_only:
            return
        try:
            with open(path, "rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = fh.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (ConnectionError, OSError):  # 播放器 seek 会中断旧请求，属正常
            pass

    def do_HEAD(self):
        try:
            p = self.path.split("?")[0]
            if p.startswith("/data/"):
                return self._file(DATA / p[len("/data/"):], head_only=True)
            if p in ("/", "/index.html", "/app.js", "/style.css"):
                return self._file(V2 / ("index.html" if p in ("/", "/index.html") else p.lstrip("/")), head_only=True)
            self.send_response(405)
            self.end_headers()
        except Exception:
            self.send_response(500)
            self.end_headers()

    def do_GET(self):
        try:
            p = self.path.split("?")[0]
            if p == "/" or p == "/index.html":
                return self._file(V2 / "index.html")
            if p in ("/app.js", "/style.css"):
                return self._file(V2 / p.lstrip("/"))
            if p.startswith("/data/"):
                rel = p[len("/data/"):]
                return self._file(DATA / rel)
            if p == "/api/state":
                return self._json(state_json())
            if p.startswith("/api/job/"):
                with LOCK:
                    j = JOBS_DB.get(p.split("/")[-1])
                return self._json({"ok": bool(j), "job": j})
            if p == "/api/jobs":
                with LOCK:
                    js = sorted(JOBS_DB.values(), key=lambda x: x["createdAt"], reverse=True)
                return self._json({"ok": True, "jobs": js[:50]})
            return self._json({"ok": False, "error": "not found"}, 404)
        except Exception as e:
            return self._json({"ok": False, "error": str(e)[:400]}, 500)

    def do_POST(self):
        try:
            ln = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln else {}
            p = self.path.split("?")[0]
            if p == "/api/boot":
                roots = [n for n in STATE["nodes"] if n["parentId"] is None]
                if roots:
                    return self._json({"ok": False, "error": "已存在根节点；如需重建请先 reset"})
                n = new_node(body.get("name") or "自习室·根", duration=float(body.get("duration") or 25))
                return self._json({"ok": True, "node": n})
            if p == "/api/child":
                parent = get_node(body.get("parentId") or "")
                if not parent:
                    return self._json({"ok": False, "error": "父节点不存在"})
                s, e = float(body.get("slotStart")), float(body.get("slotEnd"))
                if not (0 <= s < e <= parent["duration"]):
                    return self._json({"ok": False, "error": "插槽越界"})
                for k in children_of(parent["id"]):
                    ks, ke = k["slot"]["start"], k["slot"]["end"]
                    if s < ke - 1e-6 and e > ks + 1e-6:
                        return self._json({"ok": False, "error": f"与已有插槽 {ks}-{ke}s 交叉"})
                n = new_node(body.get("name") or "子节点", parent=parent,
                             slot={"start": s, "end": e}, duration=e - s)
                return self._json({"ok": True, "node": n})
            if p == "/api/gp":
                root = get_node(body.get("rootId") or "")
                if not root or root["parentId"]:
                    return self._json({"ok": False, "error": "rootId 无效"})
                tree = STATE["trees"][root["id"]]
                gp = tree["globalParams"]
                # 全局参数只剩提示词：分辨率/比例/帧率已归三栏通道配置，旧页面传入的三项一律忽略
                if "prompt" in body:
                    gp["prompt"] = body["prompt"]
                save_tree()
                return self._json({"ok": True, "globalParams": gp, "unified": tree_unified(tree)})
            if p == "/api/chpick":
                root = get_node(body.get("rootId") or "")
                if not root or root["parentId"]:
                    return self._json({"ok": False, "error": "rootId 无效"})
                kind = body.get("kind")
                if kind not in GEN_KINDS:
                    return self._json({"ok": False, "error": "kind 必须为 t2i/i2i/flf"})
                tree = STATE["trees"][root["id"]]
                picks = tree.get("picks") or {}
                tree["picks"] = picks
                cid = str(body.get("channelId") or "")
                if not cid:  # 清空该栏位 → 回退未统一，全局参数恢复可编辑
                    picks.pop(kind, None)
                    save_tree()
                    return self._json({"ok": True, "picks": picks, "unified": tree_unified(tree),
                                       "globalParams": tree["globalParams"]})
                ch = channel_def(cid)
                if not ch or ch["kind"] != kind:
                    return self._json({"ok": False, "error": f"通道 {cid} 不存在或不属于 {kind}"})
                pick = {"channelId": cid}
                for par in channel_params(ch):  # 只校验该通道真实拥有的参数（图片通道无帧率）
                    v = body.get(par)
                    allowed = [str(x) for x in (ch.get(OPTION_KEYS[par]) or [])]
                    if v is None or str(v) == "":
                        return self._json({"ok": False, "error": f"缺参数：{PARAM_LABELS[par]}"})
                    if str(v) not in allowed:
                        return self._json({"ok": False, "error":
                            f"通道「{ch['label']}」不支持{PARAM_LABELS[par]} {v}（可选：{', '.join(allowed)}）"})
                    pick[par] = str(v)
                picks[kind] = pick
                uni = tree_unified(tree)
                save_tree()
                return self._json({"ok": True, "picks": picks, "unified": uni,
                                   "globalParams": tree["globalParams"]})
            if p == "/api/frames":
                node = get_node(body.get("nodeId") or "")
                if not node:
                    return self._json({"ok": False, "error": "节点不存在"})
                if not node.get("clips"):
                    return self._json({"ok": False, "error": "本节点尚无成片：先跑首尾帧通道"})
                step = float(body.get("step") or (0.5 if node["duration"] <= 10 else 1.0))
                return self._json({"ok": True, "frames": extract_node_frames(node, step)})
            if p == "/api/at-frame":
                # 首尾帧只读引用：从节点序列抽指定时刻帧（384 宽缩略，带缓存），不拷贝存档
                node = get_node(body.get("nodeId") or "")
                if not node:
                    return self._json({"ok": False, "error": "节点不存在"})
                if not node.get("clips"):
                    return self._json({"ok": False, "error": "节点尚无成片"})
                try:
                    t = float(body.get("t") or 0)
                except (TypeError, ValueError):
                    return self._json({"ok": False, "error": "t 必须是数值（秒）"}, 400)
                t = max(0.0, min(t, float(node["duration"]) - 0.05))
                fdir = CLIPS / node["id"] / "frames"
                fdir.mkdir(parents=True, exist_ok=True)
                out = fdir / f"at-{t:.1f}.png"
                if not out.exists():
                    seq = node_sequence_video(node)
                    ff(("-y", "-ss", f"{t:.3f}", "-i", str(seq), "-frames:v", "1",
                        "-vf", "scale=384:-2", str(out)))
                return self._json({"ok": True, "t": round(t, 2), "file": f"clips/{node['id']}/frames/at-{t:.1f}.png"})
            if p == "/api/mount":
                # 本地挂载：上传本地图片作为根节点关键帧（落盘原文件，首尾帧引用同一文件，不复制）
                node = get_node(body.get("nodeId") or "")
                if not node:
                    return self._json({"ok": False, "error": "节点不存在"})
                if node["parentId"] is not None:
                    return self._json({"ok": False, "error": "本地挂载仅根节点可用（非根关键帧由图生图产出）"})
                du = str(body.get("dataUrl") or "")
                m = re.match(r"^data:image/(png|jpeg|jpg|webp);base64,(.+)$", du, re.S)
                if not m:
                    return self._json({"ok": False, "error": "仅支持 png / jpg / webp 的 dataURL"})
                try:
                    raw = base64.b64decode(m.group(2), validate=True)
                except Exception:
                    return self._json({"ok": False, "error": "图片 base64 解码失败"})
                if len(raw) > 30 * 1024 * 1024:
                    return self._json({"ok": False, "error": "图片超过 30MB"})
                ext = {"png": "png", "jpeg": "jpg", "jpg": "jpg", "webp": "webp"}[m.group(1)]
                rel = f"clips/{node['id']}/mounted-{uuid.uuid4().hex[:6]}.{ext}"
                (DATA / rel).parent.mkdir(parents=True, exist_ok=True)
                (DATA / rel).write_bytes(raw)
                set_keyframe(node, rel)
                return self._json({"ok": True, "assetImage": rel})
            if p == "/api/align":
                # 剪辑通道 · 全局对齐（本地 ffmpeg · 零积分）：关键帧 cover 缩放裁切到目标画幅后落盘新图并设为关键帧
                node = get_node(body.get("nodeId") or "")
                if not node:
                    return self._json({"ok": False, "error": "节点不存在"})
                if not node.get("assetImage"):
                    return self._json({"ok": False, "error": "节点尚无关键帧：先跑文生图 / 图生图 或本地挂载"})
                ch = channel_def(body.get("channelId") or "") or default_channel("align")
                if not ch or ch.get("kind") != "align":
                    return self._json({"ok": False, "error": "剪辑通道未注册（channels.json 缺 align 类别）"})
                res = str(body.get("resolution") or "").strip()
                asp = str(body.get("aspect") or "").strip()
                m = re.match(r"^(\d{2,4})\s*[×x]\s*(\d{2,4})$", res)
                if not m:
                    return self._json({"ok": False, "error": f"分辨率格式应为「宽×高」（如 768×416），收到「{res}」"})
                w, h = int(m.group(1)), int(m.group(2))
                if not (16 <= w <= 8192 and 16 <= h <= 8192):
                    return self._json({"ok": False, "error": f"分辨率超出范围（16–8192）：{w}×{h}"})
                allowed_asp = [str(x) for x in (ch.get("aspects") or [])]
                if asp not in allowed_asp:
                    return self._json({"ok": False, "error": f"剪辑通道不支持比例 {asp}（可选：{', '.join(allowed_asp)}）"})
                if not aspect_ok(w, h, asp):
                    return self._json({"ok": False, "error": f"分辨率 {w}×{h} 与比例 {asp} 不符：请选匹配的组合（如 16:9 → 768×416 / 1056×592）"})
                src = DATA / node["assetImage"]
                sz = image_size(src)
                rel = f"clips/{node['id']}/aligned-{uuid.uuid4().hex[:6]}.png"
                out = DATA / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                try:
                    ff(("-y", "-i", str(src), "-vf",
                        f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
                        "-frames:v", "1", str(out)))
                except RuntimeError as e:
                    return self._json({"ok": False, "error": f"ffmpeg 对齐失败：{e}"})
                ow, oh = image_size(out) or (None, None)
                if (ow, oh) != (w, h):
                    return self._json({"ok": False, "error": f"对齐结果 {ow}×{oh} 不等于目标 {w}×{h}"})
                cleared = max(0, len(node_materials(node)) - 1)  # 关键帧变更 → 素材帧集合重置
                set_keyframe(node, rel)
                return self._json({"ok": True, "assetImage": rel, "resolution": f"{w}×{h}", "aspect": asp,
                                   "from": (f"{sz[0]}×{sz[1]}" if sz else None), "materialsCleared": cleared})
            if p == "/api/node-video":
                node = get_node(body.get("nodeId") or "")
                if not node:
                    return self._json({"ok": False, "error": "节点不存在"})
                if not node.get("clips"):
                    return self._json({"ok": False, "error": "本节点尚无成片：先跑首尾帧通道"})
                f = node_sequence_cached(node)
                return self._json({"ok": True, "file": f"output/{f.name}", "segments": len(node["clips"])})
            if p == "/api/run":
                node = get_node(body.get("nodeId") or "")
                kind = body.get("channel")
                if not node:
                    return self._json({"ok": False, "error": "节点不存在"})
                if kind not in GEN_KINDS:
                    return self._json({"ok": False, "error": "通道必须为 t2i/i2i/flf"})
                ch = pick_channel(STATE["trees"][node["rootId"]], kind)
                if not ch:
                    return self._json({"ok": False, "error": f"{kind} 类别无注册通道"})
                if not ch.get("webappId"):
                    return self._json({"ok": False, "error": f"通道「{ch['label']}」未绑定真实 webappId（预留），不能提交"})
                if kind == "t2i":
                    if node["parentId"] is not None:
                        return self._json({"ok": False, "error": "文生图仅根节点可用"})
                    est = float(ch.get("est") or 15)
                    spend_guard(est)
                    j = job_new(node["id"], "t2i", est=est, channelId=ch["id"], prompt=body.get("prompt"))
                    job_run(run_t2i, j)
                    return self._json({"ok": True, "jobs": [j["id"]]})
                if kind == "i2i":
                    # 关键帧/素材帧唯一来源：keyframe=参考父关键帧（仅子节点）；material=参考自身关键帧（一次一张）
                    mode = str(body.get("mode") or "")
                    if mode not in ("keyframe", "material"):
                        mode = "material" if node.get("assetImage") else "keyframe"
                    if node["parentId"] is None and mode != "material":
                        return self._json({"ok": False, "error": "根节点关键帧由文生图 / 本地挂载产生；图生图只用于素材帧"})
                    if mode == "keyframe":
                        parent = get_node(node["parentId"] or "")
                        if not parent or not parent.get("assetImage"):
                            return self._json({"ok": False, "error": "父节点尚无关键帧：子关键帧需以父关键帧为参考图图生图生成"})
                    if mode == "material" and not node.get("assetImage"):
                        return self._json({"ok": False, "error": "本节点尚无关键帧：素材帧需以自身关键帧为参考图图生图生成"})
                    est = float(ch.get("est") or 25)
                    spend_guard(est)
                    j = job_new(node["id"], "i2i", est=est, channelId=ch["id"], mode=mode, prompt=body.get("prompt"))
                    job_run(run_i2i, j)
                    return self._json({"ok": True, "jobs": [j["id"]]})
                duration = int(body.get("duration") or 5)
                if duration not in (5, 10):
                    return self._json({"ok": False, "error": "首尾帧时长仅支持 5 或 10 秒"})
                mats = node_materials(node)
                if not mats:
                    return self._json({"ok": False, "error": "本节点尚无素材帧集合：先产出关键帧，再生成素材帧"})
                slots = ref_slots(ch)[:2]
                refs = body.get("refs")
                refs = [0] if refs is None else refs
                if not isinstance(refs, list) or not refs:
                    return self._json({"ok": False, "error": "参考图选择无效（refs 不能为空）"})
                try:
                    refs = [int(x) for x in refs]
                except (TypeError, ValueError):
                    return self._json({"ok": False, "error": "参考图索引必须是整数"})
                if len(refs) > len(slots):
                    return self._json({"ok": False, "error": f"通道「{ch['label']}」最多支持 {len(slots)} 张参考图"})
                if any(i < 0 or i >= len(mats) for i in refs):
                    return self._json({"ok": False, "error": f"参考图索引越界（素材帧集合共 {len(mats)} 张）"})
                count = max(1, min(int(body.get("count") or 1), 4))
                est_key = "est10" if duration > 5 else "est5"
                each = float(ch.get(est_key) or (105 if duration > 5 else 50))
                spend_guard(each * count)
                js = []
                for _ in range(count):
                    j = job_new(node["id"], "flf", duration=duration, channelId=ch["id"],
                                prompt=body.get("prompt"), est=each, refs=refs)
                    job_run(run_flf, j)
                    js.append(j["id"])
                return self._json({"ok": True, "jobs": js})
            if p == "/api/compose":
                if not COMPOSE_LOCK.acquire(blocking=False):
                    return self._json({"ok": False, "error": "已有合成在进行，请稍候（防并发写同一 final.mp4）"})
                try:
                    rel, seams = compose_tree()
                finally:
                    COMPOSE_LOCK.release()
                return self._json({"ok": True, "file": rel, "seams": seams})
            if p == "/api/seamcheck":
                rel = str(body.get("file") or "output/final.mp4")
                target = (DATA / rel).resolve()
                if os.path.commonpath([str(target), str(DATA.resolve())]) != str(DATA.resolve()):
                    return self._json({"ok": False, "error": "forbidden"}, 403)
                try:
                    times = [float(t) for t in (body.get("times") or [])][:20]
                except (TypeError, ValueError):
                    return self._json({"ok": False, "error": "times 必须是数值列表（最多 20 个采样点）"}, 400)
                return self._json({"ok": True, "diag": seam_diag(rel, times)})
            if p == "/api/stop":
                global STOP
                STOP = bool(body.get("on", True))
                return self._json({"ok": True, "stop": STOP})
            if p == "/api/reset":
                with LOCK:
                    STATE.update({"trees": {}, "nodes": [], "seq": 1})
                    save_tree()
                return self._json({"ok": True})
            if p == "/api/delete":
                node = get_node(body.get("nodeId") or "")
                if not node:
                    return self._json({"ok": False, "error": "节点不存在"})

                def collect(nid):
                    out = [nid]
                    for k in children_of(nid):
                        out += collect(k["id"])
                    return out

                ids = collect(node["id"])
                with LOCK:
                    active = [j for j in JOBS_DB.values()
                              if j.get("status") in ("QUEUED", "RUNNING") and j.get("nodeId") in ids]
                if active:
                    return self._json({"ok": False, "error": f"有 {len(active)} 个任务未完成，先等待完成或紧急停止后再删"})
                with LOCK:
                    STATE["nodes"] = [n for n in STATE["nodes"] if n["id"] not in ids]
                    if node["parentId"] is None:
                        STATE["trees"].pop(node["id"], None)
                    save_tree()
                return self._json({"ok": True, "deleted": ids})
            return self._json({"ok": False, "error": "not found"}, 404)
        except Exception as e:
            return self._json({"ok": False, "error": str(e)[:400]}, 500)


def main():
    # 启动清洗：任何落盘文件中的真实 key 一律脱敏
    for jf in JOBS.glob("*.json"):
        txt = jf.read_text(encoding="utf-8")
        if KEY in txt:
            jf.write_text(txt.replace(KEY, "***"), encoding="utf-8")
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8899
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"TVB v2 server on http://127.0.0.1:{port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
