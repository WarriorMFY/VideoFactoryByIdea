/* ═══════ 树型结构工艺法 · 原型逻辑 ═══════ */
"use strict";

/* ─── 全局状态 ─── */
function DEFAULT_GP() {
  return {
    resolution: "1056×592",
    aspect: "16:9",
    fps: "30",
    prompt: "固定镜头，固定机位，三脚架锁死，机位高度与构图全程不变，无推拉、无摇移、无旋转、无变焦、无镜头震动。",
  };
}
const state = {
  trees: {},          // rootId -> { globalParams }：每棵树独立的全局参数
  activeTreeId: null, // 跟随当前选中节点所在树
  channelConfig: {
    t2i: ["t2i-probe", "SDXL 基础版", "Qwen-Image"],
    i2i: ["H3 Image edit", "Flux 3 Kontext", "Flux 3"],
    flf: ["H3 FL2VA", "Wan VACE", "LTX 首尾帧"],
  },
  nodes: [],
  selectedId: null,
  currentView: "global",
  nodeTab: "frames",
  selectedFrameT: null,
  play: { compose: { playing: false, t: 0, raf: 0 }, node: { playing: false, t: 0, raf: 0 } },
};
function currentTree() { return state.activeTreeId ? state.trees[state.activeTreeId] : null; }
let idSeq = 1;
const COLOR_POOL = ["#6aa6ff", "#e5b55c", "#46c98b", "#c98be0", "#e58a6c", "#5fd0d0"];

/* ─── 基础 ─── */
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const getNode = (id) => state.nodes.find((n) => n.id === id);
const childrenOf = (id) => state.nodes.filter((n) => n.parentId === id);
const isRoot = (n) => !n.parentId;
const nodeColor = (n) => COLOR_POOL[(n.seed || 0) % COLOR_POOL.length];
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
      <img src="${frameAt(n, n.keyframeT).url}" alt="">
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
  $("#btn-compose-play").textContent = "▶";
  layoutTree();
  renderComposeTrack();
  renderGlobalRoom();
  drawComposeFrame();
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
  $("#compose-time").textContent = `0.0 / ${total.toFixed(1)}s`;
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
  $("#compose-now").textContent = `${hit.seg.node.name} — 序列内 ${hit.local.toFixed(2)}s${hit.seg.node.slot ? `（子序列，插槽 ${hit.seg.node.slot.start}–${hit.seg.node.slot.end}s）` : ""}`;
  const total = totalDuration();
  $("#compose-progress").style.width = `${(state.play.compose.t / total) * 100}%`;
  $("#compose-time").textContent = `${state.play.compose.t.toFixed(1)} / ${total.toFixed(1)}s`;
}
function toggleComposePlay() {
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
  layoutTree(); renderComposeTrack(); drawComposeFrame(); updateTreeActions();
}
function renderNodePage() {
  const n = getNode(state.selectedId);
  if (!n) return backToGlobal();
  const gp = state.trees[n.rootId]?.globalParams || DEFAULT_GP();
  $("#node-title-thumb").src = frameAt(n, n.keyframeT).url;
  $("#node-title").textContent = n.name;
  $("#node-sub").textContent = isRoot(n) ? "根节点 · 文生图 + 首尾帧视频" : `子节点 · 父：${getNode(n.parentId)?.name || "?"} · 图生图 + 首尾帧视频`;
  $("#node-meta").innerHTML = `时长 ${n.duration.toFixed(1)}s ｜ 帧率 ${gp.fps}fps ｜ ${gp.resolution}<br>${
    n.slot ? `插槽 ${n.slot.start}–${n.slot.end}s（父序列内）` : "根序列（无插槽）"}
    ${n.generatedVideo ? " ｜ ✅ 首尾帧通道已产出" : ""}`;
  $$("#node-tabs .tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === state.nodeTab));
  ["frames", "video", "channels"].forEach((k) => $("#tab-" + k).classList.toggle("hidden", k !== state.nodeTab));
  if (state.nodeTab === "frames") renderFramesTab(n);
  if (state.nodeTab === "video") renderVideoTab(n);
  if (state.nodeTab === "channels") renderChannelsTab(n);
}
function renderFramesTab(n) {
  $("#img-keyframe").src = frameAt(n, n.keyframeT).url;
  $("#img-first").src = frameAt(n, n.firstT).url;
  $("#img-last").src = frameAt(n, n.lastT).url;
  $("#src-first").textContent = n.firstSrc || "";
  $("#src-last").textContent = n.lastSrc || "";
  const box = $("#material-frames");
  box.innerHTML = "";
  for (const f of n.frames) {
    const d = document.createElement("div");
    d.className = "mframe" + (state.selectedFrameT === f.t ? " selected" : "");
    const flags = [];
    if (f.t === +n.keyframeT.toFixed(2)) flags.push("关键帧");
    if (f.t === +n.firstT.toFixed(2)) flags.push("首帧");
    if (f.t === +n.lastT.toFixed(2)) flags.push("尾帧");
    d.innerHTML = `<img src="${f.url}" alt=""><div class="mf-time">${f.t.toFixed(1)}s</div>${flags.length ? `<div class="mf-flag">${flags.join("/")}</div>` : ""}`;
    d.addEventListener("click", () => { state.selectedFrameT = f.t; renderFramesTab(n); });
    box.appendChild(d);
  }
  const hasSel = state.selectedFrameT !== null;
  $("#btn-set-keyframe").disabled = !hasSel;
  $("#btn-set-first").disabled = !hasSel;
  $("#btn-set-last").disabled = !hasSel;
}

/* 单节点播放器 */
function renderVideoTab(n) {
  state.play.node.t = 0;
  $("#node-time").textContent = `0.0 / ${n.duration.toFixed(1)}s`;
  $("#node-slot-info").innerHTML = n.slot
    ? `本序列为父序列的插槽展开：父序列 ${n.slot.start}–${n.slot.end}s 区间 → 本节点 ${n.duration.toFixed(1)}s 序列<br>子片段规则：与同级插槽不交叉，可完全覆盖父序列；首帧/尾帧来源已绑定父插槽。`
    : `根序列：可由「文生图 → 首尾帧视频」通道产出；子节点插槽将覆盖本序列对应区段。`;
  drawNodeFrame();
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

/* 通道 tab：三类固定通道全部展示，按节点身份标记可用性 */
function channelsFor(n) {
  return ["t2i", "i2i", "flf"].map((k) => {
    const allowed = k === "flf" ? true : isRoot(n) ? k === "t2i" : k === "i2i";
    const denyReason =
      k === "t2i"
        ? "仅根节点可用：非根节点走「图生图」通道（需求稿约束）"
        : k === "i2i"
        ? "仅非根节点可用：根节点走「文生图」通道（需求稿约束）"
        : "";
    return { kind: k, label: CH_LABEL[k], allowed, denyReason };
  });
}
const CH_LABEL = { t2i: "文生图", i2i: "图生图", flf: "首尾帧视频" };
function renderChannelsTab(n) {
  const box = $("#channel-cards");
  box.innerHTML = "";
  for (const ch of channelsFor(n)) {
    const services = state.channelConfig[ch.kind];
    const card = document.createElement("div");
    card.className = "ch-card" + (ch.allowed ? "" : " disabled");
    const gp = state.trees[n.rootId]?.globalParams || DEFAULT_GP();
    const params =
      ch.kind === "flf"
        ? `<div class="gpin">🖼 首帧：${frameLabel(n, n.firstT)} ｜ 尾帧：${frameLabel(n, n.lastT)}</div>
           <label class="field">时长（秒）<input type="number" value="${n.duration.toFixed(1)}" step="0.1" data-p="dur"></label>
           <label class="field">生成提示词<textarea rows="2" data-p="prompt">${gp.prompt}</textarea></label>`
        : ch.kind === "i2i"
        ? `<div class="gpin">🖼 参考图：父节点关键帧（${getNode(n.parentId)?.name || "-"}）</div>
           <label class="field">变化描述<textarea rows="2" data-p="prompt">人物姿态：…（只写姿态）</textarea></label>`
        : `<label class="field">画面提示词<textarea rows="2" data-p="prompt">${gp.prompt}</textarea></label>
           <label class="field">抽卡数<input type="number" value="4" min="1" max="8" data-p="n"></label>`;
    card.innerHTML = `
      <div class="ch-name">${ch.label}<span style="display:flex;gap:6px;align-items:center">${ch.allowed ? "" : '<span class="ch-deny">本节点不可用</span>'}<span class="ch-kind">${ch.kind.toUpperCase()}</span></span></div>
      <div class="ch-kind" style="border:none;padding-left:0;margin-top:4px">默认服务：${services[0]}</div>
      ${ch.allowed ? "" : `<div class="ch-block">🚫 ${ch.denyReason}</div>`}
      <div class="ch-params">
        <div class="gpin">⚙ 全局参数自动带入：${gp.resolution} · ${gp.aspect} · ${gp.fps}fps · 全局提示词共 ${gp.prompt.length} 字</div>
        ${params}
      </div>
      <div class="ch-run">
        <button class="btn primary" data-run="${ch.kind}" ${ch.allowed ? "" : "disabled"}>运行生成</button>
        <div class="ch-progress"><div></div></div>
      </div>`;
    card.querySelector("[data-run]").addEventListener("click", (e) => runChannel(n, ch.kind, card, e.target));
    box.appendChild(card);
  }
}
function frameLabel(n, t) {
  const f = frameAt(n, t);
  return `${f.t.toFixed(1)}s 帧`;
}
function runChannel(n, kind, card, btn) {
  btn.disabled = true;
  const bar = card.querySelector(".ch-progress > div");
  let p = 0;
  const timer = setInterval(() => {
    p = Math.min(100, p + 7 + Math.random() * 10);
    bar.style.width = p + "%";
    if (p >= 100) {
      clearInterval(timer);
      btn.disabled = false;
      bar.style.width = "0%";
      // 模拟产出：t2i/i2i → 刷新关键帧画面；flf → 标记视频已产出
      if (kind === "t2i" || kind === "i2i") {
        n.seed = (n.seed + 17) % 360;
        refreshFrames(n);
        n.keyframeT = +(n.duration / 2).toFixed(2);
        renderNodePage();
        layoutTree();
        toast(`${CH_LABEL[kind]}完成：关键帧与素材帧已更新（原型模拟）`);
      } else {
        n.generatedVideo = true;
        renderNodePage();
        toast("首尾帧视频通道完成：本节点视频序列已产出（原型模拟）");
      }
    }
  }, 120);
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
  for (const k of ["flf", "i2i"]) for (const s of state.channelConfig[k]) {
    const o = document.createElement("option");
    o.value = k + "|" + s;
    o.textContent = `${CH_LABEL[k]} · ${s}`;
    sel.appendChild(o);
  }
  updateSlotPreview();
}
function slotValidation() {
  const s = parseFloat($("#slot-start").value), e = parseFloat($("#slot-end").value);
  if (isNaN(s) || isNaN(e)) return { ok: false, msg: "请输入起止时间" };
  if (s < 0 || e > addParent.duration + 1e-6) return { ok: false, msg: `范围须在 0–${addParent.duration.toFixed(1)}s 内` };
  if (e - s < 0.5) return { ok: false, msg: "插槽至少 0.5s" };
  for (const k of childrenOf(addParent.id)) {
    if (s < k.slot.end - 1e-6 && e > k.slot.start + 1e-6)
      return { ok: false, msg: `与已有插槽 ${k.slot.start}–${k.slot.end}s 交叉（同级插槽不能交叉，可完全覆盖）` };
  }
  return { ok: true, msg: `有效插槽 ${(e - s).toFixed(1)}s · 该片段首尾帧将成为子节点首尾帧（必须遵守）`, s, e };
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
  const ch = $("#add-channel").value.split("|");
  const child = makeNode({
    name, parentId: addParent.id,
    slot: { start: +v.s.toFixed(1), end: +v.e.toFixed(1) },
    duration: +(v.e - v.s).toFixed(1),
    channel: ch[0],
  });
  child.firstSrc = `父插槽 ${v.s}-${v.e}s 首帧（必须遵守）`;
  child.lastSrc = `父插槽 ${v.s}-${v.e}s 尾帧（必须遵守）`;
  closeAddModal();
  setSelected(child.id);
  toast(`已创建子节点「${name}」（插槽 ${v.s}–${v.e}s，${CH_LABEL[ch[0]]} 通道就绪）`);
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
  const name = $("#root-name").value.trim() || `未命名根 ${Object.keys(state.trees).length + 1}`;
  const n = makeNode({ name, duration: 10, channel: "t2i" });
  closeRootModal();
  setSelected(n.id);
  toast(`根节点「${name}」已建立：新一棵树（独立全局参数），可用通道 = 文生图 + 首尾帧视频`);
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
    : `即将删除节点「<b style="color:#ffb0b0">${escapeHtml(n.name)}</b>」（插槽 ${n.slot.start}–${n.slot.end}s）及其全部后代，共 ${sub.length} 个节点。<br><br>此操作不可撤销，请确认。`;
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
  const sub = collectSubtree(delTargetId);
  const ids = new Set(sub.map((x) => x.id));
  const delTreeId = n.rootId;
  const wasRootDel = isRoot(n);
  state.nodes = state.nodes.filter((x) => !ids.has(x.id));
  if (wasRootDel) delete state.trees[delTreeId];
  closeDelModal();
  // 选中态修正：删的是当前选中 → 同树还活着退到根，整树没了退到第一棵树的根
  let nextSel = state.selectedId;
  if (ids.has(nextSel)) {
    nextSel = getNode(delTreeId) ? delTreeId : (state.nodes.find(isRoot)?.id ?? null);
  }
  setSelected(nextSel);
  toast(wasRootDel ? `整棵树「${n.name}」已删除（共 ${sub.length} 个节点）` : `节点「${n.name}」已删除（含 ${sub.length - 1} 个后代）`);
}

/* ─── 全局控制室：全局参数（按树） + 通道配置 ─── */
function renderGlobalRoom() {
  const t = currentTree();
  const gp = t ? t.globalParams : DEFAULT_GP();
  $("#gp-resolution").value = gp.resolution;
  $("#gp-aspect").value = gp.aspect;
  $("#gp-fps").value = gp.fps;
  $("#gp-prompt").value = gp.prompt;
  $$("#gr-params input, #gr-params select, #gr-params textarea").forEach((el) => (el.disabled = !t));
  $("#gr-params .drawer-note").textContent = t
    ? `作用于「${getNode(state.activeTreeId)?.name || "?"}」这棵树：自动带入所有通道参数面板，修改即保存。`
    : "当前未选中任何树：先在左侧选中或新建一棵树。";
}
function saveGlobalParams() {
  const t = currentTree();
  if (!t) return;
  t.globalParams = {
    resolution: $("#gp-resolution").value,
    aspect: $("#gp-aspect").value,
    fps: $("#gp-fps").value,
    prompt: $("#gp-prompt").value,
  };
  const st = $("#gr-save-state");
  st.textContent = `✓ 已保存到「${getNode(state.activeTreeId)?.name || ""}」`;
  clearTimeout(st._tid);
  st._tid = setTimeout(() => (st.textContent = ""), 1800);
  if (state.currentView === "node") renderNodePage();
}
function renderChannelConfig() {
  const box = $("#gr-channels");
  box.innerHTML = "";
  for (const k of ["t2i", "i2i", "flf"]) {
    const card = document.createElement("div");
    card.className = "rule-card";
    card.innerHTML = `<div class="rule-name">${CH_LABEL[k]}（${k.toUpperCase()}）</div>
      <div class="chips">${state.channelConfig[k].map((s, i) => `<span class="chip" ${i === 0 ? 'style="color:#46c98b;border-color:#2f6a4e"' : ""}>${s}${i === 0 ? " · 默认" : ""}</span>`).join("")}</div>`;
    box.appendChild(card);
  }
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

  $("#btn-set-keyframe").addEventListener("click", () => {
    const n = getNode(state.selectedId);
    n.keyframeT = state.selectedFrameT;
    renderNodePage(); layoutTree();
    toast(`关键帧已设为 ${n.keyframeT.toFixed(1)}s 帧（节点图标同步更新）`);
  });
  $("#btn-set-first").addEventListener("click", () => {
    const n = getNode(state.selectedId);
    n.firstT = state.selectedFrameT; n.firstSrc = "素材帧指定";
    renderNodePage(); toast("首帧已更新为素材帧");
  });
  $("#btn-set-last").addEventListener("click", () => {
    const n = getNode(state.selectedId);
    n.lastT = state.selectedFrameT; n.lastSrc = "素材帧指定";
    renderNodePage(); toast("尾帧已更新为素材帧");
  });

  $("#btn-compose-play").addEventListener("click", toggleComposePlay);
  $("#btn-node-play").addEventListener("click", toggleNodePlay);

  // 全局控制室：参数修改即保存（当前树）
  ["#gp-resolution", "#gp-aspect", "#gp-fps", "#gp-prompt"].forEach((s) =>
    $(s).addEventListener("change", saveGlobalParams)
  );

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
seedDemo();
renderChannelConfig();
layoutTree();
renderComposeTrack();
drawComposeFrame();
updateTreeActions();
