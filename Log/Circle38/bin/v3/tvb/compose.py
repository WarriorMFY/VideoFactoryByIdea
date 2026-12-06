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

            base = media.normalize_sequence(node, "cmp")
            base_dur = media.clip_duration(base)
            if base_dur is None:
                raise RuntimeError(f"节点「{node['name']}」序列时长解析失败")
            if base_dur + 0.12 < T:
                raise RuntimeError(
                    f"节点「{node['name']}」序列 {base_dur:.2f}s 不足标称 {T:.2f}s：先补段或调整节点时长")

            if not kids:
                out = C.TMP / f"cmp-{node['id']}-{tag}.mp4"
                media.trim_exact(base, out, 0, T)
                return out

            inputs = ["-i", str(base)]
            rendered = []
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
                rendered.append((s, e, cp))
                inputs += ["-i", str(cp)]

            parts, labels = [], []
            n_seg, prev = 0, 0.0
            for idx, (s, e, cp) in enumerate(rendered, start=1):
                if s > prev + 1e-6:
                    parts.append(f"[0:v]trim=start={prev:.3f}:end={s:.3f},setpts=PTS-STARTPTS[g{n_seg}]")
                    labels.append(f"[g{n_seg}]")
                    n_seg += 1
                parts.append(f"[{idx}:v]trim=0:{(e - s):.3f},setpts=PTS-STARTPTS[c{n_seg}]")
                labels.append(f"[c{n_seg}]")
                n_seg += 1
                prev = e
            if T > prev + 1e-6:
                parts.append(f"[0:v]trim=start={prev:.3f}:end={T:.3f},setpts=PTS-STARTPTS[t0]")
                labels.append("[t0]")
                n_seg += 1
            graph = ";".join(parts) + ";" + "".join(labels) + f"concat=n={n_seg}:v=1:a=0[v]"
            out = C.TMP / f"cmp-{node['id']}-{tag}.mp4"
            media.ff(("-y", *inputs, "-filter_complex", graph, "-map", "[v]",
                      "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                      "-pix_fmt", "yuv420p", "-an", str(out)), timeout=1800)
            return out

        rendered_root = render(root, 0.0)
        final = C.OUT / out_name
        shutil.copyfile(rendered_root, final)
        meta = {
            "treeId": root["id"], "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "engine": "dfs", "nodes": len(ids), "duration": float(root["duration"]),
            "seams": seams,
        }
        jsave(C.OUT / (Path(out_name).stem + ".meta.json"), meta)
        return "output/" + out_name, seams
    finally:
        COMPOSE_LOCK.release()
