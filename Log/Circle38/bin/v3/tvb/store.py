"""树 / 账本 / 任务的唯一状态持有者：JSON 落盘，写盘走临时文件原子替换。"""
import json
import threading
import time
import uuid

from . import config as C


def jload(path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def jsave(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


class Store:
    def __init__(self):
        self.lock = threading.RLock()
        self.state = jload(C.TREE_FILE, {"trees": {}, "nodes": [], "seq": 1})
        self.ledger = jload(C.LEDGER_FILE, {"budget": C.BUDGET, "spent": 0.0, "entries": []})
        self.jobs = {}
        for jf in C.JOBS.glob("*.json"):
            try:
                j = jload(jf, None)
                if j:
                    self.jobs[j["id"]] = j
            except (OSError, ValueError, KeyError):
                pass
        self._migrate()

    # ── 旧数据迁移：节点 = 一组关键帧 ──
    def _migrate(self):
        """单关键帧旧数据 → keyframes 列表第一项并启用；旧 clips（无 start 键）按生成顺序接尾迁移为占位。
        节点 = keyframes [{id, file, created, materials, clips}] + activeKeyframeId（唯一启用）；assetImage 为启用帧镜像。"""
        changed = False
        for n in self.state.get("nodes", []):
            if "keyframes" not in n:
                mats = n.pop("materials", []) or []
                clips = n.pop("clips", []) or []
                kfs, active = [], None
                if n.get("assetImage"):
                    kf = {"id": "kf" + uuid.uuid4().hex[:8], "file": n["assetImage"],
                          "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                          "materials": mats, "clips": clips}
                    kfs = [kf]
                    active = kf["id"]
                n["keyframes"] = kfs
                n["activeKeyframeId"] = active
                changed = True
            T = float(n.get("duration") or 0)
            for kf in n.get("keyframes") or []:
                acc = 0.0
                for c in kf.get("clips") or []:
                    if "start" in c:
                        if c.get("end") is not None:
                            acc = max(acc, float(c["end"]))
                        continue
                    s = acc
                    e = min(s + float(c.get("seconds") or 0), T) if T else 0.0
                    if e - s >= 0.3:
                        c["start"], c["end"] = round(s, 3), round(e, 3)
                        acc = e
                    else:
                        c["start"], c["end"] = None, None
                    changed = True
        if changed:
            self.save_tree()

    # ── 落盘 ──
    def save_tree(self):
        with self.lock:
            jsave(C.TREE_FILE, self.state)

    def save_ledger(self):
        with self.lock:
            jsave(C.LEDGER_FILE, self.ledger)

    # ── 节点 ──
    def node(self, nid):
        for n in self.state["nodes"]:
            if n["id"] == nid:
                return n
        return None

    def children(self, nid):
        return [n for n in self.state["nodes"] if n.get("parentId") == nid]

    def roots(self):
        return [n for n in self.state["nodes"] if n.get("parentId") is None]

    def subtree_ids(self, nid):
        out, stack = [], [nid]
        while stack:
            cur = stack.pop()
            out.append(cur)
            stack.extend(k["id"] for k in self.children(cur))
        return out

    def new_node(self, name, parent=None, slot=None, duration=10.0):
        with self.lock:
            nid = "n" + str(self.state["seq"])
            self.state["seq"] += 1
            n = {
                "id": nid,
                "name": name,
                "parentId": parent["id"] if parent else None,
                "rootId": parent["rootId"] if parent else nid,
                "duration": float(duration),
                "slot": slot,
                "keyframeT": float(duration) / 2,
                "assetImage": None,   # 启用关键帧镜像（节点图标同一文件）
                "keyframes": [],      # 一组关键帧 [{id, file, created, materials, clips}]：每关键帧自带素材帧集合与素材视频集合
                "activeKeyframeId": None,  # 唯一启用指针（= 列表当前选中项；合成/图标/父参考图均以此为准）
                "firstFrame": None,   # 兼容旧数据字段（首尾帧一律走引用，不落拷贝）
                "lastFrame": None,
            }
            self.state["nodes"].append(n)
            if parent is None:
                self.state["trees"][nid] = {"picks": {}}
            self.save_tree()
            return n

    # ── 关键帧列表（每关键帧自带素材帧集合与素材视频集合；唯一启用） ──
    @staticmethod
    def active_keyframe(node):
        """当前启用关键帧（= 列表当前选中项）；无则 None。"""
        kid = node.get("activeKeyframeId")
        for k in node.get("keyframes") or []:
            if k.get("id") == kid:
                return k
        return None

    @staticmethod
    def keyframe_materials(kf):
        """某关键帧的素材帧有效视图：第一帧恒等于关键帧（同一文件引用）。"""
        mats = kf.get("materials") or []
        key = kf.get("file")
        if key and (not mats or mats[0].get("file") != key):
            return [{"file": key, "source": "keyframe"}] + [m for m in mats if m.get("file") != key]
        return [dict(m) for m in mats]

    @staticmethod
    def node_materials(node):
        """启用关键帧的素材帧集合有效视图（帧页/视频参考图唯一来源）。"""
        kf = Store.active_keyframe(node)
        return Store.keyframe_materials(kf) if kf else []

    def append_keyframe(self, node, rel, extra=None):
        """生成一个关键帧 = 向列表追加（不挤掉旧帧）；新帧初始素材帧集合 = [自己]
        （详情字段 origin/prompt/refs 随 extra 一并落盘）；仅当当前无启用时自动启用。"""
        with self.lock:
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            first = {"file": rel, "source": "keyframe", "created": now}
            if extra:
                first.update(extra)
            kf = {"id": "kf" + uuid.uuid4().hex[:8], "file": rel,
                  "created": now, "materials": [first], "clips": []}
            node.setdefault("keyframes", []).append(kf)
            if not self.active_keyframe(node):
                node["activeKeyframeId"] = kf["id"]
                node["assetImage"] = rel
            self.save_tree()
            return kf

    def pick_keyframe(self, node, kid):
        """切换启用关键帧（= 列表选中项）：assetImage 镜像同步；失败返回 None。"""
        kf = next((k for k in node.get("keyframes") or [] if k.get("id") == kid), None)
        if not kf:
            return None
        with self.lock:
            node["activeKeyframeId"] = kid
            node["assetImage"] = kf["file"]
            self.save_tree()
        return kf

    def add_material(self, node, rel, job_id=None, extra=None):
        """素材帧追加（图生图一次一张）：追加进启用关键帧的素材帧集合
        （详情字段 origin/prompt/refs 随 extra 一并落盘）。"""
        with self.lock:
            kf = self.active_keyframe(node)
            if not kf:
                raise RuntimeError("本节点尚无启用关键帧：素材帧必须归属于某个关键帧")
            mats = self.keyframe_materials(kf)
            rec = {"file": rel, "source": "material",
                   "created": time.strftime("%Y-%m-%d %H:%M:%S"), "jobId": job_id}
            if extra:
                rec.update(extra)
            mats.append(rec)
            kf["materials"] = mats
            self.save_tree()

    def add_clip(self, node, clip):
        """素材视频追加（首尾帧通道一次一段）：追加进启用关键帧的素材视频集合。"""
        with self.lock:
            kf = self.active_keyframe(node)
            if not kf:
                raise RuntimeError("本节点尚无启用关键帧：视频段必须归属于某个关键帧")
            kf.setdefault("clips", []).append(clip)
            self.save_tree()

    def add_audio(self, node, rec):
        """素材音轨追加（本地挂载/音频通道一次一段）：追加进启用关键帧的素材音轨集合。"""
        with self.lock:
            kf = self.active_keyframe(node)
            if not kf:
                raise RuntimeError("本节点尚无启用关键帧：音轨段必须归属于某个关键帧")
            kf.setdefault("audios", []).append(rec)
            self.save_tree()

    def update_active_keyframe(self, node, rel):
        """剪辑对齐回写：替换启用关键帧文件，素材帧集合重置为 [新文件]（视频段保留）。"""
        with self.lock:
            kf = self.active_keyframe(node)
            if not kf:
                raise RuntimeError("本节点尚无启用关键帧")
            kf["file"] = rel
            kf["materials"] = [{"file": rel, "source": "align",
                                "origin": "剪辑对齐（本地 ffmpeg · cover 裁切）",
                                "prompt": "", "refs": [],
                                "created": time.strftime("%Y-%m-%d %H:%M:%S")}]
            node["assetImage"] = rel
            self.save_tree()

    def delete_subtree(self, nid):
        ids = self.subtree_ids(nid)
        node = self.node(nid)
        with self.lock:
            self.state["nodes"] = [n for n in self.state["nodes"] if n["id"] not in ids]
            if node and node["parentId"] is None:
                self.state["trees"].pop(node["id"], None)
            self.save_tree()
        return ids

    def reset(self):
        with self.lock:
            self.state.update({"trees": {}, "nodes": [], "seq": 1})
            self.save_tree()

    # ── 任务 ──
    def job(self, jid):
        with self.lock:
            return self.jobs.get(jid)

    def job_values(self):
        with self.lock:
            return list(self.jobs.values())

    def job_save(self, j):
        with self.lock:
            self.jobs[j["id"]] = j
            jsave(C.JOBS / f"{j['id']}.json", j)

    def job_new(self, node_id, kind, **meta):
        j = {
            "id": "j" + uuid.uuid4().hex[:10],
            "nodeId": node_id, "kind": kind,
            "status": "QUEUED", "progress": 0, "error": None,
            "taskId": None, "charged": None, "file": None,
            "createdAt": time.strftime("%Y-%m-%d %H:%M:%S"), "meta": meta,
        }
        self.job_save(j)
        return j

    # ── 账本 ──
    def ledger_add(self, entry):
        with self.lock:
            self.ledger["entries"].append(entry)
            self.ledger["spent"] = round(float(self.ledger["spent"]) + float(entry.get("charged") or 0), 2)
            jsave(C.LEDGER_FILE, self.ledger)
