"""通道注册表（channels.json 唯一来源）与三栏参数判定。

约定：
- 每个通道的 resolutions / aspects / fps 就是界面可选值；图片通道不写 fps。
- 每棵树自存 picks（t2i/i2i/flf 三栏所选通道与参数）。
- 比例以视频栏（flf）为准绳：运行 t2i/i2i 时强制取 flf 比例（目标通道支持时），
  保证关键帧与成片比例一致；判定“三栏已统一”时也按生效值比较。
"""
from . import config as C


def ref_slots(ch):
    """通道参考图槽位：注册表 refSlots 优先；否则按 api.first/last 推导。"""
    slots = (ch or {}).get("refSlots")
    if slots:
        return list(slots)
    api = (ch or {}).get("api") or {}
    if api.get("first"):
        return ["first", "last"] if api.get("last") else ["first"]
    return []


class Registry:
    def __init__(self, path):
        self.raw = self._load(path)
        self.channels = self.raw.get("channels") or []
        self.params = tuple(self.raw.get("params") or C.PARAMS)
        self.option_keys = {**C.DEFAULT_OPTION_KEYS, **(self.raw.get("paramOptionKeys") or {})}
        self.labels = {**C.DEFAULT_PARAM_LABELS, **(self.raw.get("paramLabels") or {})}
        self.by_id = {c["id"]: c for c in self.channels}
        self.flags = self._load_flags(C.PROMPTS_FILE)

    @staticmethod
    def _load_flags(path):
        """通用提示词注册表：按通道类别配提示词按钮（文案唯一来源；脚本不写提示词）。"""
        if not path.exists():
            return {}
        import json
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as e:
            raise SystemExit(f"prompts.json 解析失败：{e}")
        flags = d.get("flags") or {}
        for k, arr in flags.items():
            if k not in C.KINDS:
                raise SystemExit(f"prompts.json：类别 {k} 非法（可选：{'/'.join(C.KINDS)}）")
            ids = set()
            for f in arr:
                if not f.get("id") or f["id"] in ids or not f.get("label") or not f.get("prompt"):
                    raise SystemExit("prompts.json：按钮 id/label/prompt 缺失或 id 重复")
                ids.add(f["id"])
                f["default"] = bool(f.get("default"))
        return flags

    @staticmethod
    def _load(path):
        if not path.exists():
            raise SystemExit("缺少通道注册文件 channels.json（通道配置唯一来源）")
        import json
        d = json.loads(path.read_text(encoding="utf-8"))
        chans = d.get("channels") or []
        ids = set()
        for c in chans:
            if c.get("kind") not in C.KINDS:
                raise SystemExit(f"channels.json：通道 {c.get('id')} 的 kind 非法")
            if not c.get("id") or c["id"] in ids:
                raise SystemExit("channels.json：通道 id 缺失或重复")
            ids.add(c["id"])
            if c.get("paramless"):
                continue  # 无参数通道（如剪辑·自环拓展：参数在源段与倍数上，不占三栏参数）
            for p in C.PARAMS:
                if p == "fps" and p not in c:
                    continue  # 帧率可选：图片通道没有该参数
                if not c.get(C.DEFAULT_OPTION_KEYS[p]):
                    raise SystemExit(f"channels.json：通道 {c['id']} 缺 {C.DEFAULT_OPTION_KEYS[p]} 选项")
        for k in C.GEN_KINDS:
            if not [c for c in chans if c["kind"] == k]:
                raise SystemExit(f"channels.json：缺少 {k} 类别通道")
        return d

    # ── 查询 ──
    def of_kind(self, kind):
        return [c for c in self.channels if c["kind"] == kind]

    def get(self, cid):
        return self.by_id.get(cid or "")

    def default(self, kind):
        """该类别首个已绑定 webappId 的通道；全部未绑定时退回第一条（旧树兼容）。"""
        all_of = self.of_kind(kind)
        live = [c for c in all_of if c.get("webappId")]
        return (live or all_of)[0] if all_of else None

    def channel_params(self, ch):
        """该通道真实拥有的参数子集（图片通道无帧率）。"""
        return [p for p in self.params if ch and ch.get(self.option_keys[p])]

    # ── 每棵树的选择 ──
    @staticmethod
    def pick(tree, kind):
        return ((tree or {}).get("picks") or {}).get(kind) or {}

    def channel_for(self, tree, kind):
        return self.get(self.pick(tree, kind).get("channelId")) or self.default(kind)

    def pick_params(self, tree, kind):
        """该栏参数：picks 为唯一来源（缺参数 = 不传，用平台默认）。"""
        pick = self.pick(tree, kind)
        return {p: pick.get(p) for p in self.params}

    def effective_params(self, tree, kind, ch):
        prm = self.pick_params(tree, kind)
        if kind == "flf":
            return prm
        fa = self.pick(tree, "flf").get("aspect")
        if fa and fa in ((ch or {}).get("aspects") or []):
            prm["aspect"] = fa  # 比例准绳：非视频通道跟随首尾帧栏
        return prm

    def unified(self, tree):
        """三栏齐选，且每个参数在「拥有它的所有栏」上取值一致 → ready。"""
        picks = (tree or {}).get("picks") or {}
        missing = [k for k in C.GEN_KINDS if not (picks.get(k) or {}).get("channelId")]
        if missing:
            return {"ready": False, "unified": None, "missing": missing, "diff": {}}
        diff, uni = {}, {}
        flf_aspect = (picks.get("flf") or {}).get("aspect")
        for p in self.params:
            vals = {}
            for k in C.GEN_KINDS:
                pk = picks.get(k) or {}
                ch = self.get(pk.get("channelId"))
                if p not in self.channel_params(ch):
                    continue
                v = pk.get(p)
                if p == "aspect" and k != "flf" and flf_aspect and flf_aspect in (ch.get("aspects") or []):
                    v = flf_aspect  # 判定按运行时生效值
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
