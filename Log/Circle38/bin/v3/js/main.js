/* main —— 装配层：事件编排、视图切换、顶栏实时、初始同步（唯一入口 main.js） */
"use strict";

import { $, state, getNode, LIVE, bus, api, toast, syncFromServer, openNodePage, backToGlobal } from "./core.js";
import { layoutTree, updateTreeActions } from "./tree-view.js";
import { renderCompose, applyFinalState, initComposeView } from "./compose-view.js";
import { renderGlobalRoom, initGlobalRoom } from "./global-room.js";
import { renderNodePage, initNodeView } from "./node-view.js";
import { initModals, openAddModal, openRootModal, requestDelete } from "./modals.js";

/* ── 顶栏实时：余额 / 预算 / 紧急停止 ── */
function renderLiveBar() {
  const bal = $("#live-balance"), spent = $("#live-spent"), dot = $("#live-dot"), stopBtn = $("#btn-stop");
  if (bal) bal.textContent = `余额 ${LIVE.balance == null ? "—" : Number(LIVE.balance).toFixed(2)}`;
  const left = Math.max(0, Number(LIVE.budget) - Number(LIVE.spent));
  if (spent) spent.textContent = `已花 ${Number(LIVE.spent).toFixed(2)} / ${LIVE.budget} ｜ 预算余 ${left.toFixed(2)}`;
  if (dot) {
    dot.classList.toggle("off", LIVE.stop);
    dot.title = LIVE.stop ? "已紧急停止：拒绝一切新任务" : "通道运行中";
  }
  if (stopBtn) {
    stopBtn.textContent = LIVE.stop ? "▶ 恢复运行" : "■ 紧急停止";
    stopBtn.classList.toggle("solid", LIVE.stop);
  }
}

/* ── 全量渲染（视图分流） ── */
export function renderAll() {
  const n = getNode(state.selectedId);
  const nodeMode = state.currentView === "node" && !!n;
  $("#global-view")?.classList.toggle("hidden", nodeMode);
  $("#node-view")?.classList.toggle("hidden", !nodeMode);
  if (nodeMode) {
    renderNodePage();
  } else {
    layoutTree();
    updateTreeActions();
    renderGlobalRoom();
    renderCompose();
    applyFinalState();
  }
  renderLiveBar();
}

/* ── 顶栏动作 ── */
function bindTopbar() {
  $("#btn-stop")?.addEventListener("click", async () => {
    const r = await api.post("/api/stop", { on: !LIVE.stop });
    if (!r.ok) return toast("切换失败：" + r.error);
    LIVE.stop = r.stop;
    renderLiveBar();
    toast(r.stop ? "已紧急停止：后端拒绝一切新任务（在途任务照常收尾）" : "已恢复运行");
  });
}

/* ── 树面板动作 ── */
function bindTreeActions() {
  $("#btn-add-root")?.addEventListener("click", openRootModal);
  $("#btn-add-child")?.addEventListener("click", () => openAddModal(getNode(state.selectedId)));
  $("#btn-open-node")?.addEventListener("click", () => {
    const n = getNode(state.selectedId);
    if (!n) return toast("先选中一个节点");
    state.currentView = "node";
    bus.dispatchEvent(new CustomEvent("render"));
  });
  $("#btn-del-node")?.addEventListener("click", () => requestDelete(state.selectedId));
}

/* ── 灯箱：点击帧图放大（Esc / 点遮罩关闭） ── */
function initLightbox() {
  const box = $("#lightbox"), img = $("#lightbox-img");
  if (!box || !img) return;
  document.addEventListener("click", (e) => {
    const pic = e.target.closest("#img-keyframe, #materials-grid img, #slot-first-img, #slot-last-img");
    if (pic && pic.getAttribute("src")) {
      img.src = pic.src;
      box.classList.remove("hidden");
      return;
    }
    if (e.target === box || e.target === img) box.classList.add("hidden");
  });
}

/* ── 键盘：Enter 进节点页 / Esc 返回全局页（弹窗与灯箱优先） ── */
function bindKeys() {
  const modalOpen = () => ["#modal-add", "#modal-root", "#modal-del", "#modal-kf"]
    .some((s) => { const m = $(s); return m && !m.classList.contains("hidden"); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const lb = $("#lightbox");
      if (lb && !lb.classList.contains("hidden")) { lb.classList.add("hidden"); return; }
      if (modalOpen()) return;
      if (state.currentView === "node") backToGlobal();
      return;
    }
    if (e.key === "Enter" && !e.target.closest("input, textarea, select, button")) {
      if (state.currentView === "global" && state.selectedId) openNodePage(state.selectedId);
    }
  });
}

/* ── 自适应与轮询 ── */
function bindAmbient() {
  let rzTid = 0;
  window.addEventListener("resize", () => {
    clearTimeout(rzTid);
    rzTid = setTimeout(() => { if (state.currentView === "global") layoutTree(); }, 120);
  });
  // 静默刷新余额/预算（不打断播放；60s 一次）
  setInterval(() => {
    if (document.hidden) return;
    syncFromServer(false).then(renderLiveBar).catch(() => {});
  }, 60000);
}

/* ── 启动 ── */
async function boot() {
  initModals();
  initComposeView();
  initNodeView();
  initGlobalRoom();
  bindTopbar();
  bindTreeActions();
  bindAmbient();
  initLightbox();
  bindKeys();

  bus.addEventListener("render", renderAll);
  bus.addEventListener("live", renderLiveBar);
  bus.addEventListener("view", renderAll);

  const s = await syncFromServer(false);
  if (!s) {
    toast("后端不可达：确认 server.py 已启动（默认端口 8899）");
    renderLiveBar();
    return;
  }
  renderAll();
  if (s.registryNote) console.info("[tvb] 注册表：", s.registryNote);
}

boot();
