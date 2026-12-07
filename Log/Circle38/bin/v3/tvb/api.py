"""HTTP 路由：静态文件（Range/206）+ JSON API。"""
import base64
import json
import os
import re
import shutil
import time
import uuid
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from . import compose
from . import config as C
from . import jobs
from . import media
from . import runners
from .channels import ref_slots
from .context import STORE, REG, RH
from .store import Store, jload, jsave


# ── 状态视图 ──
def _derive_seams(nodes, tree_id):
    """旧成片无 meta.seams 时按当前树结构推导（DFS 绝对时刻）。"""
    by_parent = {}
    for n in nodes:
        if n.get("parentId"):
            by_parent.setdefault(n["parentId"], []).append(n)
    seams = []

    def walk(nid, offset):
        for k in sorted(by_parent.get(nid, []), key=lambda x: x["slot"]["start"]):
            s, e = k["slot"]["start"], k["slot"]["end"]
            seams.append({"node": k["id"], "name": k.get("name"), "seamIn": s, "seamOut": e,
                          "absIn": round(offset + s, 2), "absOut": round(offset + e, 2)})
            walk(k["id"], offset + s)

    walk(tree_id, 0.0)
    return seams


def _final_view():
    fm = C.OUT / "final.mp4"
    if not fm.exists():
        return None
    meta = jload(C.OUT / "final.meta.json", {}) or {}
    with STORE.lock:
        roots = STORE.roots()
        tree_id = meta.get("treeId") or (roots[0]["id"] if len(roots) == 1 else None)
        seams = meta.get("seams")
        if seams is None and tree_id:
            seams = _derive_seams(STORE.state["nodes"], tree_id)
        meta = {
            "treeId": tree_id,
            "created": meta.get("created") or time.strftime("%Y-%m-%d %H:%M:%S",
                                                            time.localtime(fm.stat().st_mtime)),
            "seams": seams or [],
            "engine": meta.get("engine"),
            "nodes": meta.get("nodes"),
            "duration": meta.get("duration"),
            "mode": meta.get("mode"),
            "audio": bool(meta.get("audio")),
        }
        jsave(C.OUT / "final.meta.json", meta)
        return {"file": "output/final.mp4", "mtime": int(fm.stat().st_mtime),
                "size": fm.stat().st_size, "treeId": meta["treeId"],
                "seams": meta["seams"], "created": meta["created"],
                "engine": meta.get("engine"), "nodes": meta.get("nodes"),
                "duration": meta.get("duration"), "mode": meta.get("mode"),
                "audio": bool(meta.get("audio"))}


def _trees_view():
    with STORE.lock:
        return {rid: {**dict(t), "unified": REG.unified(t)} for rid, t in STORE.state["trees"].items()}


def _node_view(n):
    """节点对外视图：启用关键帧投影（assetImage/materials/clips）+ 关键帧列表摘要（不回传旧帧全量数据）。"""
    kf = Store.active_keyframe(n)
    kfl = [{"id": k["id"], "file": k["file"], "created": k.get("created"),
            "mats": len(Store.keyframe_materials(k)), "clips": len(k.get("clips") or []),
            "active": k["id"] == n.get("activeKeyframeId")}
           for k in n.get("keyframes") or []]
    v = {k: val for k, val in n.items() if k != "keyframes"}
    v["assetImage"] = (kf or {}).get("file")
    v["materials"] = STORE.node_materials(n)
    v["clips"] = (kf or {}).get("clips") or []
    v["audios"] = (kf or {}).get("audios") or []   # 素材音轨集合（音轨页；目前无音频通道，通常为空）
    v["keyframeList"] = kfl
    return v


def state_json():
    balance = RH.remain()  # 网络调用移出状态锁：缓存命中时瞬时，未命中最多阻塞本请求
    with STORE.lock:
        payload = {
            "ok": True,
            "nodes": json.loads(json.dumps([_node_view(n) for n in STORE.state["nodes"]])),
            "trees": _trees_view(),
            "channels": REG.channels,
            "params": list(REG.params),
            "paramLabels": REG.labels,
            "paramOptionKeys": REG.option_keys,
            "promptFlags": REG.flags,
            "seq": STORE.state["seq"],
            "ledger": json.loads(json.dumps(STORE.ledger)),
            "balance": balance,
            "budgetLeft": round(float(STORE.ledger["budget"]) - float(STORE.ledger["spent"]), 2),
            "reserved": jobs.reserved_points(STORE),
            "stop": jobs.STOP,
            "composeBusy": compose.busy(),
            "canvas": list(C.CANVAS),
            "final": _final_view(),
            "registryNote": REG.raw.get("note"),
        }
    return payload


def _err(msg, code=200):
    return {"ok": False, "error": msg}, code


# ── 剪辑·自环拓展：输入解析（节点/段/复制区间）与通道取用 ──
def _loop_spec(node, body):
    """解析并校验拓展输入；返回 {clips, idx, clip, dur, start, end}，非法抛 RuntimeError。"""
    clips = media.node_clips(node)
    if not clips:
        raise RuntimeError("本节点尚无素材视频段：先跑首尾帧通道生成段")
    try:
        idx = int(body.get("index"))
    except (TypeError, ValueError):
        raise RuntimeError("index 必须是整数（素材视频集合下标）")
    if idx < 0 or idx >= len(clips):
        raise RuntimeError(f"素材视频索引 {idx} 越界（共 {len(clips)} 段）")
    c = clips[idx]
    dur = float(c.get("seconds") or 0) or (media.clip_duration(C.DATA / c["file"]) or 0)
    if dur <= 0:
        raise RuntimeError("本段时长解析失败：无法确定复制区间")
    try:
        s = 0.0 if body.get("start") in (None, "") else float(body.get("start"))
        e = dur if body.get("end") in (None, "") else float(body.get("end"))
    except (TypeError, ValueError):
        raise RuntimeError("复制区间 start/end 必须是数值（秒，相对段内）")
    if not (0 <= s < e <= dur + 0.12):
        raise RuntimeError(f"复制区间越界：须在 [0, {dur:.2f}s] 内且 start < end")
    if e - s < 0.3:
        raise RuntimeError("复制区间至少 0.3s（不拉伸、不定格）")
    return {"clips": clips, "idx": idx, "clip": c, "dur": dur,
            "start": round(s, 3), "end": round(e, 3)}


def _loop_channel():
    ch = REG.default("loop")
    if not ch or ch.get("kind") != "loop":
        raise RuntimeError("剪辑通道未注册（channels.json 缺 loop 类别）")
    return ch


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    # ── 基础响应 ──
    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, head_only=False):
        path = Path(path)
        try:  # 防路径穿越：只允许 v3 与 data/ 之内（commonpath 防同前缀绕过）
            rp = path.resolve()
            if not any(os.path.commonpath([str(rp), str(r)]) == str(r)
                       for r in (C.BASE.resolve(), C.DATA.resolve())):
                raise ValueError("forbidden")
        except Exception:
            return self._json({"ok": False, "error": "forbidden"}, 403)
        if not path.exists() or not path.is_file():
            return self._json({"ok": False, "error": "not found"}, 404)
        size = path.stat().st_size
        ctype = {"html": "text/html; charset=utf-8", "js": "application/javascript; charset=utf-8",
                 "css": "text/css; charset=utf-8", "json": "application/json; charset=utf-8",
                 "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp",
                 "mp4": "video/mp4"}.get(path.suffix.lstrip(".").lower(), "application/octet-stream")
        # HTTP Range（视频拖动/段条 seek 必需）
        start, end, code = 0, size - 1, 200
        rng = (self.headers.get("Range") or "").strip()
        m = re.match(r"bytes=(\d*)-(\d*)$", rng) if rng else None
        if m and size > 0 and (m.group(1) or m.group(2)):
            a, b = m.group(1), m.group(2)
            if a:
                start = int(a)
                end = min(int(b), size - 1) if b else size - 1
            else:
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
        if path.suffix.lstrip(".").lower() in ("html", "js", "css"):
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
        except (ConnectionError, OSError):
            pass

    def _static_route(self, p, head_only=False):
        if p in ("/", "/index.html"):
            return self._file(C.BASE / "index.html", head_only)
        if p in ("/style.css",):
            return self._file(C.BASE / "style.css", head_only)
        if p.startswith("/js/") and "/" not in p[4:]:
            return self._file(C.BASE / "js" / p[4:], head_only)
        if p.startswith("/data/"):
            return self._file(C.DATA / p[len("/data/"):], head_only)
        return None

    # ── HEAD / GET ──
    def do_HEAD(self):
        try:
            p = self.path.split("?")[0]
            if p.startswith("/data/") or p in ("/", "/index.html", "/style.css") or p.startswith("/js/"):
                return self._static_route(p, head_only=True) or self._json({"ok": False}, 404)
            self.send_response(405)
            self.end_headers()
        except Exception:
            self.send_response(500)
            self.end_headers()

    def do_GET(self):
        try:
            p = self.path.split("?")[0]
            if p.startswith("/data/") or p in ("/", "/index.html", "/style.css") or p.startswith("/js/"):
                return self._static_route(p) or self._json({"ok": False, "error": "not found"}, 404)
            if p == "/api/state":
                return self._json(state_json())
            if p.startswith("/api/job/"):
                j = STORE.job(p.split("/")[-1])
                return self._json({"ok": bool(j), "job": j})
            if p == "/api/jobs":
                js = sorted(STORE.job_values(), key=lambda x: x.get("createdAt") or "", reverse=True)
                return self._json({"ok": True, "jobs": js[:50]})
            return self._json({"ok": False, "error": "not found"}, 404)
        except Exception as e:
            return self._json({"ok": False, "error": str(e)[:400]}, 500)

    # ── POST ──
    def do_POST(self):
        try:
            ln = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln else {}
            p = self.path.split("?")[0]
            # 连字符路由 → 下划线方法名（at-frame → _api_at_frame）
            handler = getattr(self, "_api_" + p.rsplit("/", 1)[-1].replace("-", "_"), None)
            if not handler:
                return self._json({"ok": False, "error": "not found"}, 404)
            if not p.startswith("/api/"):
                return self._json({"ok": False, "error": "not found"}, 404)
            return handler(body)
        except Exception as e:
            return self._json({"ok": False, "error": str(e)[:400]}, 500)

    # ── API 实现 ──
    def _api_boot(self, body):
        dur = max(1.0, min(float(body.get("duration") or 25), 900.0))
        n = STORE.new_node(body.get("name") or "自习室·根", duration=dur)
        return self._json({"ok": True, "node": n})

    def _api_child(self, body):
        parent = STORE.node(body.get("parentId") or "")
        if not parent:
            return self._json(_err("父节点不存在")[0])
        try:
            s, e = float(body.get("slotStart")), float(body.get("slotEnd"))
        except (TypeError, ValueError):
            return self._json(_err("插槽起止必须是数值")[0])
        if not (0 <= s < e <= parent["duration"] + 1e-6):
            return self._json(_err(f"插槽越界（父序列 0–{parent['duration']}s）")[0])
        if e - s < 0.5:
            return self._json(_err("插槽至少 0.5s（工艺下限：2–5s 观感最佳）")[0])
        for k in STORE.children(parent["id"]):
            ks, ke = k["slot"]["start"], k["slot"]["end"]
            if s < ke - 1e-6 and e > ks + 1e-6:
                return self._json(_err(f"与已有插槽 {ks:g}–{ke:g}s 交叉（同级插槽不能交叉，可完全覆盖父序列）")[0])
        n = STORE.new_node(body.get("name") or "子节点", parent=parent,
                           slot={"start": s, "end": e}, duration=e - s)
        return self._json({"ok": True, "node": n})

    def _api_chpick(self, body):
        root = STORE.node(body.get("rootId") or "")
        if not root or root["parentId"]:
            return self._json(_err("rootId 无效")[0])
        kind = body.get("kind")
        if kind not in C.GEN_KINDS:
            return self._json(_err("kind 必须为 t2i/i2i/flf")[0])
        tree = STORE.state["trees"][root["id"]]
        picks = tree.setdefault("picks", {})
        cid = str(body.get("channelId") or "")
        if not cid:
            picks.pop(kind, None)
            STORE.save_tree()
            return self._json({"ok": True, "picks": picks, "unified": REG.unified(tree)})
        ch = REG.get(cid)
        if not ch or ch["kind"] != kind:
            return self._json(_err(f"通道 {cid} 不存在或不属于 {kind}")[0])
        pick = {"channelId": cid}
        for par in REG.channel_params(ch):
            v = body.get(par)
            allowed = [str(x) for x in (ch.get(REG.option_keys[par]) or [])]
            if v is None or str(v) == "":
                return self._json(_err(f"缺参数：{REG.labels[par]}")[0])
            if str(v) not in allowed:
                return self._json(_err(f"通道「{ch['label']}」不支持{REG.labels[par]} {v}（可选：{', '.join(allowed)}）")[0])
            pick[par] = str(v)
        picks[kind] = pick
        STORE.save_tree()
        return self._json({"ok": True, "picks": picks, "unified": REG.unified(tree)})

    def _api_frames(self, body):
        node = STORE.node(body.get("nodeId") or "")
        if not node:
            return self._json(_err("节点不存在")[0])
        if not media.node_clips(node):
            return self._json(_err("本节点尚无成片：先跑视频通道")[0])
        step = float(body.get("step") or (0.5 if node["duration"] <= 10 else 1.0))
        return self._json({"ok": True, "frames": media.extract_node_frames(node, step)})

    def _api_at_frame(self, body):
        """插槽定位预览（只读）：从节点序列抽指定时刻帧（384 宽缩略，带缓存；按启用关键帧隔离），不拷贝存档；子关键帧不再引用这些帧。"""
        node = STORE.node(body.get("nodeId") or "")
        if not node:
            return self._json(_err("节点不存在")[0])
        if not media.node_clips(node):
            return self._json(_err("节点尚无成片")[0])
        try:
            t = float(body.get("t") or 0)
        except (TypeError, ValueError):
            return self._json(_err("t 必须是数值（秒）")[0], 400)
        t = max(0.0, min(t, float(node["duration"]) - 0.05))
        kid = (STORE.active_keyframe(node) or {}).get("id") or "-"
        fdir = C.CLIPS / node["id"] / "frames"
        fdir.mkdir(parents=True, exist_ok=True)
        out = fdir / f"at-{kid}-{t:.1f}.png"
        if not out.exists():
            seq = media.sequence_edit(node, "self")
            media.extract_thumb(seq, t, out)
        return self._json({"ok": True, "t": round(t, 2),
                           "file": f"clips/{node['id']}/frames/at-{kid}-{t:.1f}.png"})

    def _api_mount(self, body):
        node = STORE.node(body.get("nodeId") or "")
        if not node:
            return self._json(_err("节点不存在")[0])
        if node["parentId"] is not None:
            return self._json(_err("本地挂载仅根节点可用（非根关键帧由图生图产出）")[0])
        du = str(body.get("dataUrl") or "")
        m = re.match(r"^data:image/(png|jpeg|jpg|webp);base64,(.+)$", du, re.S)
        if not m:
            return self._json(_err("仅支持 png / jpg / webp 的 dataURL")[0])
        try:
            raw = base64.b64decode(m.group(2), validate=True)
        except Exception:
            return self._json(_err("图片 base64 解码失败")[0])
        if len(raw) > 30 * 1024 * 1024:
            return self._json(_err("图片超过 30MB")[0])
        ext = {"png": "png", "jpeg": "jpg", "jpg": "jpg", "webp": "webp"}[m.group(1)]
        rel = f"clips/{node['id']}/mounted-{uuid.uuid4().hex[:6]}.{ext}"
        (C.DATA / rel).parent.mkdir(parents=True, exist_ok=True)
        (C.DATA / rel).write_bytes(raw)
        STORE.append_keyframe(node, rel, {
            "origin": "本地挂载（上传原文件）", "prompt": "", "refs": []})  # 挂载 = 新关键帧追加进列表（仅根；无启用时自动启用）
        return self._json({"ok": True, "assetImage": rel})

    def _api_align(self, body):
        """剪辑通道·全局对齐（本地 ffmpeg · 零积分）：关键帧 cover 裁切到目标画幅。"""
        node = STORE.node(body.get("nodeId") or "")
        if not node:
            return self._json(_err("节点不存在")[0])
        if not node.get("assetImage"):
            return self._json(_err("节点尚无关键帧：先跑文生图 / 图生图 或本地挂载")[0])
        ch = REG.get(body.get("channelId") or "") or REG.default("align")
        if not ch or ch.get("kind") != "align":
            return self._json(_err("剪辑通道未注册（channels.json 缺 align 类别）")[0])
        res = str(body.get("resolution") or "").strip()
        asp = str(body.get("aspect") or "").strip()
        m = re.match(r"^(\d{2,4})\s*[×x]\s*(\d{2,4})$", res)
        if not m:
            return self._json(_err(f"分辨率格式应为「宽×高」（如 768×416），收到「{res}」")[0])
        w, h = int(m.group(1)), int(m.group(2))
        if not (16 <= w <= 8192 and 16 <= h <= 8192):
            return self._json(_err(f"分辨率超出范围（16–8192）：{w}×{h}")[0])
        allowed_asp = [str(x) for x in (ch.get("aspects") or [])]
        if asp not in allowed_asp:
            return self._json(_err(f"剪辑通道不支持比例 {asp}（可选：{', '.join(allowed_asp)}）")[0])
        if not media.aspect_ok(w, h, asp):
            return self._json(_err(f"分辨率 {w}×{h} 与比例 {asp} 不符：请选匹配组合（如 16:9 → 768×416 / 1056×592）")[0])
        src = C.DATA / node["assetImage"]
        sz = media.image_size(src)
        rel = f"clips/{node['id']}/aligned-{uuid.uuid4().hex[:6]}.png"
        out = C.DATA / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            media.ff(("-y", "-i", str(src), "-vf",
                      f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
                      "-frames:v", "1", str(out)))
        except RuntimeError as e:
            return self._json(_err(f"ffmpeg 对齐失败：{e}")[0])
        ow, oh = media.image_size(out) or (None, None)
        if (ow, oh) != (w, h):
            return self._json(_err(f"对齐结果 {ow}×{oh} 不等于目标 {w}×{h}")[0])
        cleared = max(0, len(STORE.node_materials(node)) - 1)
        STORE.update_active_keyframe(node, rel)  # 对齐回写启用关键帧（素材帧集合重置；其他关键帧不动）
        return self._json({"ok": True, "assetImage": rel, "resolution": f"{w}×{h}", "aspect": asp,
                           "from": (f"{sz[0]}×{sz[1]}" if sz else None), "materialsCleared": cleared})

    def _api_loopcheck(self, body):
        """自环判定（只读 · 零积分）：复制区间首帧 vs 末帧 64×36 灰度差，阈值来自注册表 loopGate。"""
        node = STORE.node(body.get("nodeId") or "")
        if not node:
            return self._json(_err("节点不存在")[0])
        try:
            sp = _loop_spec(node, body)
            ch = _loop_channel()
            prof = media.loop_profile(sp["clip"]["file"], sp["start"], sp["end"])
        except RuntimeError as e:
            return self._json(_err(str(e))[0])
        ok, why = media.loop_gate(prof, ch.get("loopGate"))
        return self._json({"ok": True, "selfLoop": prof, "pass": ok, "reason": why,
                           "index": sp["idx"], "file": sp["clip"]["file"]})

    def _api_repeat(self, body):
        """剪辑通道·自环拓展（本地 ffmpeg · 零积分）：帧级复制 n 份，产物入集合、自动接尾占位。
        前置硬闸：仅自环段（区间首末灰度差过 loopGate）可拓展；n×(区间) ≤ 节点时长。"""
        node = STORE.node(body.get("nodeId") or "")
        if not node:
            return self._json(_err("节点不存在")[0])
        if jobs.STOP:
            return self._json(_err("紧急停止已触发：恢复后再拓展")[0])
        try:
            sp = _loop_spec(node, body)
            ch = _loop_channel()
            raw_n = body.get("factor") if body.get("factor") is not None else body.get("n")
            try:
                n = int(raw_n)
            except (TypeError, ValueError):
                raise RuntimeError("倍数 n 必须是整数（2–20）")
            if not (2 <= n <= 20):
                raise RuntimeError(f"倍数 n 必须在 2–20 之间（收到 {n}）")
            prof = media.loop_profile(sp["clip"]["file"], sp["start"], sp["end"])
            ok, why = media.loop_gate(prof, ch.get("loopGate"))
            if not ok:
                raise RuntimeError(f"该段不是自环段，禁止复制拓展：{why}")
            d = round(sp["end"] - sp["start"], 3)
            T = float(node["duration"])
            if d * n > T + 1e-6:
                raise RuntimeError(f"拓展后 {n}×{d:.2f}={d * n:.2f}s 超过节点时长 {T:g}s（占位放不下）")
            rel = f"clips/{node['id']}/loop-{uuid.uuid4().hex[:6]}.mp4"
            (C.DATA / rel).parent.mkdir(parents=True, exist_ok=True)
            total, cut_dur = media.repeat_extend(sp["clip"]["file"], C.DATA / rel,
                                                 n, sp["start"], sp["end"])
        except RuntimeError as e:
            return self._json(_err(str(e))[0])
        tail = max((float(c["end"]) for c in sp["clips"] if c.get("end") is not None), default=0.0)
        start, end = tail, min(tail + total, T)
        if end - start < 0.3:
            start, end = None, None
        clip = {
            "file": rel, "seconds": total, "charged": 0.0,
            "origin": (f"剪辑·自环拓展（段{sp['idx'] + 1} 区间 {sp['start']:g}–{sp['end']:g}s × {n}"
                       f" · 区间裁切 {cut_dur:g}s + 帧级复制）"),
            "prompt": "", "refs": [], "srcFile": sp["clip"]["file"], "srcIndex": sp["idx"],
            "factor": n, "srcRange": [sp["start"], sp["end"]], "selfLoop": prof,
            "start": start, "end": end,
        }
        STORE.add_clip(node, clip)
        return self._json({"ok": True, "clip": clip, "selfLoop": prof, "factor": n,
                           "cut": cut_dur, "total": total, "placed": [start, end]})

    def _api_node_video(self, body):
        node = STORE.node(body.get("nodeId") or "")
        if not node:
            return self._json(_err("节点不存在")[0])
        if not media.node_clips(node):
            return self._json(_err("本节点尚无素材视频：先跑首尾帧通道")[0])
        placed = media.placed_clips(node)
        if not placed:
            return self._json(_err("素材视频均未占位：先在素材视频集合定义 [start,end]")[0])
        f = media.node_sequence_cached(node)
        return self._json({"ok": True, "file": f"output/{f.name}", "segments": len(placed),
                           "gaps": media.placement_gaps(node)})

    def _api_clip_place(self, body):
        """素材视频占位编辑：定义某段 [start,end]，或 clear=true 清除占位（null = 不进入节点序列）。"""
        node = STORE.node(body.get("nodeId") or "")
        if not node:
            return self._json(_err("节点不存在")[0])
        clips = media.node_clips(node)
        try:
            idx = int(body.get("index"))
        except (TypeError, ValueError):
            return self._json(_err("index 必须是整数")[0])
        if idx < 0 or idx >= len(clips):
            return self._json(_err(f"素材视频索引 {idx} 越界（共 {len(clips)} 段）")[0])
        c = clips[idx]
        if body.get("clear"):
            with STORE.lock:
                c["start"], c["end"] = None, None
                STORE.save_tree()
            return self._json({"ok": True, "clip": c})
        try:
            s, e = float(body.get("start")), float(body.get("end"))
        except (TypeError, ValueError):
            return self._json(_err("start/end 必须是数值（秒）")[0])
        T = float(node["duration"])
        if not (0 <= s < e <= T + 1e-6):
            return self._json(_err(f"占位区间越界：须在 [0, {T:g}s] 内且 start < end")[0])
        dur = e - s
        if dur < 0.3:
            return self._json(_err("占位时长至少 0.3s")[0])
        sec = float(c.get("seconds") or 0)
        if dur > sec + 0.12:
            return self._json(_err(f"占位时长 {dur:.2f}s 超过本段实际时长 {sec:.2f}s（不拉伸、不定格）")[0])
        for i, o in enumerate(clips):
            if i == idx or o.get("start") is None:
                continue
            os_, oe = float(o["start"]), float(o["end"])
            if s < oe - 1e-6 and e > os_ + 1e-6:
                return self._json(_err(f"占位与段{i}（{os_:g}–{oe:g}s）重叠：同一时段只能有一段素材视频")[0])
        with STORE.lock:
            c["start"], c["end"] = round(s, 3), round(e, 3)
            STORE.save_tree()
        return self._json({"ok": True, "clip": c})

    def _api_audio_place(self, body):
        """素材音轨占位编辑：定义某段 [start,end]（音频通道/本地挂载共用）。"""
        node = STORE.node(body.get("nodeId") or "")
        if not node:
            return self._json(_err("节点不存在")[0])
        audios = (Store.active_keyframe(node) or {}).get("audios") or []
        try:
            idx = int(body.get("index"))
        except (TypeError, ValueError):
            return self._json(_err("index 必须是整数")[0])
        if idx < 0 or idx >= len(audios):
            return self._json(_err(f"素材音轨索引 {idx} 越界（共 {len(audios)} 段）")[0])
        a = audios[idx]
        if body.get("clear"):
            with STORE.lock:
                a["start"], a["end"] = None, None
                STORE.save_tree()
            return self._json({"ok": True, "audio": a})
        try:
            s, e = float(body.get("start")), float(body.get("end"))
        except (TypeError, ValueError):
            return self._json(_err("start/end 必须是数值（秒）")[0])
        T = float(node["duration"])
        if not (0 <= s < e <= T + 1e-6):
            return self._json(_err(f"占位区间越界：须在 [0, {T:g}s] 内且 start < end")[0])
        dur = e - s
        if dur < 0.3:
            return self._json(_err("占位时长至少 0.3s")[0])
        sec = float(a.get("seconds") or 0)
        if dur > sec + 0.12:
            return self._json(_err(f"占位时长 {dur:.2f}s 超过本段实际时长 {sec:.2f}s（不拉伸、不定格）")[0])
        for i, o in enumerate(audios):
            if i == idx or o.get("start") is None:
                continue
            os_, oe = float(o["start"]), float(o["end"])
            if s < oe - 1e-6 and e > os_ + 1e-6:
                return self._json(_err(f"占位与音轨{i}（{os_:g}–{oe:g}s）重叠：同一时段只能有一段音轨")[0])
        with STORE.lock:
            a["start"], a["end"] = round(s, 3), round(e, 3)
            STORE.save_tree()
        return self._json({"ok": True, "audio": a})

    def _api_mount_audio(self, body):
        """本地挂载音轨（零积分）：上传 dataURL 或服务器本地路径 → 落盘入素材音轨集合，自动接尾占位。"""
        node = STORE.node(body.get("nodeId") or "")
        if not node:
            return self._json(_err("节点不存在")[0])
        if not Store.active_keyframe(node):
            return self._json(_err("本节点尚无启用关键帧：素材音轨必须归属于某个关键帧")[0])
        exts = ("mp3", "wav", "m4a", "aac", "flac", "ogg", "opus")
        src = str(body.get("path") or "").strip()
        if src:
            p = Path(src)
            try:
                p.resolve().relative_to(C.REPO)
            except ValueError:
                return self._json(_err("本地路径必须位于仓库目录内")[0])
            if not p.exists():
                return self._json(_err(f"文件不存在：{src}")[0])
            ext = p.suffix.lstrip(".").lower()
            if ext not in exts:
                return self._json(_err(f"不支持的音频扩展名 .{ext}（可选：{', '.join(exts)}）")[0])
            rel = f"clips/{node['id']}/mounted-audio-{uuid.uuid4().hex[:6]}.{ext}"
            (C.DATA / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, C.DATA / rel)
            origin = f"本地挂载音轨（本地路径 · {p.name}）"
        else:
            m = re.match(r"^data:audio/(mpeg|mp3|wav|x-wav|wave|mp4|x-m4a|aac|flac|ogg|opus);base64,(.+)$",
                         str(body.get("dataUrl") or ""), re.S)
            if not m:
                return self._json(_err("仅支持 mp3 / wav / m4a / aac / flac / ogg / opus 的 dataURL，或提供 path")[0])
            try:
                raw = base64.b64decode(m.group(2), validate=True)
            except Exception:
                return self._json(_err("音频 base64 解码失败")[0])
            if len(raw) > 200 * 1024 * 1024:
                return self._json(_err("音频超过 200MB")[0])
            ext = {"mpeg": "mp3", "mp3": "mp3", "wav": "wav", "x-wav": "wav", "wave": "wav",
                   "mp4": "m4a", "x-m4a": "m4a", "aac": "aac", "flac": "flac",
                   "ogg": "ogg", "opus": "opus"}[m.group(1)]
            rel = f"clips/{node['id']}/mounted-audio-{uuid.uuid4().hex[:6]}.{ext}"
            (C.DATA / rel).parent.mkdir(parents=True, exist_ok=True)
            (C.DATA / rel).write_bytes(raw)
            origin = "本地挂载音轨（上传原文件）"
        dur = media.clip_duration(C.DATA / rel)
        if not dur:
            return self._json(_err("音频时长解析失败：文件可能损坏或不是受支持的音频")[0])
        kf = Store.active_keyframe(node)
        T = float(node["duration"])
        tail = max((float(a["end"]) for a in (kf.get("audios") or []) if a.get("end") is not None),
                   default=0.0)
        start, end = tail, min(tail + dur, T)
        if end - start < 0.3:
            start, end = None, None
        rec = {"file": rel, "seconds": round(dur, 3), "start": start, "end": end,
               "origin": origin, "prompt": "", "refs": []}
        STORE.add_audio(node, rec)
        return self._json({"ok": True, "audio": rec, "duration": round(dur, 3)})

    def _api_keyframe_pick(self, body):
        """切换启用关键帧（= 关键帧列表当前选中项）：帧页/视频页随之重新导入该帧的素材帧与素材视频集合。"""
        node = STORE.node(body.get("nodeId") or "")
        if not node:
            return self._json(_err("节点不存在")[0])
        kf = STORE.pick_keyframe(node, str(body.get("keyframeId") or ""))
        if not kf:
            return self._json(_err("关键帧不存在")[0])
        return self._json({"ok": True, "activeKeyframeId": kf["id"], "file": kf["file"]})

    def _api_run(self, body):
        node = STORE.node(body.get("nodeId") or "")
        if not node:
            return self._json(_err("节点不存在")[0])
        kind = body.get("channel")
        if kind not in C.GEN_KINDS:
            return self._json(_err("通道必须为 t2i/i2i/flf")[0])
        prompt = str(body.get("prompt") or "").strip()
        # 通用提示词已在界面拼成一段字符串传入（输入框所见即所传），后端不再按按钮 id 二次拼接
        if not prompt:
            return self._json(_err("提示词为空：任何通道都必须显式注入提示词（空词禁止运行）")[0])
        tree = STORE.state["trees"][node["rootId"]]
        ch = REG.channel_for(tree, kind)
        if not ch:
            return self._json(_err(f"{kind} 类别无注册通道")[0])
        if not ch.get("webappId"):
            return self._json(_err(f"通道「{ch['label']}」未绑定真实 webappId（预留），不能提交")[0])

        if kind == "t2i":
            if node["parentId"] is not None:
                return self._json(_err("文生图仅根节点可用")[0])
            est = float(ch.get("est") or 15)
            try:
                jobs.spend_guard(STORE, est)
            except RuntimeError as e:
                return self._json(_err(str(e))[0])
            j = STORE.job_new(node["id"], "t2i", est=est, channelId=ch["id"], prompt=prompt)
            jobs.job_run(STORE, runners.run_t2i, j)
            return self._json({"ok": True, "jobs": [j["id"]]})

        if kind == "i2i":
            # 关键帧/素材帧唯一来源：keyframe=参考父关键帧（仅子节点）；material=参考自身关键帧（一次一张）
            mode = str(body.get("mode") or "")
            if mode not in ("keyframe", "material"):
                mode = "material" if node.get("assetImage") else "keyframe"
            if node["parentId"] is None and mode != "material":
                return self._json(_err("根节点关键帧由文生图 / 本地挂载产生；图生图只用于素材帧")[0])
            if mode == "keyframe":
                parent = STORE.node(node["parentId"] or "")
                if not parent or not parent.get("assetImage"):
                    return self._json(_err("父节点尚无关键帧：子关键帧只能经「关键帧派生」生成（以父关键帧为参考图图生图）")[0])
            if mode == "material" and not node.get("assetImage"):
                return self._json(_err("本节点尚无关键帧：素材帧需以自身关键帧为参考图图生图生成")[0])
            est = float(ch.get("est") or 25)
            try:
                jobs.spend_guard(STORE, est)
            except RuntimeError as e:
                return self._json(_err(str(e))[0])
            j = STORE.job_new(node["id"], "i2i", est=est, channelId=ch["id"],
                              mode=mode, prompt=prompt)
            jobs.job_run(STORE, runners.run_i2i, j)
            return self._json({"ok": True, "jobs": [j["id"]]})

        # flf
        duration = int(body.get("duration") or 5)
        if duration not in (5, 10):
            return self._json(_err("首尾帧时长仅支持 5 或 10 秒")[0])
        # 参考图只从本节点素材帧集合选（根/子一致；张数 ≤ 通道槽位）
        mats = STORE.node_materials(node)
        if not mats:
            return self._json(_err("本节点尚无素材帧集合：先产出关键帧（集合第一帧），再生成素材帧")[0])
        slots = ref_slots(ch)[:2]
        refs = body.get("refs")
        refs = [0] if refs is None else refs
        if not isinstance(refs, list) or not refs:
            return self._json(_err("参考图选择无效（refs 不能为空）")[0])
        try:
            refs = [int(x) for x in refs]
        except (TypeError, ValueError):
            return self._json(_err("参考图索引必须是整数")[0])
        if len(refs) > len(slots):
            return self._json(_err(f"通道「{ch['label']}」最多支持 {len(slots)} 张参考图")[0])
        if any(i < 0 or i >= len(mats) for i in refs):
            return self._json(_err(f"参考图索引越界（素材帧集合共 {len(mats)} 张）")[0])
        count = max(1, min(int(body.get("count") or 1), 4))
        est_key = "est10" if duration > 5 else "est5"
        each = float(ch.get(est_key) or (105 if duration > 5 else 50))
        try:
            jobs.spend_guard(STORE, each * count)
        except RuntimeError as e:
            return self._json(_err(str(e))[0])
        out = []
        for _ in range(count):
            j = STORE.job_new(node["id"], "flf", duration=duration, channelId=ch["id"],
                              prompt=prompt, est=each, refs=refs)
            jobs.job_run(STORE, runners.run_flf, j)
            out.append(j["id"])
        return self._json({"ok": True, "jobs": out})

    def _api_compose(self, body):
        root_id = body.get("rootId") or None
        try:
            rel, seams = compose.compose_tree(STORE, root_id=root_id)
        except RuntimeError as e:
            return self._json(_err(str(e))[0])
        meta = jload(C.OUT / "final.meta.json", {}) or {}
        return self._json({"ok": True, "file": rel, "seams": seams,
                           "mode": meta.get("mode"), "audio": bool(meta.get("audio"))})

    def _api_seamcheck(self, body):
        rel = str(body.get("file") or "output/final.mp4")
        target = (C.DATA / rel).resolve()
        if os.path.commonpath([str(target), str(C.DATA.resolve())]) != str(C.DATA.resolve()):
            return self._json({"ok": False, "error": "forbidden"}, 403)
        try:
            times = [float(t) for t in (body.get("times") or [])][:40]
        except (TypeError, ValueError):
            return self._json(_err("times 必须是数值列表（最多 40 个采样点）")[0], 400)
        return self._json({"ok": True, "diag": media.seam_diag(rel, times)})

    def _api_stop(self, body):
        jobs.set_stop(bool(body.get("on", True)))
        return self._json({"ok": True, "stop": jobs.STOP})

    def _api_reset(self, body):
        STORE.reset()
        return self._json({"ok": True})

    def _api_delete(self, body):
        node = STORE.node(body.get("nodeId") or "")
        if not node:
            return self._json(_err("节点不存在")[0])
        ids = STORE.subtree_ids(node["id"])
        active = jobs.active_jobs_for(STORE, ids)
        if active:
            return self._json(_err(f"有 {len(active)} 个任务未完成，先等待完成或紧急停止后再删")[0])
        STORE.delete_subtree(node["id"])
        return self._json({"ok": True, "deleted": ids})
