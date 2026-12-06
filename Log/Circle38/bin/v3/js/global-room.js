/* global-room —— 全局页左侧抽屉栏（合成播放/通道配置/全局约束）+ 通道配置三栏位与画幅准绳、合成徽标 */
"use strict";

import {
  $, $$, state, api, toast, getNode, currentTree, syncFromServer,
  KINDS, CH_LABEL, escapeHtml, channelsOf, channelById, optionKey, paramLabel, treePickChannel,
} from "./core.js";

export function renderGlobalRoom() {
  const t = currentTree();

  const flfPick = (t && t.picks && t.picks.flf) || {};
  const canonParts = [
    flfPick.resolution ? `分辨率 ${flfPick.resolution}` : "",
    flfPick.aspect ? `比例 ${flfPick.aspect}${flfPick.aspect === "auto" ? "（不约束）" : ""}` : "",
  ].filter(Boolean);
  const canonEl = $("#gp-canon");
  if (canonEl) {
    canonEl.textContent = !t
      ? "🎯 画幅准绳：—"
      : canonParts.length
        ? `🎯 画幅准绳（取自首尾帧视频通道配置）：${canonParts.join(" · ")}`
        : "🎯 画幅准绳：视频通道尚未选择分辨率/比例（帧卡不作比例判定）";
    canonEl.classList.toggle("bad", !!(t && !canonParts.length));
  }

  const note = $("#gr-params-note");
  if (note) {
    note.textContent = !t
      ? "当前未选中任何树：先在左侧选中或新建一棵树。"
      : `作用于「${getNode(state.activeTreeId)?.name || "?"}」这棵树：分辨率/比例/帧率在通道配置中逐栏选择；提示词由各通道卡片在每次运行时注入（空词禁止运行）。`;
  }
  renderChannelConfig();
}

function renderChannelConfig() {
  const box = $("#gr-channels");
  if (!box) return;
  const t = currentTree();
  box.innerHTML = "";
  const hint = $("#chpick-hint");
  if (!t) {
    box.innerHTML = `<div class="drawer-note">当前未选中任何树：先在左侧选中或新建一棵树，再配置通道。</div>`;
    if (hint) hint.textContent = "未选中树";
    return;
  }
  const picks = t.picks || {};
  for (const kind of KINDS) {
    const pk = picks[kind] || {};
    const ch = channelById(pk.channelId || "");
    const list = channelsOf(kind);
    const card = document.createElement("div");
    card.className = "pick-card";
    const badge = !pk.channelId ? '<span class="pick-badge off">未选通道</span>' : "";
    const chOpts = ['<option value="">— 选择注册通道 —</option>']
      .concat(list.map((c) => `<option value="${c.id}"${c.id === pk.channelId ? " selected" : ""}>${escapeHtml(c.label)}${c.webappId ? "" : "（未绑定）"}</option>`))
      .join("");
    const showParams = ch
      ? state.params.filter((p) => ((ch[optionKey(p)]) || []).length)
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
        ? (ch.webappId ? `已绑定真实通道 · webappId ${ch.webappId}` : "预留通道：可选中配置参数，运行会被拒绝")
        : "选择通道后自动带出该通道的默认参数（沿用当前已选值）"}</div>`;
    box.appendChild(card);

    card.querySelector('[data-p="channel"]').addEventListener("change", async (e) => {
      const cid = e.target.value;
      if (!cid) return savePickBody({ rootId: state.activeTreeId, kind, channelId: "" });
      const c = channelById(cid);
      const body = { rootId: state.activeTreeId, kind, channelId: cid };
      for (const p of state.params) {
        const vals = ((c && c[optionKey(p)]) || []).map(String);
        if (!vals.length) continue;
        const cur = pk[p] != null ? String(pk[p]) : "";
        body[p] = vals.includes(cur) ? cur : (vals[0] ?? "");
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
  if (hint) {
    const picked = KINDS.filter((k) => (picks[k] || {}).channelId).length;
    hint.textContent = picked === KINDS.length
      ? "三栏通道均已选择 · 分辨率/比例以首尾帧视频栏为准绳（改选即保存生效）"
      : `已选 ${picked}/${KINDS.length} 栏 · 分辨率/比例以首尾帧视频栏为准绳`;
  }
}

async function savePickBody(body) {
  const r = await api.post("/api/chpick", body);
  if (!r.ok) return toast("通道配置保存失败：" + r.error);
  await syncFromServer();
}

/* 供 main 绑定事件；通道配置卡在每次渲染时自行绑定 */
export function initGlobalRoom() {
  // 左侧抽屉栏：点把手展开对应抽屉，再点同一把手收起（同一时刻只展开一栏）
  const tabs = $$("#drawer-bar .drawer-tab");
  const panel = $("#drawer-panel");
  const inners = {
    compose: $("#drawer-compose"),
    channels: $("#drawer-channels"),
    params: $("#drawer-params"),
  };
  const sync = () => {
    tabs.forEach((b) => b.classList.toggle("on", b.dataset.drawer === state.drawer));
    panel.classList.toggle("hidden", !state.drawer);
    for (const [k, el] of Object.entries(inners)) el?.classList.toggle("hidden", k !== state.drawer);
  };
  tabs.forEach((b) => b.addEventListener("click", () => {
    state.drawer = state.drawer === b.dataset.drawer ? "" : b.dataset.drawer;
    sync();
  }));
  sync();
}
