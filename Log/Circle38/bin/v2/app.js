/* ═══════ 树型结构工艺法 · 原型逻辑 ═══════ */
"use strict";

/* ─── 常量（通道注册表由后端 /api/state 下发，前端不硬编码） ─── */
const KINDS = ["t2i", "i2i", "flf"]; // 生成通道三栏（剪辑通道 align 由注册表单独驱动：renderAlignChannel）
const CH_LABEL = { t2i: "文生图", i2i: "图生图", flf: "首尾帧视频" };
const FALLBACK_PARAMS = ["resolution", "aspect", "fps"];
const FALLBACK_PARAM_LABELS = { resolution: "分辨率", aspect: "比例", fps: "帧率" };
const FALLBACK_OPTION_KEYS = { resolution: "resolutions", aspect: "aspects", fps: "fps" };

/* ─── 全局状态 ─── */
function DEFAULT_GP() {
  // 全局参数只剩提示词；分辨率/比例/帧率已归三栏通道配置
  return {
    prompt: "固定镜头，固定机位，三脚架锁死，机位高度与构图全程不变，无推拉、无摇移、无旋转、无变焦、无镜头震动。",
  };
}
const state = {
  trees: {},          // rootId -> { globalParams, picks, unified }：每棵树独立的配置
  activeTreeId: null, // 跟随当前选中节点所在树
  channels: [],       // 通道注册表：channels.json 原样下发
  params: FALLBACK_PARAMS,
  paramLabels: FALLBACK_PARAM_LABELS,
  paramOptionKeys: FALLBACK_OPTION_KEYS,
  nodes: [],
  selectedId: null,
  currentView: "global",
  nodeTab: "frames",
  selectedFrameT: null,
  final: null,       // 后端返回的成片信息 {file,mtime,treeId,seams,...}
  canvas: [1056, 592], // 合成规格（后端归化画布）
  composeBusy: false,
  refPick: {},       // nodeId -> 视频参考图选中的素材帧索引（按集合顺序，第1张→首帧槽，第2张→尾帧槽）
  play: { compose: { playing: false, t: 0, raf: 0 }, node: { playing: false, t: 0, raf: 0 } },
};
function currentTree() { return state.activeTreeId ? state.trees[state.activeTreeId] : null; }

/* ─── TVB 真实后端（所有生成动作必须经此） ─── */
const api = {
  async get(p) { const r = await fetch(p); return r.json(); },
  async post(p, b) {
    const r = await fetch(p, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b || {}) });
    return r.json();
  },
};
let LIVE = { balance: null, spent: 0, budget: 500, stop: false };
function adaptServerNode(sn) {
  const n = Object.assign({}, sn);
  n.seed = (parseInt(String(sn.id).replace("n", ""), 10) * 7) % 360;
  n.firstT = 0;
  n.lastT = n.duration;
  n.firstSrc = sn.parentId && sn.slot ? `父插槽 ${sn.slot.start}-${sn.slot.end}s（必须遵守）` : "根节点首帧";
  n.lastSrc = sn.parentId && sn.slot ? `父插槽 ${sn.slot.start}-${sn.slot.end}s（必须遵守）` : "根节点尾帧";
  n.frames = [];
  n.thumbURL = sn.assetImage ? "/data/" + sn.assetImage
    : sn.firstFrame ? "/data/" + sn.firstFrame : null; // 节点图标 = 关键帧优先
  const mats = Array.isArray(sn.materials) ? sn.materials.slice() : [];
  n.materials = (sn.assetImage && (!mats.length || mats[0].file !== sn.assetImage))
    ? [{ file: sn.assetImage, source: "keyframe" }, ...mats.filter((m) => m.file !== sn.assetImage)]
    : mats; // 素材帧集合：第一帧恒等于关键帧（同一文件引用）
  n.generatedVideo = !!(sn.clips && sn.clips.length);
  return n;
}
async function syncFromServer(redraw = true) {
  const s = await api.get("/api/state");
  if (!s.ok) return null;
  LIVE.balance = s.balance;
  LIVE.spent = s.ledger.spent;
  LIVE.budget = s.ledger.budget;
  LIVE.stop = s.stop;
  state.final = s.final || null;
  state.composeBusy = !!s.composeBusy;
  state.canvas = s.canvas || [1056, 592];
  const cbtn = $("#btn-compose");
  if (cbtn) cbtn.disabled = state.composeBusy; // 另一标签页在合成时按钮同步置灰
  state.channels = s.channels || [];
  state.params = s.params || FALLBACK_PARAMS;
  state.paramLabels = s.paramLabels || FALLBACK_PARAM_LABELS;
  state.paramOptionKeys = s.paramOptionKeys || FALLBACK_OPTION_KEYS;
  state.trees = s.trees || {};
  state.nodes = (s.nodes || []).map(adaptServerNode);
  if (!getNode(state.selectedId)) state.selectedId = state.nodes.find(isRoot)?.id || null;
  const cur = getNode(state.selectedId);
  state.activeTreeId = cur ? cur.rootId : (state.nodes[0]?.rootId || null);
  renderLive();
  if (redraw && state.currentView === "global") { layoutTree(); renderComposeTrack(); renderGlobalRoom(); applyFinalState(); updateTreeActions(); }
  if (redraw && state.currentView === "node") renderNodePage();
  return s;
}
function renderLive() {
  $("#live-balance").textContent = `余额 ${LIVE.balance == null ? "—" : Number(LIVE.balance).toFixed(2)}`;
  $("#live-spent").textContent = `已花 ${Number(LIVE.spent).toFixed(2)} / ${LIVE.budget}`;
  $("#btn-stop").textContent = LIVE.stop ? "▶ 恢复运行" : "■ 紧急停止";
}
let idSeq = 1;
const COLOR_POOL = ["#6aa6ff", "#e5b55c", "#46c98b", "#c98be0", "#e58a6c", "#5fd0d0"];

/* ─── 基础 ─── */
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const getNode = (id) => state.nodes.find((n) => n.id === id);
const childrenOf = (id) => state.nodes.filter((n) => n.parentId === id);
const isRoot = (n) => !n.parentId;
const nodeColor = (n) => COLOR_POOL[(n.seed || 0) % COLOR_POOL.length];

/* 通道注册表访问器（下拉选项唯一来源 = 后端 channels.json） */
const optionKey = (p) => state.paramOptionKeys[p] || FALLBACK_OPTION_KEYS[p] || p + "s";
const paramLabel = (p) => state.paramLabels[p] || FALLBACK_PARAM_LABELS[p] || p;
const channelsOf = (kind) => state.channels.filter((c) => c.kind === kind);
const channelById = (id) => state.channels.find((c) => c.id === id) || null;
const defaultChannel = (kind) => {
  const all = channelsOf(kind);
  return all.find((c) => c.webappId) || all[0] || null;
};
const pickOf = (n, kind) => (state.trees[n.rootId]?.picks || {})[kind] || null;
const treePickChannel = (n, kind) => channelById(pickOf(n, kind)?.channelId || "") || defaultChannel(kind);
/* 统一值文案：分辨率 · 比例 [· 帧率]（图片通道无帧率） */
const uniText = (u) => u ? [u.resolution, u.aspect, u.fps ? u.fps + "fps" : ""].filter(Boolean).join(" · ") : "";
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(t._tid);
  t._tid = setTimeout(() => t.classList.add("hidden"), 2200);
}

/* ─── 画面生成（原型占位素材：按节点种子+时刻绘制） ─── */
function drawScene(ctx, w, h, node, t) {
  const seed = node ? node.seed || 0 : 0;
  const hue = (seed * 53 + t * 24) % 360;
  const g = ctx.createLinearGradient(0, 0, w, h);
  g.addColorStop(0, `hsl(${hue}, 34%, 20%)`);
  g.addColorStop(0.55, `hsl(${(hue + 40) % 360}, 30%, 13%)`);
  g.addColorStop(1, `hsl(${(hue + 90) % 360}, 26%, 9%)`);
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, w, h);
  // 窗光假想区
  const glow = ctx.createRadialGradient(w * 0.78, h * 0.3, 4, w * 0.78, h * 0.3, w * 0.5);
  glow.addColorStop(0, "rgba(255,240,200,.16)");
  glow.addColorStop(1, "rgba(255,240,200,0)");
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, w, h);
  // 网格
  ctx.strokeStyle = "rgba(255,255,255,.05)";
  ctx.lineWidth = 1;
  for (let x = 0; x < w; x += w / 12) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke(); }
  for (let y = 0; y < h; y += h / 7) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke(); }
  // 主体剪影
  ctx.fillStyle = "rgba(255,255,255,.10)";
  ctx.beginPath();
  ctx.ellipse(w * 0.38, h * 0.46, w * 0.09, h * 0.16, 0, 0, Math.PI * 2);
  ctx.fill();
  ctx.beginPath();
  ctx.ellipse(w * 0.38, h * 0.92, w * 0.22, h * 0.22, 0, 0, Math.PI * 2);
  ctx.fill();
  // 文字
  const name = node ? node.name : "空";
  ctx.fillStyle = "rgba(255,255,255,.85)";
  ctx.font = `600 ${Math.max(11, w * 0.028)}px "Microsoft YaHei", sans-serif`;
  ctx.textAlign = "left";
  ctx.fillText(`${name}`, w * 0.04, h * 0.12);
  ctx.fillStyle = "rgba(255,255,255,.5)";
  ctx.font = `${Math.max(10, w * 0.022)}px Consolas, monospace`;
  ctx.fillText(`t = ${(t ?? 0).toFixed(2)}s`, w * 0.04, h * 0.12 + Math.max(14, w * 0.036));
  if (node && node.slot) {
    ctx.fillStyle = "rgba(229,181,92,.75)";
    ctx.font = `${Math.max(9, w * 0.02)}px Consolas, monospace`;
    ctx.fillText(`插槽 ${node.slot.start.toFixed(1)}–${node.slot.end.toFixed(1)}s`, w * 0.04, h - h * 0.06);
  }
}
function frameDataURL(node, t, w = 288, h = 162) {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  drawScene(c.getContext("2d"), w, h, node, t);
  return c.toDataURL("image/png");
}

/* ─── 节点构造 ─── */
function makeNode({ name, parentId = null, slot = null, duration = 10, channel = null }) {
  const parent = parentId ? getNode(parentId) : null;
  const n = {
    id: "n" + idSeq++,
    parentId, name, slot,
    duration,
    seed: idSeq * 7 % 360,
    color: null,
    keyframeT: duration / 2,
    firstT: 0,
    lastT: duration,
    firstSrc: parentId ? `父插槽 ${slot.start}–${slot.end}s` : "根节点首帧",
    lastSrc: parentId ? `父插槽 ${slot.start}–${slot.end}s` : "根节点尾帧",
    frames: [],       // [{t, url}]
    generatedVideo: false,
  };
  n.color = nodeColor(n);
  refreshFrames(n);
  if (parent) {
    n.rootId = parent.rootId;
  } else {
    n.rootId = n.id;
    state.trees[n.id] = { globalParams: DEFAULT_GP() }; // 根节点 = 新一棵树，自带独立全局参数
  }
  state.nodes.push(n);
  return n;
}
function refreshFrames(n) {
  const list = [];
  for (let t = 0; t <= n.duration + 1e-6; t += 0.5) {
    const tt = Math.min(t, n.duration);
    list.push({ t: +tt.toFixed(2), url: frameDataURL(n, tt) });
  }
  n.frames = list;
}
function frameAt(n, t) {
  if (!n.frames.length) refreshFrames(n);
  let best = n.frames[0];
  for (const f of n.frames) if (Math.abs(f.t - t) < Math.abs(best.t - t)) best = f;
  return best;
}

/* ─── 树布局（根在左，向右分层） ─── */
const NODE_W = 132, NODE_H = 132, COL_GAP = 190, ROW_GAP = 84, PAD = 24;
function layoutTree() {
  const wrap = $("#tree-wrap"), nodesBox = $("#tree-nodes"), svg = $("#tree-edges");
  state.nodes.length ? $("#tree-empty").classList.add("hidden") : $("#tree-empty").classList.remove("hidden");
  const pos = {};
  let rowY = 0;
  const place = (n, depth) => {
    const kids = childrenOf(n.id);
    let y;
    if (!kids.length) {
      y = rowY; rowY += NODE_H + ROW_GAP;
    } else {
      const ys = kids.map((k) => place(k, depth + 1));
      y = (Math.min(...ys) + Math.max(...ys)) / 2;
    }
    pos[n.id] = { x: PAD + depth * COL_GAP, y };
    return y;
  };
  state.nodes.filter(isRoot).forEach((r) => place(r, 0));
  nodesBox.innerHTML = "";
  const totalH = Math.max(rowY + PAD, wrap.clientHeight - 2);
  let maxX = 0;
  for (const n of state.nodes) maxX = Math.max(maxX, pos[n.id].x);
  const contentW = Math.max(maxX + NODE_W + PAD, wrap.clientWidth - 2);
  nodesBox.style.width = contentW + "px";
  nodesBox.style.height = totalH + "px";
  svg.style.width = contentW + "px";
  svg.style.height = totalH + "px";
  svg.removeAttribute("viewBox");
  svg.innerHTML = "";
  for (const n of state.nodes) {
    const p = pos[n.id];
    const el = document.createElement("div");
    el.className = "tnode" + (state.selectedId === n.id ? " selected" : "");
    el.style.left = p.x + "px";
    el.style.top = p.y + "px";
    el.innerHTML = `
      <img src="${n.thumbURL || frameAt(n, n.keyframeT).url}" alt="">
      <div class="tn-body">
        <div class="tn-name">${escapeHtml(n.name)}</div>
        <div class="tn-meta">
          <span class="mono">${n.duration.toFixed(1)}s</span>
          <span class="tn-slot mono">${n.slot ? `插槽 ${n.slot.start}–${n.slot.end}s` : '<span class="tn-root">根</span>'}</span>
        </div>
      </div>
      <div class="tn-dot mono">子 ×${childrenOf(n.id).length}</div>`;
    el.addEventListener("click", () => setSelected(n.id));
    el.addEventListener("dblclick", () => openNodePage(n.id));
    nodesBox.appendChild(el);
    if (n.parentId) {
      const pp = pos[n.parentId];
      const x1 = pp.x + NODE_W, y1 = pp.y + NODE_H / 2;
      const x2 = p.x, y2 = p.y + NODE_H / 2;
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      const mx = (x1 + x2) / 2;
      path.setAttribute("d", `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`);
      path.setAttribute("stroke", "rgba(140,140,170,.45)");
      path.setAttribute("stroke-width", "1.6");
      path.setAttribute("fill", "none");
      svg.appendChild(path);
    }
  }
}
function escapeHtml(s) { return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
function updateTreeActions() {
  const n = getNode(state.selectedId);
  $("#btn-add-child").disabled = !n;
  $("#btn-open-node").disabled = !n;
  $("#btn-del-node").disabled = !n;
}
/* 选中变更：全局参数与合成播放口都跟随所在树自动更新 */
function setSelected(id) {
  state.selectedId = id && getNode(id) ? id : null;
  const n = state.selectedId ? getNode(state.selectedId) : null;
  state.activeTreeId = n ? n.rootId : null;
  // 切树/换选：合成播放器归零并停止
  const P = state.play.compose;
  P.playing = false;
  cancelAnimationFrame(P.raf);
  P.t = 0;
  layoutTree();
  renderComposeTrack();
  renderGlobalRoom();
  applyFinalState(); // 本树有成片→真视频；否则 canvas 预演归零
  updateTreeActions();
  if (state.currentView === "node") {
    if (n) renderNodePage(); else backToGlobal();
  }
}

/* ─── 合成播放（DFS 递归：有子节点 → 按插槽融合；否则直接播放） ─── */
function flatten(node) {
  const kids = childrenOf(node.id).slice().sort((a, b) => a.slot.start - b.slot.start);
  const segs = [];
  let cur = 0;
  for (const k of kids) {
    if (k.slot.start > cur) segs.push({ node, t0: cur, t1: k.slot.start });
    segs.push(...flatten(k));
    cur = Math.max(cur, k.slot.end);
  }
  if (cur < node.duration) segs.push({ node, t0: cur, t1: node.duration });
  return segs;
}
function composeSegments() {
  const root = getNode(state.activeTreeId);
  return root ? flatten(root) : [];
}
function renderComposeTrack() {
  const root = getNode(state.activeTreeId);
  $("#compose-tree-name").textContent = root ? root.name : "未选择树";
  const segs = composeSegments();
  const total = segs.reduce((s, x) => s + (x.t1 - x.t0), 0);
  const box = $("#compose-segments");
  box.innerHTML = "";
  if (!total) { $("#compose-time").textContent = "0.0 / 0.0s"; return; }
  for (const s of segs) {
    const chip = document.createElement("div");
    chip.className = "seg-chip";
    chip.style.flex = String(s.t1 - s.t0);
    chip.style.background = nodeColor(s.node) + "55";
    chip.title = `${s.node.name} · ${s.t0.toFixed(1)}–${s.t1.toFixed(1)}s`;
    box.appendChild(chip);
  }
  if (!treeFinal()) $("#compose-time").textContent = `0.0 / ${total.toFixed(1)}s`;
}
function composeAt(t) {
  const segs = composeSegments();
  let acc = 0;
  for (const s of segs) {
    const d = s.t1 - s.t0;
    if (t <= acc + d || s === segs[segs.length - 1]) {
      return { seg: s, local: s.t0 + Math.min(t - acc, d) };
    }
    acc += d;
  }
  return null;
}
function totalDuration() { return composeSegments().reduce((s, x) => s + (x.t1 - x.t0), 0); }
function drawComposeFrame() {
  const c = $("#compose-canvas"), ctx = c.getContext("2d");
  const segs = composeSegments();
  if (!segs.length) { ctx.fillStyle = "#000"; ctx.fillRect(0, 0, c.width, c.height); $("#compose-now").textContent = "—"; return; }
  const hit = composeAt(state.play.compose.t);
  if (!hit) return;
  drawScene(ctx, c.width, c.height, hit.seg.node, hit.local);
  $("#compose-now").textContent = `预演（非成片） · ${hit.seg.node.name} — 序列内 ${hit.local.toFixed(2)}s${hit.seg.node.slot ? `（插槽 ${hit.seg.node.slot.start}–${hit.seg.node.slot.end}s）` : ""}`;
  const total = totalDuration();
  $("#compose-progress").style.width = `${(state.play.compose.t / total) * 100}%`;
  $("#compose-time").textContent = `${state.play.compose.t.toFixed(1)} / ${total.toFixed(1)}s`;
}
function treeFinal() { return state.final && state.final.treeId === state.activeTreeId ? state.final : null; }
function applyFinalState() {
  const v = $("#final-video"), c = $("#compose-canvas");
  const f = treeFinal();
  const P = state.play.compose;
  if (!f) { // 本树无成片：回到 canvas 预演
    if (!v.classList.contains("hidden")) { v.pause(); v.classList.add("hidden"); v.removeAttribute("src"); v.load(); }
    v.dataset.mtime = "";
    c.classList.remove("hidden");
    P.playing = false;
    cancelAnimationFrame(P.raf);
    $("#btn-compose-play").textContent = "▶";
    if (($("#compose-result").textContent || "").startsWith("✓")) $("#compose-result").textContent = "";
    drawComposeFrame();
    return;
  }
  if (v.dataset.mtime !== String(f.mtime)) { // 成片更新才换源（防每次同步重载）
    v.dataset.mtime = String(f.mtime);
    v.src = "/data/" + f.file + "?v=" + f.mtime;
    v.load();
  }
  c.classList.add("hidden");
  v.classList.remove("hidden");
  P.playing = false;
  cancelAnimationFrame(P.raf);
  $("#btn-compose-play").textContent = v.paused ? "▶" : "⏸";
  const d = totalDuration();
  if (d) $("#compose-now").textContent = `成片 · ${v.currentTime.toFixed(2)}s / ${d.toFixed(1)}s（真视频）`;
  if (!$("#compose-result").textContent) // 刷新后也能看到成片归属（非本次会话合成时才填）
    $("#compose-result").textContent = `✓ ${f.file} · ${(f.seams || []).length ? `${(f.seams || []).length} 处插槽融合` : "纯根序列"}${f.created ? " · " + f.created : ""}`;
}
function toggleComposePlay() {
  const f = treeFinal();
  if (f) { // 有成片：▶ 直接控制真视频（与控件栏同一元素）
    const v = $("#final-video");
    if (v.paused) v.play().catch(() => toast("浏览器拦截自动播放：再点一次 ▶"));
    else v.pause();
    return;
  }
  const P = state.play.compose;
  if (P.playing) { P.playing = false; cancelAnimationFrame(P.raf); $("#btn-compose-play").textContent = "▶"; return; }
  const total = totalDuration();
  if (!total) { toast("当前树为空：先选中一棵树并建根节点"); return; }
  if (P.t >= total) P.t = 0;
  P.playing = true;
  $("#btn-compose-play").textContent = "⏸";
  let last = performance.now();
  const step = (now) => {
    if (!P.playing) return;
    P.t = Math.min(P.t + (now - last) / 1000, total);
    last = now;
    drawComposeFrame();
    if (P.t >= total) { P.playing = false; $("#btn-compose-play").textContent = "▶"; return; }
    P.raf = requestAnimationFrame(step);
  };
  P.raf = requestAnimationFrame(step);
}

/* ─── 单节点页面 ─── */
function openNodePage(id) {
  state.selectedId = id;
  const n = getNode(id);
  if (n) state.activeTreeId = n.rootId; // 打开即跟随所在树
  state.selectedFrameT = null;
  state.currentView = "node";
  state.nodeTab = "frames";
  $("#global-view").classList.add("hidden");
  $("#node-view").classList.remove("hidden");
  renderNodePage();
}
function backToGlobal() {
  state.currentView = "global";
  state.play.node.playing = false;
  cancelAnimationFrame(state.play.node.raf);
  $("#node-view").classList.add("hidden");
  $("#global-view").classList.remove("hidden");
  layoutTree(); renderComposeTrack(); applyFinalState(); updateTreeActions();
}
function renderNodePage() {
  const n = getNode(state.selectedId);
  if (!n) return backToGlobal();
  if (!["frames", "video"].includes(state.nodeTab)) state.nodeTab = "frames"; // 通道页已移除
  const [cw, chh] = state.canvas || [1056, 592];
  $("#node-title-thumb").src = n.thumbURL || frameAt(n, n.keyframeT).url;
  $("#node-title").textContent = n.name;
  $("#node-sub").textContent = isRoot(n) ? "根节点 · 关键帧：文生图 / 本地挂载 · 素材帧：图生图" : `子节点 · 父：${getNode(n.parentId)?.name || "?"} · 关键帧：图生图（参考父关键帧）`;
  $("#node-meta").innerHTML = `时长 ${n.duration.toFixed(1)}s ｜ 合成规格 ${cw}×${chh} / 30fps<br>${
    n.slot ? `插槽 ${n.slot.start}–${n.slot.end}s（父序列内）` : "根序列（无插槽）"}
    ${n.generatedVideo ? " ｜ ✅ 首尾帧通道已产出" : ""}`;
  $$("#node-tabs .tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === state.nodeTab));
  ["frames", "video"].forEach((k) => $("#tab-" + k).classList.toggle("hidden", k !== state.nodeTab));
  if (state.nodeTab === "frames") renderFramesTab(n);
  if (state.nodeTab === "video") renderVideoTab(n);
}
/* ─── 画幅判定：帧实际分辨率/比例 vs 视频通道准绳（全局比例） ─── */
const ASPECT_STD = { "21:9": 21 / 9, "16:9": 16 / 9, "4:3": 4 / 3, "1:1": 1, "3:4": 3 / 4, "9:16": 9 / 16 };
/* 实际宽高归入最接近的标准比例档（768×416 是 16:9 的舍入，3.8% 偏差内仍归 16:9） */
function nearestAspect(w, h) {
  const r = w / h;
  let best = null, bestDiff = Infinity;
  for (const [k, v] of Object.entries(ASPECT_STD)) {
    const diff = Math.abs(r - v) / v;
    if (diff < bestDiff) { best = k; bestDiff = diff; }
  }
  return bestDiff <= 0.08 ? best : null;
}
/* 解析全局分辨率文本（如「768×416（固定）」→ {w:768,h:416}） */
function parseWH(resolution) {
  const m = String(resolution || "").match(/(\d+)\s*[×x]\s*(\d+)/);
  return m ? { w: +m[1], h: +m[2] } : null;
}
/* 帧 meta 文本：W×H · 比例 r ✓/≠ · 分辨率 ✓/≠（比例或分辨率不符即 bad=true 报红） */
function frameMeta(w, h, rootId, suffix) {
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
  else { parts.push(`分辨率 ≠ ${tsz.w}×${tsz.h}`); bad = true; }
  return { text: `${w}×${h} · ${parts.join(" · ")}${suffix ? " · " + suffix : ""}`, bad };
}
/* 绑定帧图与底部 meta：加载完按 naturalWidth/Height 判定（fixedWH 时用固定尺寸，如子首尾帧=归化抽帧），不符报红 */
function bindFrameMeta(imgEl, metaEl, rootId, suffix, fixedWH) {
  const update = () => {
    const wh = fixedWH || (imgEl.src && imgEl.complete && imgEl.naturalWidth
      ? { w: imgEl.naturalWidth, h: imgEl.naturalHeight } : null);
    if (!wh) {
      metaEl.textContent = "—"; metaEl.classList.remove("bad"); imgEl.classList.remove("bad-frame");
      return;
    }
    const m = frameMeta(wh.w, wh.h, rootId, suffix);
    metaEl.textContent = m.text;
    metaEl.classList.toggle("bad", m.bad);
    imgEl.classList.toggle("bad-frame", m.bad);
  };
  imgEl.onload = update;
  imgEl.onerror = () => { metaEl.textContent = "—"; metaEl.classList.remove("bad"); imgEl.classList.remove("bad-frame"); };
  if (imgEl.complete) update(); // 同 src 已缓存：直接刷新
}
function renderFramesTab(n) {
  const kf = $("#img-keyframe"), meta = $("#kf-meta");
  const suffix = n.assetImage ? (isRoot(n) ? "关键帧（文生图 / 本地挂载）" : "关键帧（图生图 · 参考父关键帧）") : "预览帧（尚未产出关键帧）";
  bindFrameMeta(kf, meta, n.rootId, suffix);
  kf.onerror = () => { meta.textContent = "尚未生成关键帧：用右侧通道生成，或在根节点本地挂载"; meta.classList.remove("bad"); kf.classList.remove("bad-frame"); };
  const src = n.thumbURL || frameAt(n, n.keyframeT).url;
  if (kf.getAttribute("src") === src && kf.complete && kf.naturalWidth) kf.onload(); // 同源已缓存：直接刷新元信息
  else kf.src = src;
  renderMaterials(n);
  renderGenChannels(n);
}
/* 素材帧集合：第一帧 = 关键帧（同一文件引用，不复制）；其余素材帧全部由自身关键帧图生图生成（一次一张，入库自动对齐画幅准绳） */
function renderMaterials(n) {
  const grid = $("#materials-grid");
  const mats = n.materials || [];
  grid.innerHTML = "";
  if (!mats.length) {
    grid.innerHTML = `<div class="mat-empty">尚无素材帧：先产出关键帧（根 = 文生图 / 本地挂载，子 = 图生图·参考父关键帧）作为集合第一帧</div>`;
  }
  mats.forEach((m, i) => {
    const el = document.createElement("div");
    el.className = "mat-card" + (i === 0 ? " mat-key" : "");
    el.innerHTML = `
      <img src="/data/${m.file}" alt="素材帧 ${i}">
      <div class="mat-cap"><span>${i === 0 ? "关键帧 · 默认首帧" : `素材帧 ${i}`}</span>
        <span class="mono">${m.source === "keyframe" ? "引用" : "图生图"}</span></div>`;
    grid.appendChild(el);
  });
  const btn = $("#btn-add-material");
  const bar = $("#materials-actions .ch-progress > div");
  btn.disabled = !n.assetImage;
  $("#materials-count").textContent = mats.length
    ? `共 ${mats.length} 张（关键帧 1 + 素材帧 ${mats.length - 1}）`
    : "共 0 张 · 关键帧尚未产出";
  btn.onclick = () => generateMaterial(n, btn, bar);
}
/* 素材帧生成：图生图，参考图 = 自身关键帧（一次一张，逐张构成集合） */
async function generateMaterial(n, btn, bar) {
  if (LIVE.stop) return toast("已紧急停止：先在顶栏恢复运行");
  btn.disabled = true;
  let r;
  try { r = await api.post("/api/run", { nodeId: n.id, channel: "i2i", mode: "material" }); }
  catch (e) { btn.disabled = false; return toast("提交失败：" + e.message); }
  if (!r.ok) { btn.disabled = false; return toast("通道拒绝：" + r.error); }
  toast("素材帧任务已提交（图生图 · 参考自身关键帧，一次一张）…");
  const res = await waitJobs(r.jobs || [], bar);
  btn.disabled = false;
  setTimeout(() => (bar.style.width = "0%"), 600);
  if (!res.ok) return toast(`素材帧生成失败：${res.error}`);
  await syncFromServer();
  toast(`素材帧已入库（+${res.charged.toFixed(2)} 积分 · 自动对齐视频通道画幅）`);
}

/* 单节点播放器 */
function renderVideoTab(n) {
  state.play.node.t = 0;
  $("#node-slot-info").innerHTML = n.slot
    ? `本序列为父序列的插槽展开：父序列 ${n.slot.start}–${n.slot.end}s 区间 → 本节点 ${n.duration.toFixed(1)}s 序列<br>参考图只从自身素材帧集合选（不再从父序列抽帧）；合成仍按插槽替换父序列，接缝按语义级连贯验收。`
    : `根序列：由「关键帧 + 素材帧集合 → 首尾帧视频」逐段产出；子节点插槽将覆盖本序列对应区段。`;
  const vid = $("#node-video"), cv = $("#node-canvas"), list = $("#node-clip-list");
  const clips = n.clips || [];
  if (clips.length) {
    // 真机产出：播放节点完整序列（多段 concat，服务端缓存），不再只播最后一段
    vid.classList.remove("hidden");
    cv.classList.add("hidden");
    const last = clips[clips.length - 1];
    const vtag = clips.length + "-" + (last.taskId || "x");
    if (vid.dataset.v !== vtag) { // 稳定版本号：同步刷新/同段重渲染不打断播放
      vid.dataset.v = vtag;
      vid.removeAttribute("src");
      $("#node-time").textContent = "节点序列归化中…";
      api.post("/api/node-video", { nodeId: n.id }).then((r) => {
        if (vid.dataset.v !== vtag) return;
        vid.src = "/data/" + (r.ok ? r.file : last.file) + "?v=" + vtag;
        $("#node-time").textContent = `0.0 / ${n.duration.toFixed(1)}s`;
      }).catch(() => {
        if (vid.dataset.v === vtag) vid.src = "/data/" + last.file + "?v=" + vtag;
      });
    }
    list.innerHTML = clips.map((c, i) =>
      `<span class="chip">段${i + 1} · ${c.seconds}s · ${Number(c.charged || 0).toFixed(2)}积分</span>`).join(" ");
  } else {
    vid.classList.add("hidden");
    vid.removeAttribute("src");
    vid.dataset.v = "";
    cv.classList.remove("hidden");
    $("#node-time").textContent = `0.0 / ${n.duration.toFixed(1)}s`;
    list.innerHTML = `<span class="chip">尚无真机产出：在下方「通道」运行首尾帧视频</span>`;
    drawNodeFrame();
  }
  renderVideoChannel(n);
}
function drawNodeFrame() {
  const n = getNode(state.selectedId);
  const c = $("#node-canvas"), ctx = c.getContext("2d");
  drawScene(ctx, c.width, c.height, n, state.play.node.t);
  $("#node-progress").style.width = `${(state.play.node.t / n.duration) * 100}%`;
  $("#node-time").textContent = `${state.play.node.t.toFixed(1)} / ${n.duration.toFixed(1)}s`;
}
function toggleNodePlay() {
  const n = getNode(state.selectedId);
  if ((n.clips || []).length) { // 有真段：▶ 控制真视频（canvas 已隐藏）
    const v = $("#node-video");
    if (v.paused) v.play().catch(() => toast("浏览器拦截自动播放：再点一次 ▶"));
    else v.pause();
    return;
  }
  const P = state.play.node;
  if (P.playing) { P.playing = false; cancelAnimationFrame(P.raf); $("#btn-node-play").textContent = "▶"; return; }
  if (P.t >= n.duration) P.t = 0;
  P.playing = true;
  $("#btn-node-play").textContent = "⏸";
  let last = performance.now();
  const step = (now) => {
    if (!P.playing) return;
    P.t = Math.min(P.t + (now - last) / 1000, n.duration);
    last = now;
    drawNodeFrame();
    if (P.t >= n.duration) { P.playing = false; $("#btn-node-play").textContent = "▶"; return; }
    P.raf = requestAnimationFrame(step);
  };
  P.raf = requestAnimationFrame(step);
}

/* 该栏在全局通道配置中的参数只读文本（分辨率 · 比例 [· 帧率]，未配置时提示） */
function paramText(n, kind) {
  const pick = pickOf(n, kind) || {};
  const parts = [
    pick.resolution ? `分辨率 ${pick.resolution}` : "",
    pick.aspect ? `比例 ${pick.aspect}` : "",
    pick.fps ? `帧率 ${pick.fps}` : "",
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : "未配置（在全局通道配置中选择）";
}
/* 生成通道卡（帧页第一排）：根=文生图 + 本地挂载；非根=仅图生图（关键帧 = 参考父关键帧图生图生成）。参数为全局通道配置值的只读展示 */
function renderGenChannels(n) {
  const box = $("#gen-channels");
  box.innerHTML = "";
  const tree = state.trees[n.rootId] || {};
  const gp = tree.globalParams || DEFAULT_GP();
  const kinds = isRoot(n) ? ["t2i"] : ["i2i"];
  const parent = isRoot(n) ? null : getNode(n.parentId);
  const parentReady = !!(parent && parent.assetImage);
  for (const kind of kinds) {
    const ch = treePickChannel(n, kind);
    const card = document.createElement("div");
    card.className = "ch-card";
    const blocked = kind === "i2i" && !parentReady;
    const params =
      kind === "i2i"
        ? `<div class="gpin">🖼 参考图：父节点关键帧（引用）→ 产出本节点关键帧 · 关键帧变更会重置素材帧集合（旧素材帧失效，需重新生成）</div>
           <label class="field">变化描述<textarea rows="2" data-p="prompt">人物姿态：…（只写姿态与表情变化，人物与画风保持一致）</textarea></label>`
        : `<label class="field">画面提示词<textarea rows="2" data-p="prompt">${gp.prompt}</textarea></label>
           <div class="gpin">📦 1 张/次（当前通道固定最低配置）· 产出即本节点关键帧（素材帧集合第一帧）</div>`;
    card.innerHTML = `
      <div class="ch-name">${CH_LABEL[kind]}<span class="ch-kind">${kind.toUpperCase()}</span></div>
      <div class="ch-kind" style="border:none;padding-left:0;margin-top:4px">本树通道：${escapeHtml(ch ? ch.label : "—")}${ch && !ch.webappId ? "（未绑定）" : ""}</div>
      <div class="ch-params">
        <div class="gpin">⚙ 全局参数（只读）：${paramText(n, kind)}</div>
        ${params}
      </div>
      <div class="ch-run">
        <button class="btn primary" data-run="${kind}" ${blocked ? "disabled" : ""}>运行生成</button>
        <div class="ch-progress"><div></div></div>
      </div>
      ${blocked ? `<div class="ch-block danger">🚫 父节点「${escapeHtml(parent.name)}」尚无关键帧：子关键帧只能以父关键帧为参考图图生图生成（不再从父序列抽帧）</div>` : ""}`;
    card.querySelector("[data-run]").addEventListener("click", (e) => runChannel(n, kind, card, e.target, kind === "i2i" ? { mode: "keyframe" } : {}));
    box.appendChild(card);
  }
  if (isRoot(n)) {
    // 本地挂载：上传本地图片作为关键帧（落盘原文件，作为素材帧集合第一帧，同一文件引用，不复制）
    const card = document.createElement("div");
    card.className = "ch-card";
    card.innerHTML = `
      <div class="ch-name">本地挂载<span class="ch-kind">LOCAL</span></div>
      <div class="ch-kind" style="border:none;padding-left:0;margin-top:4px">上传本地图片直接作为关键帧</div>
      <div class="ch-params">
        <div class="gpin">📁 图片落盘为独立文件，作为素材帧集合第一帧（同一文件引用，不复制）</div>
        <label class="field">选择图片（png / jpg / webp）<input type="file" accept="image/png,image/jpeg,image/webp" data-p="file"></label>
      </div>
      <div class="ch-run"><button class="btn primary" data-mount>挂载为关键帧</button></div>`;
    card.querySelector("[data-mount]").addEventListener("click", () => mountLocalImage(n, card));
    box.appendChild(card);
  }
  renderAlignChannel(n, box);
}
/* 剪辑通道 · 全局对齐（注册表 kind=align，本地 ffmpeg 零积分）：把当前关键帧 cover 对齐到目标画幅。两选项默认取全局参数值（视频通道配置） */
function renderAlignChannel(n, box) {
  const alignCh = channelsOf("align")[0] || null;
  if (!alignCh) return;
  const flfPick = ((state.trees[n.rootId] || {}).picks || {}).flf || {};
  const tsz = parseWH(flfPick.resolution);
  const resList = (alignCh.resolutions || []).map(String);
  const defRes = tsz ? `${tsz.w}×${tsz.h}` : (resList[0] || "");
  if (defRes && !resList.includes(defRes)) resList.unshift(defRes); // 全局值不在注册表选项时动态补一项
  const aspList = (alignCh.aspects || []).map(String);
  const defAsp = flfPick.aspect && flfPick.aspect !== "auto" && aspList.includes(flfPick.aspect)
    ? flfPick.aspect : (aspList[0] || "16:9");
  const card = document.createElement("div");
  card.className = "ch-card";
  card.innerHTML = `
    <div class="ch-name">剪辑 · 全局对齐<span class="ch-kind">ALIGN</span></div>
    <div class="ch-kind" style="border:none;padding-left:0;margin-top:4px">本注册通道：${escapeHtml(alignCh.label)}</div>
    <div class="ch-params">
      <div class="gpin">🖼 剪辑对象：当前关键帧（本地 ffmpeg 处理，不调 RunningHub、零积分）· 对齐会重置素材帧集合（关键帧变更 → 旧素材帧失效）</div>
      <div class="gpin">🎯 两选项默认值 = 全局参数值（取自视频通道配置）</div>
      <label class="field">目标分辨率<select data-p="resolution">${resList.map((v) => `<option${v === defRes ? " selected" : ""}>${escapeHtml(v)}</option>`).join("")}</select></label>
      <label class="field">目标比例<select data-p="aspect">${aspList.map((v) => `<option${v === defAsp ? " selected" : ""}>${escapeHtml(v)}</option>`).join("")}</select></label>
    </div>
    <div class="ch-run"><button class="btn primary" data-align ${n.assetImage ? "" : "disabled"}>对齐关键帧</button></div>
    ${n.assetImage ? "" : `<div class="ch-block">🚫 节点尚无关键帧：先生成或挂载关键帧，再做对齐</div>`}`;
  card.querySelector("[data-align]").addEventListener("click", (e) => alignFrame(n, card, e.target));
  box.appendChild(card);
}
async function alignFrame(n, card, btn) {
  const res = card.querySelector('[data-p="resolution"]').value;
  const asp = card.querySelector('[data-p="aspect"]').value;
  btn.disabled = true;
  btn.textContent = "对齐中…";
  const r = await api.post("/api/align", { nodeId: n.id, resolution: res, aspect: asp });
  if (!r.ok) {
    toast("对齐失败：" + r.error);
    btn.disabled = false;
    btn.textContent = "对齐关键帧";
    return;
  }
  const cleared = Number(r.materialsCleared || 0);
  toast(`关键帧已对齐：${r.from ? r.from + " → " : ""}${r.resolution} · ${r.aspect}（本地剪辑，零积分）${cleared ? ` · 已重置 ${cleared} 张素材帧` : ""}`);
  await syncFromServer();
}
async function mountLocalImage(n, card) {
  const f = card.querySelector('[data-p="file"]').files[0];
  if (!f) return toast("先选择一张本地图片（png / jpg / webp）");
  if (f.size > 30 * 1024 * 1024) return toast("图片超过 30MB，请压缩后再挂载");
  const dataUrl = await new Promise((res, rej) => {
    const rd = new FileReader();
    rd.onload = () => res(rd.result);
    rd.onerror = rej;
    rd.readAsDataURL(f);
  });
  const r = await api.post("/api/mount", { nodeId: n.id, dataUrl });
  if (!r.ok) return toast("挂载失败：" + r.error);
  await syncFromServer();
  toast(`本地图片已挂载为关键帧（${r.assetImage}）`);
}
/* 取图片像素尺寸（素材帧画幅预判用），失败返回 null（不作锁） */
function loadImgWH(url) {
  return new Promise((res) => {
    const im = new Image();
    im.onload = () => res({ w: im.naturalWidth, h: im.naturalHeight });
    im.onerror = () => res(null);
    im.src = url;
  });
}
/* 通道参考图槽位数：注册表 refSlots 优先，否则按 api.first/last 推导；视频段最多用前两槽（首/尾） */
function refSlotCount(ch) {
  const slots = ch && Array.isArray(ch.refSlots) && ch.refSlots.length
    ? ch.refSlots
    : (ch && ch.api && ch.api.first ? (ch.api.last ? ["first", "last"] : ["first"]) : []);
  return Math.max(1, Math.min(2, slots.length || 1));
}
/* 本节点视频参考图（素材帧索引）：默认素材帧 ≥2 且通道 ≥2 槽 → [0,1]（首/尾各一），否则 [0]（单张=自环同锚） */
function selectedRefs(n) {
  const mats = n.materials || [];
  const max = refSlotCount(treePickChannel(n, "flf"));
  const cached = Array.isArray(state.refPick[n.id]) ? state.refPick[n.id] : null;
  let pick = cached && cached.length ? cached.slice() : (mats.length >= 2 && max >= 2 ? [0, 1] : [0]);
  pick = [...new Set(pick)].filter((i) => i >= 0 && i < mats.length).sort((a, b) => a - b).slice(0, max);
  state.refPick[n.id] = pick; // 素材帧重置/换通道后自动收敛并回写
  return pick;
}
/* 视频页 · 通道：首尾帧视频卡。参考图只从本节点素材帧集合选（张数 = 通道槽位），选中帧画幅不符准绳 → 锁死不可运行 */
async function renderVideoChannel(n) {
  const box = $("#video-channel-cards");
  if (!box) return;
  box.innerHTML = "";
  const tree = state.trees[n.rootId] || {};
  const gp = tree.globalParams || DEFAULT_GP();
  const ch = treePickChannel(n, "flf");
  const chLabel = (ch && ch.label) || "当前通道";
  const maxSlots = refSlotCount(ch);
  const mats = n.materials || [];
  const picked = mats.length ? selectedRefs(n) : [];
  let canRun = mats.length > 0;
  let blockedDanger = false; // 画幅不符=数据错误，提示块用红色
  let reason = "本节点尚无素材帧集合：先产出关键帧（集合第一帧），再在「帧」页生成素材帧";
  if (!mats.length && !isRoot(n)) {
    const p = getNode(n.parentId);
    reason = p && !p.assetImage
      ? `父节点「${p.name}」尚无关键帧：先给父节点产出关键帧，本节点再以父关键帧为参考图图生图生成关键帧`
      : "本节点尚无关键帧：先在「帧」页用图生图（参考父关键帧）产出关键帧，再生成素材帧";
  }
  /* 画幅预判：每张选中素材帧都必须符合视频通道准绳（不符 → 锁死报红） */
  if (canRun) {
    const flfPick = (tree.picks || {}).flf || {};
    const tsz = parseWH(flfPick.resolution);
    const badRefs = [];
    for (const i of picked) {
      const wh = await loadImgWH("/data/" + mats[i].file);
      if (state.selectedId !== n.id || state.currentView !== "node" || state.nodeTab !== "video") return;
      if (!wh) continue;
      const real = nearestAspect(wh.w, wh.h);
      const aspectBad = !!flfPick.aspect && flfPick.aspect !== "auto" && real !== flfPick.aspect;
      const sizeBad = !!tsz && (wh.w !== tsz.w || wh.h !== tsz.h);
      if (aspectBad || sizeBad) {
        badRefs.push(`素材帧 ${i}（${wh.w}×${wh.h}${aspectBad ? ` 比例 ${real || "非标"} ≠ ${flfPick.aspect}` : ""}${sizeBad ? ` 分辨率 ≠ ${tsz.w}×${tsz.h}` : ""}）`);
      }
    }
    if (badRefs.length) {
      canRun = false;
      blockedDanger = true;
      reason = `选中素材帧画幅不符视频准绳：${badRefs.join("；")} —— 先重新生成素材帧（入库自动对齐）或用剪辑对齐修正`;
    }
  }
  const grid = mats.map((m, i) => `
    <div class="ref-thumb${picked.includes(i) ? " on" : ""}" data-ref="${i}" title="第 ${i + 1} 张 · ${m.source === "keyframe" ? "关键帧" : "素材帧"}">
      <img src="/data/${m.file}" alt="素材帧 ${i}">
      ${picked.includes(i) ? `<span class="ref-idx">${picked.indexOf(i) + 1}</span>` : ""}
      <span class="ref-tag">${i === 0 ? "关键帧" : "素材帧 " + i}</span>
    </div>`).join("");
  const card = document.createElement("div");
  card.className = "ch-card";
  card.innerHTML = `
    <div class="ch-name">首尾帧视频<span class="ch-kind">FLF</span></div>
    <div class="ch-kind" style="border:none;padding-left:0;margin-top:4px">本树通道：${escapeHtml(ch ? ch.label : "—")}${ch && !ch.webappId ? "（未绑定）" : ""}</div>
    <div class="ch-params">
      <div class="gpin">⚙ 全局参数（只读）：${paramText(n, "flf")}</div>
      <div class="gpin">🎞 参考图：只从本节点素材帧集合选 · 通道 ${maxSlots} 个槽位 · 已选 ${picked.length} 张（第 1 张→首帧槽${picked.length > 1 ? "，第 2 张→尾帧槽" : "；只选 1 张 = 自环同锚"}）</div>
      ${mats.length ? `<div class="ref-grid">${grid}</div>` : ""}
      <label class="field">时长（秒）<select data-p="dur"><option value="5"${n.duration <= 5 ? " selected" : ""}>5s（≈19–33 积分）</option><option value="10"${n.duration > 5 ? " selected" : ""}>10s（≈30–33 积分）</option></select></label>
      <label class="field">生成提示词<textarea rows="2" data-p="prompt">${gp.prompt}</textarea></label>
    </div>
    <div class="ch-run">
      <button class="btn primary" data-run="flf" ${canRun ? "" : "disabled"}>运行生成</button>
      <div class="ch-progress"><div></div></div>
    </div>
    ${canRun ? "" : `<div class="ch-block${blockedDanger ? " danger" : ""}">🚫 ${reason}</div>`}`;
  card.querySelectorAll(".ref-thumb").forEach((el) => el.addEventListener("click", () => {
    const i = Number(el.dataset.ref);
    let cur = selectedRefs(n).slice();
    if (cur.includes(i)) {
      if (cur.length === 1) return toast("至少保留 1 张参考图（单张 = 自环同锚）");
      cur = cur.filter((x) => x !== i);
    } else {
      if (cur.length >= maxSlots) return toast(`通道「${chLabel}」只有 ${maxSlots} 个参考图槽位：先取消一张再选`);
      cur.push(i);
    }
    state.refPick[n.id] = [...new Set(cur)].sort((a, b) => a - b);
    renderVideoChannel(n); // 局部重绘：槽位序号与画幅预判随之刷新
  }));
  card.querySelector("[data-run]").addEventListener("click", (e) => runChannel(n, "flf", card, e.target));
  box.appendChild(card);
}
/* 通用任务轮询：5s/次，20 分钟超时；返回 {ok, error, charged, secs}（通道与素材帧共用） */
async function waitJobs(ids, bar) {
  const t0 = Date.now();
  while (true) {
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
    if (bar) bar.style.width = (failed ? 100 : allDone ? 100 : prog) + "%";
    const secs = ((Date.now() - t0) / 1000).toFixed(0);
    if (failed) return { ok: false, error: failed.error || "未知", charged: 0, secs };
    if (allDone) return { ok: true, error: null, charged, secs };
  }
}
/* 通道运行 = 真实提交（严格经 TVB 后端 → RunningHub），轮询到落盘为止；extra 透传（i2i 的 mode 等） */
async function runChannel(n, kind, card, btn, extra = {}) {
  if (LIVE.stop) return toast("已紧急停止：先在顶栏恢复运行");
  btn.disabled = true;
  const bar = card.querySelector(".ch-progress > div");
  const body = { nodeId: n.id, channel: kind, ...extra };
  const promptEl = card.querySelector('[data-p="prompt"]');
  if (promptEl && promptEl.value.trim()) body.prompt = promptEl.value.trim(); // 卡片提示词优先级高于全局
  if (kind === "flf") {
    const durEl = card.querySelector('[data-p="dur"]');
    body.duration = durEl && String(durEl.value) === "5" ? 5 : 10; // 通道只支持 5/10s（与后端硬校验一致）
    body.count = 1;
    body.refs = selectedRefs(n); // 参考图只从本节点素材帧集合选（第 1 张→首帧槽，第 2 张→尾帧槽）
  }
  let pr;
  try {
    pr = await api.post("/api/run", body);
  } catch (e) {
    btn.disabled = false;
    return toast("提交失败：" + e.message);
  }
  if (!pr.ok) { btn.disabled = false; return toast("通道拒绝：" + pr.error); }
  const ids = pr.jobs || [];
  toast(`${CH_LABEL[kind]}已提交（${ids.length} 个真实任务），等待 RunningHub 产出…`);
  const res = await waitJobs(ids, bar);
  btn.disabled = false;
  setTimeout(() => (bar.style.width = "0%"), 600);
  if (!res.ok) return toast(`真实任务失败：${res.error}`);
  await syncFromServer();
  toast(kind === "i2i"
    ? `子关键帧已产出（参考父关键帧 · +${res.charged.toFixed(2)} 积分 · 素材帧集合已重置为 1 张）`
    : `${CH_LABEL[kind]}完成：真机产出已落盘（+${res.charged.toFixed(2)} 积分 · 用时 ${res.secs}s）`);
}

/* ─── 开插槽弹窗 ─── */
let addParent = null;
function openAddModal(parent) {
  addParent = parent;
  $("#mask-add").classList.remove("hidden");
  $("#modal-add").classList.remove("hidden");
  const kids = childrenOf(parent.id);
  $("#add-parent-info").innerHTML =
    `父节点：<b style="color:#e8e8f0">${escapeHtml(parent.name)}</b> · 序列 0–${parent.duration.toFixed(1)}s` +
    (kids.length ? `<br>已有插槽：${kids.map((k) => `${k.slot.start}–${k.slot.end}s`).join("，")}` : "<br>暂无子插槽");
  const s1 = $("#slot-start"), s2 = $("#slot-end");
  s1.max = parent.duration; s2.max = parent.duration;
  s1.value = Math.min(2, parent.duration - 1).toFixed(1);
  s2.value = Math.min(5, parent.duration).toFixed(1);
  $("#add-name").value = "";
  const sel = $("#add-channel");
  sel.innerHTML = "";
  for (const k of ["flf", "i2i"]) for (const c of channelsOf(k)) {
    const o = document.createElement("option");
    o.value = k + "|" + c.id;
    o.textContent = `${CH_LABEL[k]} · ${c.label}`;
    sel.appendChild(o);
  }
  updateSlotPreview();
}
function slotValidation() {
  const s = parseFloat($("#slot-start").value), e = parseFloat($("#slot-end").value);
  if (isNaN(s) || isNaN(e)) return { ok: false, msg: "请输入起止时间" };
  if (s < 0 || e > addParent.duration + 1e-6) return { ok: false, msg: `范围须在 0–${addParent.duration.toFixed(1)}s 内` };
  if (e <= s) return { ok: false, msg: "终点须大于起点（插槽不能为 0 或负长）" };
  if (e - s < 0.5) return { ok: false, msg: "插槽至少 0.5s" };
  for (const k of childrenOf(addParent.id)) {
    if (s < k.slot.end - 1e-6 && e > k.slot.start + 1e-6)
      return { ok: false, msg: `与已有插槽 ${k.slot.start.toFixed(1)}–${k.slot.end.toFixed(1)}s 交叉（同级插槽不能交叉；如要覆盖请先删旧插槽）` };
  }
  return { ok: true, msg: `有效插槽 ${(e - s).toFixed(1)}s · 子节点关键帧将以父节点关键帧为参考图图生图生成（不再从父序列抽帧）`, s, e };
}
function updateSlotPreview() {
  const v = slotValidation();
  const hint = $("#slot-hint");
  hint.textContent = v.msg;
  hint.className = "drawer-note " + (v.ok ? "ok" : "err");
  $("#btn-confirm-add").disabled = !v.ok;
  if (v.ok) {
    $("#slot-first-img").src = frameDataURL(addParent, v.s);
    $("#slot-last-img").src = frameDataURL(addParent, v.e);
  } else {
    $("#slot-first-img").src = ""; $("#slot-last-img").src = "";
  }
}
function confirmAdd() {
  const v = slotValidation();
  if (!v.ok) return;
  const name = $("#add-name").value.trim() || `节点 ${state.nodes.length + 1}`;
  api.post("/api/child", { parentId: addParent.id, name, slotStart: v.s, slotEnd: v.e }).then(async (r) => {
    if (!r.ok) return toast("创建失败：" + r.error);
    closeAddModal();
    await syncFromServer();
    setSelected(r.node.id);
    toast(`已创建子节点「${name}」（插槽 ${v.s}–${v.e}s，关键帧待以父关键帧图生图生成）`);
  });
}
function closeAddModal() {
  $("#mask-add").classList.add("hidden");
  $("#modal-add").classList.add("hidden");
  addParent = null;
}

/* ─── 新建根节点（命名，自成新树） ─── */
function openRootModal() {
  $("#root-name").value = "";
  $("#mask-root").classList.remove("hidden");
  $("#modal-root").classList.remove("hidden");
  setTimeout(() => $("#root-name").focus(), 30);
}
function closeRootModal() {
  $("#mask-root").classList.add("hidden");
  $("#modal-root").classList.add("hidden");
}
function confirmRoot() {
  const name = $("#root-name").value.trim() || "自习室·根";
  const duration = +$("#root-duration").value || 25;
  api.post("/api/boot", { name, duration }).then(async (r) => {
    if (!r.ok) return toast("创建失败：" + r.error);
    closeRootModal();
    await syncFromServer();
    setSelected(r.node.id);
    toast(`根节点「${name}」已建立（${duration}s，真实落盘）：可用通道 = 文生图 + 首尾帧视频`);
  });
}

/* ─── 删除节点（二次确认，级联删除全部后代） ─── */
let delTargetId = null;
function collectSubtree(id) {
  const out = [getNode(id)];
  for (const k of childrenOf(id)) out.push(...collectSubtree(k.id));
  return out.filter(Boolean);
}
function requestDelete(id) {
  const n = getNode(id);
  if (!n) return;
  delTargetId = id;
  const sub = collectSubtree(id);
  $("#del-info").innerHTML = isRoot(n)
    ? `即将删除整棵树「<b style="color:#ffb0b0">${escapeHtml(n.name)}</b>」：根节点 + ${sub.length - 1} 个后代，共 ${sub.length} 个节点；该树的全局参数与合成序列一并移除。<br><br>此操作不可撤销，请确认。`
    : `即将删除节点「<b style="color:#ffb0b0">${escapeHtml(n.name)}</b>」（插槽 ${n.slot.start.toFixed(1)}–${n.slot.end.toFixed(1)}s）及其后代 ${sub.length - 1} 个（含自身共 ${sub.length} 个节点）。<br><br>此操作不可撤销，请确认。`;
  $("#mask-del").classList.remove("hidden");
  $("#modal-del").classList.remove("hidden");
}
function closeDelModal() {
  delTargetId = null;
  $("#mask-del").classList.add("hidden");
  $("#modal-del").classList.add("hidden");
}
function confirmDelete() {
  const n = getNode(delTargetId);
  if (!n) return closeDelModal();
  api.post("/api/delete", { nodeId: n.id }).then(async (r) => {
    closeDelModal();
    if (!r.ok) return toast("删除失败：" + r.error);
    await syncFromServer();
    toast(`节点「${n.name}」已删除（共 ${r.deleted.length} 个节点）`);
  });
}

/* ─── 全局控制室：通道配置（三栏位·注册表驱动） → 全局参数（仅提示词） ─── */
function renderGlobalRoom() {
  const t = currentTree();
  const gp = t ? t.globalParams : DEFAULT_GP();
  const uni = (t && t.unified) || {};
  const locked = !!uni.ready;
  const ta = $("#gp-prompt");
  ta.value = gp.prompt || "";
  ta.disabled = !t;
  /* 画幅准绳：分辨率/比例保留在全局参数区，默认取视频通道配置（只读） */
  const flfPick = (t && t.picks && t.picks.flf) || {};
  const canonParts = [
    flfPick.resolution ? `分辨率 ${flfPick.resolution}` : "",
    flfPick.aspect ? `比例 ${flfPick.aspect}${flfPick.aspect === "auto" ? "（不约束）" : ""}` : "",
  ].filter(Boolean);
  const canonEl = $("#gp-canon");
  canonEl.textContent = !t
    ? "🎯 画幅准绳：—"
    : canonParts.length
      ? `🎯 画幅准绳（取自视频通道配置）：${canonParts.join(" · ")}`
      : "🎯 画幅准绳：视频通道尚未选择分辨率/比例（帧卡不作比例判定）";
  canonEl.classList.toggle("bad", !!(t && !canonParts.length));
  $("#gr-params .drawer-note").textContent = !t
    ? "当前未选中任何树：先在左侧选中或新建一棵树。"
    : locked
      ? `三栏参数已统一（${uniText(uni.unified)}）：分辨率/比例/帧率由上方通道配置逐栏决定；全局提示词对所有通道生效，可自由编辑。`
      : `作用于「${getNode(state.activeTreeId)?.name || "?"}」这棵树：分辨率/比例/帧率请在上方通道配置中逐栏选择；全局提示词对所有通道生效。`;
  const st = $("#gr-unify-state");
  st.textContent = !t ? "—" : locked ? "✓ 三栏参数已统一" : "三栏参数未统一";
  st.classList.toggle("unify-ok", locked);
  renderChannelConfig();
}

async function savePickBody(body) {
  const r = await api.post("/api/chpick", body);
  if (!r.ok) { toast("通道配置保存失败：" + r.error); return; }
  await syncFromServer();
  if (r.unified && r.unified.ready) {
    toast(`✓ 三通道参数已统一：${uniText(r.unified.unified)}`);
  }
}

function renderChannelConfig() {
  const box = $("#gr-channels");
  const t = currentTree();
  const picks = (t && t.picks) || {};
  const uni = (t && t.unified) || {};
  box.innerHTML = "";
  if (!t) {
    box.innerHTML = `<div class="drawer-note">当前未选中任何树：先在左侧选中或新建一棵树，再配置通道。</div>`;
    $("#chpick-hint").textContent = "先配置通道，参数统一后锁定下方全局参数";
    return;
  }
  for (const kind of KINDS) {
    const pk = picks[kind] || {};
    const ch = channelById(pk.channelId || "");
    const list = channelsOf(kind);
    const card = document.createElement("div");
    card.className = "pick-card";
    card.dataset.kind = kind;
    const badge = !pk.channelId
      ? '<span class="pick-badge off">未选通道</span>'
      : uni.ready ? '<span class="pick-badge ok">已统一</span>' : '<span class="pick-badge warn">待统一</span>';
    const chOpts = ['<option value="">— 选择注册通道 —</option>']
      .concat(list.map((c) => `<option value="${c.id}"${c.id === pk.channelId ? " selected" : ""}>${escapeHtml(c.label)}${c.webappId ? "" : "（未绑定）"}</option>`))
      .join("");
    const showParams = ch
      ? state.params.filter((p) => ((ch[optionKey(p)]) || []).length) // 只渲染该通道真实拥有的参数（图片通道无帧率）
      : state.params.filter((p) => p !== "fps" || kind === "flf");
    const paramSel = showParams.map((p) => {
      const vals = (ch && ch[optionKey(p)]) || [];
      const opts = ['<option value="">—</option>']
        .concat(vals.map((v) => `<option${String(v) === String(pk[p] ?? "") ? " selected" : ""}>${escapeHtml(String(v))}</option>`))
        .join("");
      return `<label class="field">${paramLabel(p)}<select data-p="${p}" ${ch ? "" : "disabled"}>${opts}</select></label>`;
    }).join("");
    card.innerHTML = `
      <div class="pick-head"><span>${CH_LABEL[kind]}</span><span class="ch-kind">${kind.toUpperCase()}</span>${badge}</div>
      <label class="field">注册通道<select data-p="channel">${chOpts}</select></label>
      <div class="pick-params">${paramSel}</div>
      <div class="pick-note">${ch
        ? (ch.webappId ? `已绑定真实通道 · webappId ${ch.webappId}` : "预留通道：可选中与统一参数，但运行会被拒绝")
        : "选择通道后自动带出该通道的默认参数（优先沿用当前全局值）"}</div>`;
    box.appendChild(card);

    card.querySelector('[data-p="channel"]').addEventListener("change", async (e) => {
      const cid = e.target.value;
      if (!cid) return savePickBody({ rootId: state.activeTreeId, kind, channelId: "" });
      const c = channelById(cid);
      const gpNow = t.globalParams || DEFAULT_GP();
      const body = { rootId: state.activeTreeId, kind, channelId: cid };
      for (const p of state.params) {
        const vals = ((c && c[optionKey(p)]) || []).map(String);
        if (!vals.length) continue; // 该通道没有这个参数（如图片通道无帧率）
        body[p] = vals.includes(String(gpNow[p])) ? String(gpNow[p]) : (vals[0] ?? "");
      }
      await savePickBody(body);
    });
    card.querySelectorAll('select[data-p]:not([data-p="channel"])').forEach((el) =>
      el.addEventListener("change", () => {
        const cid = card.querySelector('[data-p="channel"]').value;
        if (!cid) return;
        const body = { rootId: state.activeTreeId, kind, channelId: cid };
        card.querySelectorAll("select[data-p]").forEach((s) => {
          if (s.dataset.p !== "channel") body[s.dataset.p] = s.value;
        });
        savePickBody(body);
      })
    );
  }
  $("#chpick-hint").textContent = uni.ready
    ? `✓ 三通道参数已统一：${uniText(uni.unified)}`
    : (uni.missing && uni.missing.length)
      ? `待完成：还没选 ${uni.missing.map((k) => CH_LABEL[k]).join("、")}`
      : "三栏共有参数不一致：把分辨率/比例调成同一组值后即视为统一（帧率只由首尾帧栏决定）";
}

function saveGlobalParams() {
  const t = currentTree();
  if (!t) return;
  // 全局参数只剩提示词（分辨率/比例/帧率在三栏通道配置内）
  const body = { rootId: state.activeTreeId, prompt: $("#gp-prompt").value };
  api.post("/api/gp", body).then((r) => {
    if (!r.ok) return toast("保存失败：" + r.error);
    if (r.globalParams) t.globalParams = r.globalParams;
    if (r.unified) t.unified = r.unified;
    const st = $("#gr-save-state");
    st.textContent = `✓ 已保存到「${getNode(state.activeTreeId)?.name || ""}」（后端）`;
    clearTimeout(st._tid);
    st._tid = setTimeout(() => (st.textContent = ""), 1800);
    if (state.currentView === "node") renderNodePage();
    else renderGlobalRoom();
  });
}

/* ─── 事件绑定 ─── */
function bind() {
  $("#btn-add-root").addEventListener("click", openRootModal);
  $("#btn-confirm-root").addEventListener("click", confirmRoot);
  $("#btn-cancel-root").addEventListener("click", closeRootModal);
  $("#btn-close-root").addEventListener("click", closeRootModal);
  $("#mask-root").addEventListener("click", closeRootModal);
  $("#root-name").addEventListener("keydown", (e) => { if (e.key === "Enter") confirmRoot(); });

  $("#btn-del-node").addEventListener("click", () => requestDelete(state.selectedId));
  $("#btn-node-del").addEventListener("click", () => requestDelete(state.selectedId));
  $("#btn-confirm-del").addEventListener("click", confirmDelete);
  $("#btn-cancel-del").addEventListener("click", closeDelModal);
  $("#btn-close-del").addEventListener("click", closeDelModal);
  $("#mask-del").addEventListener("click", closeDelModal);
  $("#btn-add-child").addEventListener("click", () => { const n = getNode(state.selectedId); if (n) openAddModal(n); });
  $("#btn-open-node").addEventListener("click", () => { if (state.selectedId) openNodePage(state.selectedId); });
  $("#btn-back").addEventListener("click", backToGlobal);
  $$("#node-tabs .tab").forEach((b) => b.addEventListener("click", () => { state.nodeTab = b.dataset.tab; renderNodePage(); }));

  $("#btn-compose-play").addEventListener("click", toggleComposePlay);
  $("#btn-node-play").addEventListener("click", toggleNodePlay);

  // 合成导出：根序列拼接 + 子插槽替换 → final.mp4（真实 ffmpeg）
  $("#btn-compose").addEventListener("click", async () => {
    const btn = $("#btn-compose");
    btn.disabled = true;
    $("#compose-result").textContent = "合成中…";
    let r;
    try { r = await api.post("/api/compose", {}); }
    catch (e) { btn.disabled = false; $("#compose-result").textContent = ""; return toast("合成失败：" + e.message); }
    btn.disabled = false;
    if (!r.ok) { $("#compose-result").textContent = "失败"; return toast("合成失败：" + r.error); }
    await syncFromServer(false); // 取回服务端权威 final（mtime/treeId/seams）
    applyFinalState();
    const v = $("#final-video");
    v.play().catch(() => {}); // 自动预览成片（浏览器拦截则手动 ▶）
    $("#compose-result").textContent = `✓ ${r.file} · ${r.seams && r.seams.length ? `根序列 + ${r.seams.length} 处插槽融合` : "纯根序列"}`;
    if (r.seams && r.seams.length) {
      try {
        const sc = await api.post("/api/seamcheck", { file: r.file, times: r.seams.flatMap((s) => [s.seamIn, s.seamOut]) });
        if (sc.ok && sc.diag.seams && sc.diag.seams.length) {
          const mx = Math.max(...sc.diag.seams.map((s) => s.max));
          $("#compose-result").textContent += ` · 接缝maxΔ=${mx}（全树均值 ${sc.diag.mean}，${sc.diag.seams.length} 处）`;
        }
      } catch (e) { /* 接缝诊断失败不影响成片 */ }
    }
  });

  // 成片播放器：与 track / 时间码 / ▶ 按钮双向同步
  const fv = $("#final-video");
  fv.addEventListener("timeupdate", () => {
    const total = totalDuration() || fv.duration || 0;
    if (!total) return;
    $("#compose-progress").style.width = `${Math.min(100, (fv.currentTime / total) * 100)}%`;
    $("#compose-time").textContent = `${fv.currentTime.toFixed(1)} / ${total.toFixed(1)}s`;
    $("#compose-now").textContent = `成片 · ${fv.currentTime.toFixed(2)}s / ${total.toFixed(1)}s（真视频）`;
  });
  fv.addEventListener("play", () => { $("#btn-compose-play").textContent = "⏸"; });
  fv.addEventListener("pause", () => { $("#btn-compose-play").textContent = "▶"; });
  fv.addEventListener("ended", () => { $("#compose-progress").style.width = "100%"; $("#btn-compose-play").textContent = "▶"; });
  // 进度条点击定位（成片→seek 视频；预演→跳帧）
  $("#compose-track").addEventListener("click", (e) => {
    const box = $("#compose-track").getBoundingClientRect();
    const ratio = Math.min(1, Math.max(0, (e.clientX - box.left) / box.width));
    const f = treeFinal();
    if (f) {
      const v = $("#final-video");
      if (isFinite(v.duration)) {
        v.currentTime = ratio * v.duration;
        // 同步刷新文案/进度（不等 timeupdate，消除点击后 ~300ms 滞后）
        $("#compose-time").textContent = `${(ratio * v.duration).toFixed(1)} / ${v.duration.toFixed(1)}s`;
        $("#compose-progress").style.width = `${ratio * 100}%`;
      }
    }
    else { state.play.compose.t = ratio * totalDuration(); drawComposeFrame(); }
  });

  // 单节点真段播放器：同步按钮/进度/时间码，支持点轨道 seek
  const nv = $("#node-video");
  nv.addEventListener("timeupdate", () => {
    const n = getNode(state.selectedId);
    const d = isFinite(nv.duration) && nv.duration > 0 ? nv.duration : (n ? n.duration : 0);
    if (!d) return;
    $("#node-progress").style.width = `${Math.min(100, (nv.currentTime / d) * 100)}%`;
    $("#node-time").textContent = `${nv.currentTime.toFixed(1)} / ${d.toFixed(1)}s`;
  });
  nv.addEventListener("play", () => { $("#btn-node-play").textContent = "⏸"; });
  nv.addEventListener("loadedmetadata", () => { // 初始时间码用视频真实时长（多段 concat 常略长于标称）
    const n = getNode(state.selectedId);
    const d = isFinite(nv.duration) && nv.duration > 0 ? nv.duration : (n ? n.duration : 0);
    if (d && nv.paused) $("#node-time").textContent = `${nv.currentTime.toFixed(1)} / ${d.toFixed(1)}s`;
  });
  nv.addEventListener("pause", () => { $("#btn-node-play").textContent = "▶"; });
  nv.addEventListener("ended", () => { $("#btn-node-play").textContent = "▶"; });
  $("#node-track").addEventListener("click", (e) => {
    const n = getNode(state.selectedId);
    if (!n) return;
    const box = $("#node-track").getBoundingClientRect();
    const ratio = Math.min(1, Math.max(0, (e.clientX - box.left) / box.width));
    if ((n.clips || []).length) {
      const v = $("#node-video");
      if (isFinite(v.duration)) {
        v.currentTime = ratio * v.duration;
        // 同步刷新文案/进度（不等 timeupdate，消除点击后 ~300ms 滞后）
        $("#node-time").textContent = `${(ratio * v.duration).toFixed(1)} / ${v.duration.toFixed(1)}s`;
        $("#node-progress").style.width = `${ratio * 100}%`;
      }
    }
    else { state.play.node.t = ratio * n.duration; drawNodeFrame(); }
  });

  // 紧急停止：后端拒绝一切新任务（硬闸）
  $("#btn-stop").addEventListener("click", async () => {
    const r = await api.post("/api/stop", { on: !LIVE.stop });
    if (!r.ok) return toast("操作失败：" + r.error);
    LIVE.stop = r.stop;
    renderLive();
    toast(r.stop ? "已紧急停止：后端拒绝一切新任务" : "已恢复运行");
  });

  // 全局控制室：全局提示词修改即保存（当前树）
  $("#gp-prompt").addEventListener("change", saveGlobalParams);

  $("#slot-start").addEventListener("input", updateSlotPreview);
  $("#slot-end").addEventListener("input", updateSlotPreview);
  $("#btn-confirm-add").addEventListener("click", confirmAdd);
  $("#btn-cancel-add").addEventListener("click", closeAddModal);
  $("#btn-close-add").addEventListener("click", closeAddModal);
  $("#mask-add").addEventListener("click", closeAddModal);

  window.addEventListener("resize", () => { if (state.currentView === "global") layoutTree(); });
}

/* ─── 启动：演示数据 ─── */
function seedDemo() {
  const root = makeNode({ name: "写字循环 · 根", duration: 10, channel: "t2i" });
  const c1 = makeNode({ name: "托腮发呆", parentId: root.id, slot: { start: 3, end: 6 }, duration: 3, channel: "flf" });
  c1.firstSrc = "父插槽 3-6s 首帧（必须遵守）";
  c1.lastSrc = "父插槽 3-6s 尾帧（必须遵守）";
  const c2 = makeNode({ name: "望向窗外", parentId: c1.id, slot: { start: 1, end: 2 }, duration: 1, channel: "flf" });
  c2.firstSrc = "父插槽 1-2s 首帧（必须遵守）";
  c2.lastSrc = "父插槽 1-2s 尾帧（必须遵守）";
  setSelected(root.id);
}
bind();
syncFromServer().then(() => {
  layoutTree(); renderComposeTrack(); drawComposeFrame(); updateTreeActions();
});
