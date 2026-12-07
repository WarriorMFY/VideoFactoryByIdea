"""DFS 递归合成器：多子节点、任意深度。

合成语义（纯结构拼接，不做任何后期溶解/掩盖）：
    某节点成片 = 自身序列在「未被插槽覆盖」的时段的片段
               + 每个子节点成片精确裁到插槽长度
               + 递归（子节点成片本身又由它的子节点构成）
根节点最终成片精确到根节点标称时长。

实现：自底向上逐节点渲染 tmp mp4；单节点一次 filter_complex（trim+concat）。
"""
import copy
import shutil
import threading
import time
import uuid
from pathlib import Path

from . import config as C
from . import jobs
from . import media
from .store import jsave

COMPOSE_LOCK = threading.Lock()


def busy():
    return COMPOSE_LOCK.locked()


def _subtree(nodes, nid):
    by_parent = {}
    for n in nodes:
        if n.get("parentId"):
            by_parent.setdefault(n["parentId"], []).append(n)
    out, stack = [], [nid]
    while stack:
        cur = stack.pop()
        out.append(cur)
        stack.extend(k["id"] for k in by_parent.get(cur, []))
    return out


def compose_tree(store, root_id=None, out_name="final.mp4"):
    """返回 (相对路径, seams)。seams 带成片绝对时刻（absIn/absOut），供接缝诊断。"""
    if not COMPOSE_LOCK.acquire(blocking=False):
        raise RuntimeError("已有合成在进行，请稍候（防并发写同一成片）")
    try:
        with store.lock:
            nodes = copy.deepcopy(store.state["nodes"])
        by_id = {n["id"]: n for n in nodes}
        if root_id:
            root = by_id.get(root_id)
            if not root or root.get("parentId") is not None:
                raise RuntimeError("rootId 无效：必须指向一棵树的根节点")
        else:
            roots = [n for n in nodes if not n.get("parentId")]
            if len(roots) != 1:
                raise RuntimeError(f"当前 {len(roots)} 棵树：合成需明确 rootId")
            root = roots[0]
        ids = _subtree(nodes, root["id"])
        active = jobs.active_jobs_for(store, ids)
        if active:
            raise RuntimeError(f"有 {len(active)} 个任务未完成，不能合成（防止用到不完整素材）")

        tag = uuid.uuid4().hex[:6]
        kids_of = {}
        for n in nodes:
            if n.get("parentId"):
                kids_of.setdefault(n["parentId"], []).append(n)
        seams = []

        def render(node, offset):
            """渲染 node 的完整序列（长度 = node.duration），返回 tmp 路径。offset=在根时间轴上的起点。"""
            T = float(node["duration"])
            gaps = media.placement_gaps(node)
            if gaps:
                gs = "、".join(f"{s:g}–{e:g}s" for s, e in gaps)
                raise RuntimeError(
                    f"节点「{node['name']}」序列未占满：{gs} 未占位（合成要求 0–{T:g}s 全程被素材视频占位覆盖）")
            kids = sorted(kids_of.get(node["id"], []), key=lambda k: (k.get("slot") or {}).get("start", 0))
            prev = 0.0
            for k in kids:
                s, e = float(k["slot"]["start"]), float(k["slot"]["end"])
                if s < prev - 1e-6:
                    raise RuntimeError(f"「{node['name']}」的子插槽交叉（{s}s 早于上一插槽终点 {prev}s）")
                if s < -1e-6 or e > T + 1e-6 or e - s <= 1e-6:
                    raise RuntimeError(f"「{k['name']}」插槽 {s}–{e}s 越界（父序列 0–{T}s）")
                prev = e

            placed = media.placed_clips(node)
            if not placed:
                raise RuntimeError(f"节点「{node['name']}」尚无素材视频占位：先在素材视频集合中定义 [start,end]")

            # ① 直通：无子节点 + 单段整段覆盖 [0,T] → 直接返回源文件（零编码、零后期）
            if not kids and len(placed) == 1:
                c0 = placed[0]
                d0 = media.clip_duration(C.DATA / c0["file"]) or 0.0
                if (float(c0["start"]) <= 1e-6 and float(c0["end"]) >= T - 1e-6
                        and T - 0.12 <= d0 <= T + 0.12):
                    return C.DATA / c0["file"]

            # ② 组装时间轴片段：父段被插槽切开的部分 + 子节点成片（整段）
            pieces = []
            if kids:
                free, prev = [], 0.0
                for k in kids:
                    s, e = float(k["slot"]["start"]), float(k["slot"]["end"])
                    if s > prev + 1e-6:
                        free.append((prev, s))
                    prev = max(prev, e)
                if T > prev + 1e-6:
                    free.append((prev, T))
                for a, b in free:
                    for c in placed:
                        s, e = float(c["start"]), float(c["end"])
                        a2, b2 = max(a, s), min(b, e)
                        if b2 - a2 > 1e-6:
                            pieces.append({"a": a2, "b": b2, "off": a2 - s,
                                           "src": C.DATA / c["file"]})
                for k in kids:
                    s, e = float(k["slot"]["start"]), float(k["slot"]["end"])
                    seams.append({
                        "node": k["id"], "name": k["name"],
                        "seamIn": round(s, 2), "seamOut": round(e, 2),
                        "absIn": round(offset + s, 2), "absOut": round(offset + e, 2),
                    })
                    cp = render(k, offset + s)
                    cd = media.clip_duration(cp)
                    if cd is not None and cd + 0.12 < (e - s):
                        raise RuntimeError(
                            f"子节点「{k['name']}」序列 {cd:.2f}s 不足插槽 {e - s:.2f}s：需补段或调整插槽（不静默定格）")
                    pieces.append({"a": s, "b": e, "off": 0.0, "src": cp})
            else:
                for c in placed:
                    pieces.append({"a": float(c["start"]), "b": float(c["end"]),
                                   "off": 0.0, "src": C.DATA / c["file"]})
            pieces.sort(key=lambda p: p["a"])

            # ③ 同规格校验：尺寸/帧率/像素格式/SAR 不一致就拒绝（只拼接，不做缩放/变帧率）
            specs = [media.video_spec(p["src"]) for p in pieces]
            base = specs[0]
            if not base:
                raise RuntimeError(f"节点「{node['name']}」首段规格解析失败：{pieces[0]['src'].name}")
            for i, sp in enumerate(specs[1:], start=2):
                if media.spec_key(sp) != media.spec_key(base):
                    raise RuntimeError(
                        f"节点「{node['name']}」第 {i} 段规格与首段不一致"
                        f"（{media.spec_text(sp)} vs {media.spec_text(base)}）："
                        f"本版只做拼接剪辑，不缩放/不变帧率；请先统一各段规格")

            # ④ 一次 filter：trim + concat（无 scale / 无 fps / 无任何滤镜）
            inputs, parts, labels = [], [], []
            for i, p in enumerate(pieces):
                inputs += ["-i", str(p["src"])]
                parts.append(f"[{i}:v]trim=start={p['off']:.3f}:"
                             f"end={p['off'] + (p['b'] - p['a']):.3f},setpts=PTS-STARTPTS[s{i}]")
                labels.append(f"[s{i}]")
            graph = ";".join(parts) + ";" + "".join(labels) + f"concat=n={len(pieces)}:v=1:a=0[v]"
            out = C.TMP / f"cmp-{node['id']}-{tag}.mp4"
            media.ff(("-y", *inputs, "-filter_complex", graph, "-map", "[v]",
                      "-t", f"{T:.3f}",
                      "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                      "-pix_fmt", base["pix"], "-an", str(out)), timeout=7200)
            return out

        rendered_root = render(root, 0.0)
        # 混流：音轨只做「裁剪 + 拼接」（缺口补静音），视频流原样拷贝
        audio = media.audio_edit(root, float(root["duration"]))
        final = C.OUT / out_name
        final.with_suffix(".meta.json").unlink(missing_ok=True)
        if audio:
            media.mux_audio(rendered_root, audio, final, float(root["duration"]))
            audio.unlink(missing_ok=True)
        else:
            shutil.copyfile(rendered_root, final)
        meta = {
            "treeId": root["id"], "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "engine": "dfs", "nodes": len(ids), "duration": float(root["duration"]),
            "mode": ("direct" if str(rendered_root).startswith(str(C.CLIPS)) else "splice"),
            "audio": bool(audio),
            "seams": seams,
        }
        jsave(C.OUT / (Path(out_name).stem + ".meta.json"), meta)
        return "output/" + out_name, seams
    finally:
        COMPOSE_LOCK.release()
