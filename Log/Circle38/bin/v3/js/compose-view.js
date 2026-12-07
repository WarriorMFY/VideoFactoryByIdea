/* compose-view —— 合成播放口：DFS 预演 + 成片播放 + 合成导出（多子/多级递归） */
"use strict";

import { $, state, api, toast, getNode, childrenOf, nodeColor, treeFinal, bus, syncFromServer } from "./core.js";
import { drawScene } from "./scene.js";

/* DFS 展开：节点有子节点 → 子序列按插槽覆盖；否则整段播放（递归） */
export function flatten(node) {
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

export function composeSegments() {
  const root = getNode(state.activeTreeId);
  return root ? flatten(root) : [];
}

export function totalDuration() {
  return composeSegments().reduce((s, x) => s + (x.t1 - x.t0), 0);
}

function resetComposePlay() {
  const P = state.play.compose;
  P.playing = false;
  cancelAnimationFrame(P.raf);
  P.t = 0;
  const b = $("#btn-compose-play");
  if (b) b.textContent = "▶";
}

export function renderCompose() {
  const root = getNode(state.activeTreeId);
  const nameEl = $("#compose-tree-name");
  if (nameEl) nameEl.textContent = root ? `整树 DFS · ${root.name} · ${root.duration.toFixed(1)}s` : "未选择树";
  const segs = composeSegments();
  const total = totalDuration();
  const box = $("#compose-segments");
  if (!box) return;
  box.innerHTML = "";
  let acc = 0;
  for (const s of segs) {
    const d = s.t1 - s.t0;
    const chip = document.createElement("div");
    chip.className = "seg-chip";
    chip.style.flex = String(d);
    chip.style.background = nodeColor(s.node) + "55";
    chip.title = `${s.node.name} · 成片 ${acc.toFixed(1)}–${(acc + d).toFixed(1)}s（序列内 ${s.t0.toFixed(1)}–${s.t1.toFixed(1)}s）`;
    acc += d;
    box.appendChild(chip);
  }
  const btn = $("#btn-compose");
  // 树内无任何真机成片时禁用（预演可看，合成无意义）
  const anyClips = root && state.nodes.some((x) => x.rootId === root.id && (x.clips || []).length);
  if (btn) {
    btn.disabled = !root || state.composeBusy || !anyClips;
    btn.title = !root ? "先选中一棵树" : (!anyClips ? "树内尚无成片：先跑首尾帧视频通道" : "DFS 递归合成当前树 → output/final.mp4");
  }
  if (!treeFinal() && $("#compose-time")) {
    $("#compose-time").textContent = `${state.play.compose.t.toFixed(1)} / ${total.toFixed(1)}s`;
  }
  const legend = $("#compose-legend");
  if (legend) {
    legend.textContent = `段条颜色 = 节点（共 ${segs.length} 段 · 成片 ${total.toFixed(1)}s）· 子序列按插槽覆盖父序列 · ▶ 有成片播成片，未合成播预演`;
  }
}

function drawComposeFrame() {
  const c = $("#compose-canvas");
  if (!c) return;
  const ctx = c.getContext("2d");
  const segs = composeSegments();
  if (!segs.length) {
    ctx.fillStyle = "#000";
    ctx.fillRect(0, 0, c.width, c.height);
    $("#compose-now").textContent = "—";
    return;
  }
  const t = state.play.compose.t;
  let acc = 0, hit = null;
  for (const s of segs) {
    const d = s.t1 - s.t0;
    if (t <= acc + d || s === segs[segs.length - 1]) { hit = { seg: s, local: s.t0 + Math.min(t - acc, d) }; break; }
    acc += d;
  }
  if (!hit) return;
  drawScene(ctx, c.width, c.height, hit.seg.node, hit.local);
  $("#compose-now").textContent = `预演（非成片） · ${hit.seg.node.name} — 序列内 ${hit.local.toFixed(2)}s` +
    (hit.seg.node.slot ? `（插槽 ${hit.seg.node.slot.start}–${hit.seg.node.slot.end}s）` : "");
  const total = totalDuration();
  $("#compose-progress").style.width = `${total ? (t / total) * 100 : 0}%`;
  $("#compose-time").textContent = `${t.toFixed(1)} / ${total.toFixed(1)}s`;
}

export function applyFinalState() {
  const v = $("#final-video"), c = $("#compose-canvas");
  if (!v || !c) return;
  const f = treeFinal();
  const P = state.play.compose;
  if (!f) {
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
  if (v.dataset.mtime !== String(f.mtime)) {
    v.dataset.mtime = String(f.mtime);
    v.src = "/data/" + f.file + "?v=" + f.mtime;
    v.load();
  }
  c.classList.add("hidden");
  v.classList.remove("hidden");
  P.playing = false;
  cancelAnimationFrame(P.raf);
  $("#btn-compose-play").textContent = v.paused ? "▶" : "⏸";
  const n = (f.seams || []).length;
  $("#compose-now").textContent = `成片 · ${v.currentTime.toFixed(2)}s（真视频）`;
 $("#compose-result").textContent = `✓ ${f.file} · ${n ? `DFS 合成 ${n} 处插槽融合` : "纯根序列"} · ${f.nodes ? f.nodes + " 节点" : ""}${f.audio ? " · 含音轨" : " · 无音轨"}${f.mode === "direct" ? " · 直通复制" : ""}${f.created ? " · " + f.created : ""}`;
}

export function toggleComposePlay() {
  const f = treeFinal();
  if (f) {
    const v = $("#final-video");
    if (v.paused) v.play().catch(() => toast("浏览器拦截自动播放：再点一次 ▶"));
    else v.pause();
    return;
  }
  const P = state.play.compose;
  if (P.playing) {
    P.playing = false;
    cancelAnimationFrame(P.raf);
    $("#btn-compose-play").textContent = "▶";
    return;
  }
  const total = totalDuration();
  if (!total) return toast("当前树为空：先选中一棵树并建根节点");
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

async function composeNow() {
  const btn = $("#btn-compose");
  const rootId = state.activeTreeId;
  if (!rootId) return toast("先选中一棵树");
  btn.disabled = true;
  $("#compose-result").textContent = "DFS 递归合成中…";
  let r;
  try { r = await api.post("/api/compose", { rootId }); }
  catch (e) { btn.disabled = false; $("#compose-result").textContent = ""; return toast("合成失败：" + e.message); }
  if (!r.ok) { btn.disabled = false; $("#compose-result").textContent = "失败"; return toast("合成失败：" + r.error); }
  btn.disabled = false;  // 成功后恢复：syncFromServer(false) 不触发 render，避免按钮永久置灰
  await syncFromServer(false);
  applyFinalState();
  $("#final-video").play().catch(() => {});
  const seams = r.seams || [];
  $("#compose-result").textContent = `✓ ${r.file} · ${seams.length ? `DFS 合成 ${seams.length} 处插槽融合` : "纯根序列"}${r.audio ? " · 含音轨" : " · 无音轨"}${r.mode === "direct" ? " · 直通复制" : ""}`;
  if (seams.length) {
    try {
      const times = seams.flatMap((s) => [s.absIn ?? s.seamIn, s.absOut ?? s.seamOut]).slice(0, 40);
      const sc = await api.post("/api/seamcheck", { file: r.file, times });
      if (sc.ok && sc.diag.seams && sc.diag.seams.length) {
        const mx = Math.max(...sc.diag.seams.map((s) => s.max));
        $("#compose-result").textContent += ` · 接缝maxΔ=${mx}（全片均值 ${sc.diag.mean}，${sc.diag.seams.length} 处）`;
      }
    } catch (e) { /* 诊断失败不影响成片 */ }
  }
}

export function initComposeView() {
  $("#btn-compose-play")?.addEventListener("click", toggleComposePlay);
  $("#btn-compose")?.addEventListener("click", composeNow);

  const fv = $("#final-video");
  if (fv) {
    fv.addEventListener("timeupdate", () => {
      if (fv.classList.contains("hidden")) return;  // 隐藏态（预演/空树）时 load() 触发的 timeupdate 不得覆盖预演文案
      const total = totalDuration() || fv.duration || 0;
      if (!total) return;
      $("#compose-progress").style.width = `${Math.min(100, (fv.currentTime / total) * 100)}%`;
      $("#compose-time").textContent = `${fv.currentTime.toFixed(1)} / ${total.toFixed(1)}s`;
      $("#compose-now").textContent = `成片 · ${fv.currentTime.toFixed(2)}s / ${total.toFixed(1)}s（真视频）`;
    });
    fv.addEventListener("play", () => { if (!fv.classList.contains("hidden")) $("#btn-compose-play").textContent = "⏸"; });
    fv.addEventListener("pause", () => { if (!fv.classList.contains("hidden")) $("#btn-compose-play").textContent = "▶"; });
    fv.addEventListener("ended", () => {
      $("#compose-progress").style.width = "100%";
      $("#btn-compose-play").textContent = "▶";
    });
  }

  $("#compose-track")?.addEventListener("click", (e) => {
    const box = $("#compose-track").getBoundingClientRect();
    const ratio = Math.min(1, Math.max(0, (e.clientX - box.left) / box.width));
    const f = treeFinal();
    if (f) {
      const v = $("#final-video");
      if (isFinite(v.duration)) {
        v.currentTime = ratio * v.duration;
        $("#compose-time").textContent = `${(ratio * v.duration).toFixed(1)} / ${v.duration.toFixed(1)}s`;
        $("#compose-progress").style.width = `${ratio * 100}%`;
      }
    } else {
      state.play.compose.t = ratio * totalDuration();
      drawComposeFrame();
    }
  });

  bus.addEventListener("select", resetComposePlay);
}
