/* core —— 状态、API、选择与通用工具（所有视图模块的唯一共享层） */
"use strict";

export const KINDS = ["t2i", "i2i", "flf"];
export const CH_LABEL = { t2i: "文生图", i2i: "图生图", flf: "首尾帧视频", align: "剪辑·对齐" };
export const FALLBACK_PARAMS = ["resolution", "aspect", "fps"];
export const FALLBACK_PARAM_LABELS = { resolution: "分辨率", aspect: "比例", fps: "帧率" };
export const FALLBACK_OPTION_KEYS = { resolution: "resolutions", aspect: "aspects", fps: "fps" };

export const state = {
  trees: {},           // rootId -> { picks, unified }
  activeTreeId: null,
  channels: [],
  params: FALLBACK_PARAMS,
  paramLabels: FALLBACK_PARAM_LABELS,
  paramOptionKeys: FALLBACK_OPTION_KEYS,
  prompts: {},         // 通用提示词按钮（prompts.json 按通道类别下发：kind -> [{id,label,prompt,default}]）
  nodes: [],
  selectedId: null,
  currentView: "global",
  nodeTab: "frames",
  refPick: {},         // nodeId -> 视频参考图选中索引（素材帧集合下标，默认 [0] / [0,1]）
  kfPending: [],       // 关键帧生成中的界面态条目 [{nodeId, ids}]（不落盘；刷新后由任务完成自然出现在列表）
  kfCollapsed: false,  // 左侧关键帧列表是否收起（只露展开按钮；内存态）
  drawer: "compose",  // 全局页左侧抽屉："compose" | "channels" | "params"，"" = 全部收起（内存态）
  final: null,
  canvas: [768, 416],
  composeBusy: false,
  play: { compose: { playing: false, t: 0, raf: 0 }, node: { playing: false, t: 0, raf: 0 } },
};

export const LIVE = { balance: null, spent: 0, budget: 500, stop: false };

export const bus = new EventTarget();
export const emit = (type, detail) => bus.dispatchEvent(new CustomEvent(type, { detail }));

export const $ = (s) => document.querySelector(s);
export const $$ = (s) => Array.from(document.querySelectorAll(s));
export const escapeHtml = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

export const api = {
  async get(p) { const r = await fetch(p); return r.json(); },
  async post(p, b) {
    const r = await fetch(p, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b || {}) });
    return r.json();
  },
};

export function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(t._tid);
  // 停留时长随文案长度自适应：短提示 2.4s，长错误信息最长 6s 保证读完
  const ms = Math.min(6000, 2400 + Math.max(0, String(msg).length - 20) * 60);
  t._tid = setTimeout(() => t.classList.add("hidden"), ms);
}

/* ── 节点访问 ── */
export const getNode = (id) => state.nodes.find((n) => n.id === id) || null;
export const childrenOf = (id) => state.nodes.filter((n) => n.parentId === id);
export const isRoot = (n) => !!n && !n.parentId;
export const nodeColor = (n) => ["#6aa6ff", "#e5b55c", "#46c98b", "#c98be0", "#e58a6c", "#5fd0d0"][(n?.seed || 0) % 6];
export const currentTree = () => (state.activeTreeId ? state.trees[state.activeTreeId] || null : null);
export const treeFinal = () => (state.final && state.final.treeId === state.activeTreeId ? state.final : null);

function adaptNode(sn) {
  const n = Object.assign({}, sn);
  n.seed = (parseInt(String(sn.id).replace(/\D/g, ""), 10) * 7) % 360 || 0;
  // 素材帧集合：第一帧恒等于关键帧（同一文件引用）；旧数据按关键帧合成
  const key = sn.assetImage || "";
  let mats = Array.isArray(sn.materials) ? sn.materials.slice() : [];
  if (key && (!mats.length || mats[0].file !== key))
    mats = [{ file: key, source: "keyframe" }, ...mats.filter((m) => m.file !== key)];
  n.materials = mats;
  n.thumbURL = sn.assetImage ? "/data/" + sn.assetImage : null; // 节点图标 = 关键帧；缺省显式占位
  n.generatedVideo = !!(sn.clips && sn.clips.length);
  return n;
}

/* ── 通道注册表访问器（唯一来源 = 后端 channels.json 下发） ── */
export const optionKey = (p) => state.paramOptionKeys[p] || FALLBACK_OPTION_KEYS[p] || p + "s";
export const paramLabel = (p) => state.paramLabels[p] || FALLBACK_PARAM_LABELS[p] || p;
export const channelsOf = (kind) => state.channels.filter((c) => c.kind === kind);
export const channelById = (id) => state.channels.find((c) => c.id === id) || null;
export const defaultChannel = (kind) => {
  const all = channelsOf(kind);
  return all.find((c) => c.webappId) || all[0] || null;
};
export const pickOf = (n, kind) => ((state.trees[n.rootId] || {}).picks || {})[kind] || null;
export const treePickChannel = (n, kind) => channelById(pickOf(n, kind)?.channelId || "") || defaultChannel(kind);

/* 通道参考图槽位数：注册表 refSlots 优先，否则按 api.first/last 推导；视频段最多用前两槽（首/尾） */
export function refSlotCount(ch) {
  const slots = ch && Array.isArray(ch.refSlots) && ch.refSlots.length
    ? ch.refSlots
    : (ch && ch.api && ch.api.first ? (ch.api.last ? ["first", "last"] : ["first"]) : []);
  return Math.max(1, Math.min(2, slots.length || 1));
}

/* 本节点视频参考图（素材帧索引）：默认素材 ≥2 且通道 ≥2 槽 → [0,1]，否则 [0] */
export function selectedRefs(n) {
  const mats = n.materials || [];
  const max = refSlotCount(treePickChannel(n, "flf"));
  const cached = Array.isArray(state.refPick[n.id]) ? state.refPick[n.id] : null;
  let pick = cached && cached.length ? cached.slice() : (mats.length >= 2 && max >= 2 ? [0, 1] : [0]);
  pick = [...new Set(pick)].filter((i) => i >= 0 && i < mats.length).sort((a, b) => a - b).slice(0, max);
  state.refPick[n.id] = pick; // 素材帧重置/换通道后自动收敛并回写
  return pick;
}

/* 通用任务轮询：5s/次，20 分钟超时；返回 {ok,error,charged,secs}（通道与素材帧共用） */
export async function waitJobs(ids, bar) {
  const t0 = Date.now();
  for (;;) {
    if (Date.now() - t0 > 20 * 60 * 1000) { // 防任务永远卡在 RUNNING/QUEUED 时无限轮询
      return { ok: false, error: "轮询超时（20 分钟）：任务可能仍在后台运行，稍后刷新查看", charged: 0, secs: "" };
    }
    await new Promise((r) => setTimeout(r, 5000));
    let allDone = true, failed = null, charged = 0, prog = 8;
    for (const id of ids) {
      const jr = await api.get("/api/job/" + id);
      const j = jr.job;
      if (!j) { allDone = false; continue; } // 任务丢失按未完成处理，不误报成功
      prog = Math.max(prog, j.progress || 8);
      if (j.status === "SUCCESS") charged += Number(j.charged || 0);
      else if (j.status === "FAILED") { failed = j; break; }
      else allDone = false;
    }
    if (bar) bar.style.width = (failed || allDone ? 100 : prog) + "%";
    if (failed) return { ok: false, error: failed.error || "未知", charged: 0, secs: "" };
    if (allDone) return { ok: true, error: null, charged, secs: ((Date.now() - t0) / 1000).toFixed(0) };
  }
}

/* 该栏在全局通道配置中的参数只读文本 */
export function paramText(n, kind) {
  const pick = pickOf(n, kind) || {};
  const parts = [pick.resolution ? `分辨率 ${pick.resolution}` : "", pick.aspect ? `比例 ${pick.aspect}` : "",
    pick.fps ? `帧率 ${pick.fps}` : ""].filter(Boolean);
  return parts.length ? parts.join(" · ") : "未配置（在全局通道配置中选择）";
}

/* ── 选择 / 视图 ── */
export function select(id) {
  state.selectedId = id && getNode(id) ? id : null;
  const n = getNode(state.selectedId);
  state.activeTreeId = n ? n.rootId : null;
  emit("select", { id: state.selectedId });
  emit("render");
}
export function openNodePage(id) {
  if (!getNode(id)) return;
  state.selectedId = id;
  state.activeTreeId = getNode(id).rootId;
  state.currentView = "node";
  state.nodeTab = "frames";
  emit("select", { id });
  emit("render");
}
export function backToGlobal() {
  state.currentView = "global";
  state.play.node.playing = false;
  cancelAnimationFrame(state.play.node.raf);
  emit("view");
  emit("render");
}

/* ── 同步 ── */
export async function syncFromServer(redraw = true) {
  let s;
  try { s = await api.get("/api/state"); } catch (e) { toast("后端不可达：" + e.message); return null; }
  if (!s || !s.ok) { toast("状态读取失败：" + (s && s.error || "unknown")); return null; }
  LIVE.balance = s.balance;
  LIVE.spent = s.ledger.spent;
  LIVE.budget = s.ledger.budget;
  LIVE.stop = s.stop;
  state.final = s.final || null;
  state.composeBusy = !!s.composeBusy;
  state.canvas = s.canvas || [768, 416];
  state.channels = s.channels || [];
  state.params = s.params || FALLBACK_PARAMS;
  state.paramLabels = s.paramLabels || FALLBACK_PARAM_LABELS;
  state.paramOptionKeys = s.paramOptionKeys || FALLBACK_OPTION_KEYS;
  state.prompts = s.promptFlags || {};
  state.trees = s.trees || {};
  state.nodes = (s.nodes || []).map(adaptNode);
  if (!getNode(state.selectedId)) state.selectedId = state.nodes.find(isRoot)?.id || null;
  const cur = getNode(state.selectedId);
  state.activeTreeId = cur ? cur.rootId : (state.nodes[0]?.rootId || null);
  emit("live");
  if (redraw) emit("render");
  return s;
}

/* ── 画幅判定（前端展示用；硬校验在后端运行器） ── */
const ASPECT_STD = { "21:9": 21 / 9, "16:9": 16 / 9, "4:3": 4 / 3, "1:1": 1, "3:4": 3 / 4, "9:16": 9 / 16 };
export function nearestAspect(w, h) {
  const r = w / h;
  let best = null, bestDiff = Infinity;
  for (const [k, v] of Object.entries(ASPECT_STD)) {
    const diff = Math.abs(r - v) / v;
    if (diff < bestDiff) { best = k; bestDiff = diff; }
  }
  return bestDiff <= 0.08 ? best : null;
}
export function parseWH(resolution) {
  const m = String(resolution || "").match(/(\d+)\s*[×x]\s*(\d+)/);
  return m ? { w: +m[1], h: +m[2] } : null;
}
export function frameMeta(w, h, rootId, suffix, opts) {
  const softSize = !!(opts && opts.softSize);
  const pick = ((state.trees[rootId] || {}).picks || {}).flf || {};
  const target = pick.aspect;
  const tsz = parseWH(pick.resolution);
  const real = nearestAspect(w, h);
  const parts = [];
  let bad = false;
  if (!target) parts.push("比例 —（视频通道未配置）");
  else if (target === "auto") parts.push(`比例 ${real || "非标"}（auto 不约束）`);
  else if (real === target) parts.push(`比例 ${real} ✓`);
  else { parts.push(`比例 ${real || "非标"}（≠ ${target}）`); bad = true; }
  if (!tsz) parts.push("分辨率 —（视频通道未配置）");
  else if (w === tsz.w && h === tsz.h) parts.push("分辨率 ✓");
  // softSize：子节点关键帧尺寸不必等于视频画布（仅图标/语义锚定），只提示不标红
  else { parts.push(`分辨率 ≠ ${tsz.w}×${tsz.h}${softSize ? "（仅图标，不强制）" : ""}`); bad = bad || !softSize; }
  return { text: `${w}×${h} · ${parts.join(" · ")}${suffix ? " · " + suffix : ""}`, bad };
}
export function bindFrameMeta(imgEl, metaEl, rootId, suffix, fixedWH, opts) {
  const update = () => {
    const wh = fixedWH || (imgEl.src && imgEl.complete && imgEl.naturalWidth
      ? { w: imgEl.naturalWidth, h: imgEl.naturalHeight } : null);
    if (!wh) { metaEl.textContent = "—"; metaEl.classList.remove("bad"); imgEl.classList.remove("bad-frame"); return; }
    const m = frameMeta(wh.w, wh.h, rootId, suffix, opts);
    metaEl.textContent = m.text;
    metaEl.classList.toggle("bad", m.bad);
    imgEl.classList.toggle("bad-frame", m.bad);
  };
  imgEl.onload = update;
  imgEl.onerror = () => { metaEl.textContent = "—"; metaEl.classList.remove("bad"); imgEl.classList.remove("bad-frame"); };
  if (imgEl.complete) update();
}
export function loadImgWH(url) {
  return new Promise((res) => {
    const im = new Image();
    im.onload = () => res({ w: im.naturalWidth, h: im.naturalHeight });
    im.onerror = () => res(null);
    im.src = url;
  });
}
