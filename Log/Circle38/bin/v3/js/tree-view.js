/* tree-view —— 全局树结构图：根在左、向右分层；节点图标 = 关键帧 */
"use strict";

import { $, state, getNode, childrenOf, isRoot, escapeHtml, select, openNodePage } from "./core.js";

const NODE_W = 148, NODE_H = 136, COL_GAP = 214, ROW_GAP = 90, PAD = 24;

export function layoutTree() {
  const wrap = $("#tree-wrap"), nodesBox = $("#tree-nodes"), svg = $("#tree-edges");
  if (!wrap || !nodesBox || !svg) return;
  $("#tree-empty")?.classList.toggle("hidden", state.nodes.length > 0);

  const pos = {};
  let rowY = 0;
  const place = (n, depth) => {
    const kids = childrenOf(n.id);
    let y;
    if (!kids.length) {
      y = rowY;
      rowY += NODE_H + ROW_GAP;
    } else {
      const ys = kids.map((k) => place(k, depth + 1));
      y = (Math.min(...ys) + Math.max(...ys)) / 2;
    }
    pos[n.id] = { x: PAD + depth * COL_GAP, y };
    return y;
  };
  state.nodes.filter(isRoot).forEach((r) => place(r, 0));

  nodesBox.innerHTML = "";
  let maxX = 0;
  for (const n of state.nodes) maxX = Math.max(maxX, pos[n.id]?.x || 0);
  const contentW = Math.max(maxX + NODE_W + PAD, wrap.clientWidth - 2);
  const contentH = Math.max(rowY + PAD, wrap.clientHeight - 2);
  for (const el of [nodesBox, svg]) {
    el.style.width = contentW + "px";
    el.style.height = contentH + "px";
  }
  svg.removeAttribute("viewBox");
  svg.innerHTML = "";

  for (const n of state.nodes) {
    const p = pos[n.id];
    if (!p) continue;
    const el = document.createElement("div");
    el.className = "tnode" + (state.selectedId === n.id ? " selected" : "");
    el.style.left = p.x + "px";
    el.style.top = p.y + "px";
    const thumb = n.thumbURL
      ? `<img src="${n.thumbURL}" alt="">`
      : `<div class="tn-ph"><span>◌</span><em>未设关键帧</em></div>`;
    el.innerHTML = `
      ${thumb}
      <div class="tn-body">
        <div class="tn-name" title="${escapeHtml(n.name)}">${escapeHtml(n.name)}</div>
        <div class="tn-meta">
          <span class="mono">${n.duration.toFixed(1)}s</span>
          <span class="tn-slot mono">${n.slot ? `插槽 ${n.slot.start}–${n.slot.end}s` : '<span class="tn-root">根</span>'}</span>
        </div>
      </div>
      <div class="tn-dot mono">子 ×${childrenOf(n.id).length}</div>`;
    el.title = `${n.name}\n${n.slot ? `插槽 ${n.slot.start}–${n.slot.end}s` : "根节点"} · 时长 ${n.duration.toFixed(1)}s\n` +
      `关键帧：${n.assetImage ? "已绑定" : "未绑定"} · 成片段数：${(n.clips || []).length}\n单击选中 · 双击进入单节点页`;
    el.addEventListener("click", () => select(n.id));
    el.addEventListener("dblclick", () => openNodePage(n.id));
    nodesBox.appendChild(el);
    if (n.parentId && pos[n.parentId]) {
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

export function updateTreeActions() {
  const n = getNode(state.selectedId);
  for (const [id, on] of [["btn-add-child", !!n], ["btn-open-node", !!n], ["btn-del-node", !!n]]) {
    const el = $("#" + id);
    if (el) el.disabled = !on;
  }
  const openBtn = $("#btn-open-node");
  if (openBtn) {
    openBtn.textContent = n ? "进入节点 →" : "进入单节点页面 →";
    openBtn.title = n ? `进入单节点页面：${n.name}` : "先选中一个节点";
  }
}
