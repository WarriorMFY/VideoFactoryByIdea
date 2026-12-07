/* node-view —— 单节点页面：帧页（关键帧 + 素材帧集合 + 生成通道）+ 视频页（序列 + 首尾帧通道） */
"use strict";

import { $, $$, state, api, toast, escapeHtml, getNode, isRoot, bindFrameMeta, bus, backToGlobal, syncFromServer, channelsOf } from "./core.js";
import { renderGenChannels, renderVideoChannel, fillKeyframeModal } from "./channel-cards.js";
import { drawScene } from "./scene.js";

export function renderNodePage() {
  const n = getNode(state.selectedId);
  if (!n) return;
  if (!["frames", "video", "audio"].includes(state.nodeTab)) state.nodeTab = "frames";
  const [cw, chh] = state.canvas || [768, 416];

  const thumb = $("#node-title-thumb");
  if (n.thumbURL) { thumb.src = n.thumbURL; thumb.classList.remove("empty"); }
  else { thumb.removeAttribute("src"); thumb.classList.add("empty"); }
  $("#node-title").textContent = n.name;
  $("#node-sub").textContent = isRoot(n)
    ? "根节点 · 关键帧通道：文生图 / 图生图 / 本地挂载"
    : `子节点 · 父：${getNode(n.parentId)?.name || "?"} · 关键帧通道：图生图（参考父关键帧）`;
  $("#node-meta").innerHTML =
    `时长 ${n.duration.toFixed(1)}s ｜ 画布 ${cw}×${chh} / 30fps ｜ 段数 ${(n.clips || []).length}` +
    `<br>${n.slot ? `插槽 ${n.slot.start}–${n.slot.end}s（父序列内，子段不交叉）` : "根序列（无插槽）"}` +
    ` ｜ ${n.assetImage ? "✅ 已绑定关键帧" : "⚠ 未绑定关键帧"}`;

  $$("#node-tabs .tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === state.nodeTab));
  ["frames", "video", "audio"].forEach((k) => $("#tab-" + k)?.classList.toggle("hidden", k !== state.nodeTab));
  renderKfSidebar(n);
  applyKfCollapse();
  if (state.nodeTab === "frames") renderFramesTab(n);
  else if (state.nodeTab === "video") renderVideoTab(n);
  else renderAudioTab(n);
}

/* ── 左侧关键帧列表：条目 = 关键帧缩略图；点击 = 切换启用（帧页/视频页重新导入该帧数据） ── */
function renderKfSidebar(n) {
  const box = $("#kf-side-list");
  if (!box) return;
  const list = n.keyframeList || [];
  const pending = state.kfPending.filter((p) => p.nodeId === n.id);
  let html = `<div class="kf-side-item kf-side-new" data-kfnew title="新建关键帧（${isRoot(n) ? "文生图 / 本地挂载" : "图生图 · 派生自父关键帧"}）"><span>＋</span></div>`;
  for (const k of list) {
    html += `<div class="kf-side-item${k.active ? " on" : ""}" data-kf="${k.id}" title="${escapeHtml((k.created || "") + (k.active ? " · 启用中" : " · 点击启用"))}">
      <img src="/data/${k.file}" alt="关键帧">
      <span class="kf-badge">${k.mats}帧 · ${k.clips}段</span>
    </div>`;
  }
  for (const _ of pending) {
    html += `<div class="kf-side-item kf-side-pending" title="关键帧生成中（完成前不可用）"><div class="kf-spin"></div><span>生成中</span></div>`;
  }
  box.innerHTML = html;
  box.querySelector("[data-kfnew]")?.addEventListener("click", () => openKeyframeModal(n));
  box.querySelectorAll("[data-kf]").forEach((el) => el.addEventListener("click", async () => {
    const kid = el.dataset.kf;
    const cur = (n.keyframeList || []).find((k) => k.id === kid);
    if (!cur || cur.active) return;
    el.classList.add("busy");
    const r = await api.post("/api/keyframe-pick", { nodeId: n.id, keyframeId: kid });
    if (!r.ok) { el.classList.remove("busy"); return toast("切换失败：" + r.error); }
    // 帧页/视频页重新导入该关键帧数据：本地 UI 状态重置
    delete state.refPick[n.id];
    state.play.node.previewIdx = null;
    state.play.node.playing = false;
    await syncFromServer();
    toast(`已切换关键帧（${cur.mats} 帧素材帧 / ${cur.clips} 段素材视频）`);
  }));
}

function applyKfCollapse() {
  $("#kf-sidebar")?.classList.toggle("hidden", state.kfCollapsed);
  $("#btn-kf-expand")?.classList.toggle("hidden", !state.kfCollapsed);
}

/* ── 新建关键帧弹窗：子节点 = 图生图派生卡；根节点 = 文生图 + 本地挂载 ── */
function openKeyframeModal(n) {
  const box = $("#kf-modal-body");
  if (!box) return;
  fillKeyframeModal(n, box);
  $("#kf-modal-title").textContent = isRoot(n)
    ? "＋ 新建关键帧（文生图 / 本地挂载）"
    : "＋ 新建关键帧（图生图 · 派生自父关键帧）";
  $("#mask-kf").classList.remove("hidden");
  $("#modal-kf").classList.remove("hidden");
}

function closeKeyframeModal() {
  $("#mask-kf")?.classList.add("hidden");
  $("#modal-kf")?.classList.add("hidden");
}

/* ── 帧页 ── */
function renderFramesTab(n) {
  const kf = $("#img-keyframe"), meta = $("#kf-meta"), stage = $("#kf-stage"), empty = $("#kf-empty");
  if (n.assetImage) {
    stage.classList.remove("empty");
    kf.classList.remove("hidden");
    empty.classList.add("hidden");
    bindFrameMeta(kf, meta, n.rootId, isRoot(n) ? "根锚帧 · 节点图标" : "图生图关键帧 · 节点图标",
      null, { softSize: !isRoot(n) });
    const src = "/data/" + n.assetImage;
    if (kf.getAttribute("src") !== src) kf.src = src;
    else if (kf.complete && kf.naturalWidth) kf.onload && kf.onload();
  } else {
    kf.classList.add("hidden");
    kf.removeAttribute("src");
    empty.classList.remove("hidden");
    stage.classList.add("empty");
    meta.textContent = "未绑定关键帧 · 用左侧「＋ 新建」产关键帧（子节点由父关键帧派生）";
    meta.classList.remove("bad");
  }
  renderMaterials(n);
  renderGenChannels(n);
}

/* 素材帧集合：关键帧 = 第一帧（同一文件引用）；其余素材帧由关键帧图生图逐张追加 */
function renderMaterials(n) {
  const grid = $("#materials-grid"), empty = $("#materials-empty");
  if (!grid) return;
  const mats = n.materials || [];
  grid.innerHTML = "";
  if (!mats.length) {
    empty.classList.remove("hidden");
    empty.textContent = "尚无启用关键帧的素材帧：先用左侧「＋ 新建」产关键帧（集合第一帧）";
  } else {
    empty.classList.add("hidden");
  }
  mats.forEach((m, i) => {
    const el = document.createElement("div");
    el.className = "mat-card" + (i === 0 ? " mat-key" : "");
    el.innerHTML = `
      <img src="/data/${m.file}" alt="素材帧 ${i}">
      <div class="mat-cap"><span>${i === 0 ? "关键帧 · 默认首帧" : `素材帧 ${i}`}</span>
        <span class="mat-detail" data-mat="${i}">详情</span></div>`;
    bindDetail(el.querySelector(".mat-detail"), () => materialDetailRows(m));
    grid.appendChild(el);
  });
  $("#materials-count").textContent = mats.length
    ? `共 ${mats.length} 张（关键帧 1 + 素材帧 ${mats.length - 1}）`
    : "共 0 张 · 关键帧尚未产出";
}

/* ── 视频页 ── */
function renderVideoTab(n) {
  state.play.node.t = 0;
  if (state.play.node.previewNode !== n.id) {
    state.play.node.previewIdx = null;
    state.play.node.previewNode = n.id;
  }
  renderClipsMaterials(n);
  renderVideoChannel(n);

  const vid = $("#node-video"), cv = $("#node-canvas"), list = $("#node-clip-list");
  const clips = n.clips || [];
  const placed = clips
    .map((c, i) => ({ c, i }))
    .filter(({ c }) => c.start != null && c.end != null)
    .sort((a, b) => a.c.start - b.c.start);
  const pv = state.play.node.previewIdx;

  if (pv != null && clips[pv]) {
    /* 试看模式：临时播集合中的某一段（未占位段不进入节点序列，只能这样看） */
    vid.classList.remove("hidden");
    cv.classList.add("hidden");
    const vtag = "pv:" + pv;
    if (vid.dataset.v !== vtag) {
      vid.dataset.v = vtag;
      vid.removeAttribute("src");
      vid.src = "/data/" + clips[pv].file + "?v=" + vtag;
      $("#node-time").textContent = `试看段${pv + 1}（集合内单段）`;
    }
  } else if (placed.length) {
    vid.classList.remove("hidden");
    cv.classList.add("hidden");
    const sig = placed.map(({ c }) => `${c.taskId || ""}:${c.start}-${c.end}`).join("|");
    const vtag = `seq:${placed.length}:${sig}`;
    if (vid.dataset.v !== vtag) {
      vid.dataset.v = vtag;
      vid.removeAttribute("src");
      $("#node-time").textContent = "节点序列编排中…";
      api.post("/api/node-video", { nodeId: n.id }).then((r) => {
        if (vid.dataset.v !== vtag) return;
        if (!r.ok) {
          vid.classList.add("hidden");
          cv.classList.remove("hidden");
          drawNodeFrame();
          return toast("序列编排失败：" + r.error);
        }
        vid.src = "/data/" + r.file + "?v=" + encodeURIComponent(vtag);
        $("#node-time").textContent = `0.0 / ${n.duration.toFixed(1)}s`;
      }).catch(() => {});
    }
  } else {
    vid.classList.add("hidden");
    vid.removeAttribute("src");
    vid.dataset.v = "";
    cv.classList.remove("hidden");
    $("#node-time").textContent = `0.0 / ${n.duration.toFixed(1)}s`;
    drawNodeFrame();
  }

  /* 段 chips：已占位段按时间序（点击跳转起点）；未占位段置灰（点击试看，不进入序列） */
  const placedChips = placed.map(({ c, i }) =>
    `<span class="chip clickable" data-t="${c.start.toFixed(2)}" title="占位 ${c.start.toFixed(1)}–${c.end.toFixed(1)}s · 点击跳转到段起点">段${i + 1} · ${c.start.toFixed(1)}–${c.end.toFixed(1)}s · ${Number(c.charged || 0).toFixed(2)}积分</span>`);
  const looseChips = clips.map((c, i) => ({ c, i }))
    .filter(({ c }) => c.start == null || c.end == null)
    .map(({ c, i }) => `<span class="chip clickable" data-pv="${i}" style="opacity:.55" title="未占位：不进入节点序列 · 点击试看本段">段${i + 1} · 未占位 · ${c.seconds}s</span>`);
  list.innerHTML = [...placedChips, ...looseChips].join(" ")
    + (pv != null ? ` <span class="chip clickable" data-back-seq title="退出试看，回到节点序列">⏹ 返回序列</span>` : "")
    + (!n.assetImage ? ` <span class="chip" style="color:var(--warn)">⚠ 未绑定关键帧：现有成片为旧产物，重跑前先在图生图补关键帧</span>` : "");
  list.querySelectorAll(".chip.clickable").forEach((el) => {
    el.addEventListener("click", () => {
      if (el.dataset.backSeq !== undefined) {
        state.play.node.previewIdx = null;
        return renderVideoTab(getNode(state.selectedId));
      }
      if (el.dataset.pv !== undefined) {
        state.play.node.previewIdx = Number(el.dataset.pv);
        return renderVideoTab(getNode(state.selectedId));
      }
      const v = $("#node-video");
      if (!v || v.classList.contains("hidden")) return;
      if (!isFinite(v.duration)) return toast("视频还在编排中，稍等…");
      v.currentTime = Number(el.dataset.t) || 0;
      v.play().catch(() => {});
    });
  });
}

/* 素材视频集合：每段可定义 [start,end] 占位（占位才进入节点序列；未占位只入集合、可试看） */
function renderClipsMaterials(n) {
  const grid = $("#clips-grid"), empty = $("#clips-empty"), count = $("#clips-count");
  if (!grid) return;
  const clips = n.clips || [];
  const placedCnt = clips.filter((c) => c.start != null && c.end != null).length;
  if (count) count.textContent = clips.length ? `共 ${clips.length} 段 · 已占位 ${placedCnt} 段` : "共 0 段";
  grid.innerHTML = "";
  if (!clips.length) {
    empty.classList.remove("hidden");
    empty.textContent = "尚无素材视频：在右侧首尾帧通道运行生成（每次生成自动入集合并接尾占位）";
    return;
  }
  empty.classList.add("hidden");
  clips.forEach((c, i) => {
    const on = c.start != null && c.end != null;
    const el = document.createElement("div");
    el.className = "clip-card" + (on ? " on" : "");
    el.innerHTML = `
      <video src="/data/${c.file}" muted preload="metadata" playsinline></video>
      <div class="clip-cap"><span>段${i + 1} · ${c.seconds}s · ⚙${Number(c.charged || 0).toFixed(2)}</span>
        <span style="${on ? "color:var(--ok)" : "color:var(--warn)"}">${on ? `占位 ${c.start.toFixed(1)}–${c.end.toFixed(1)}s` : "未占位"}</span></div>
      <div class="clip-pos">
        <input type="number" step="0.1" min="0" max="${n.duration}" value="${on ? c.start : ""}" placeholder="开始" data-k="start">
        <span class="mono">–</span>
        <input type="number" step="0.1" min="0" max="${n.duration}" value="${on ? c.end : ""}" placeholder="结束" data-k="end">
        <button class="btn" data-place>占位</button>
        ${on ? `<button class="btn ghost" data-clear title="清除占位：本段不进入节点序列">✕</button>` : ""}
        <span class="mat-detail" data-clip="${i}">详情</span>
      </div>`;
    bindDetail(el.querySelector(".mat-detail"), () => clipDetailRows(c));
    const video = el.querySelector("video");
    video.addEventListener("mouseenter", () => video.play().catch(() => {}));
    video.addEventListener("mouseleave", () => { video.pause(); video.currentTime = 0; });
    video.addEventListener("click", () => {
      state.play.node.previewIdx = i;
      renderVideoTab(n);
    });
    const btn = el.querySelector("[data-place]");
    btn.addEventListener("click", async () => {
      const s = el.querySelector('[data-k="start"]').value.trim();
      const e = el.querySelector('[data-k="end"]').value.trim();
      if (s === "" || e === "") return toast("占位需同时填写开始与结束时间（秒）");
      btn.disabled = true;
      try {
        const r = await api.post("/api/clip-place", { nodeId: n.id, index: i, start: Number(s), end: Number(e) });
        if (!r.ok) throw new Error(r.error);
        await syncFromServer();
        toast(`段${i + 1} 已占位 ${Number(s).toFixed(1)}–${Number(e).toFixed(1)}s`);
      } catch (err) {
        btn.disabled = false;
        return toast("占位失败：" + err.message);
      }
    });
    const clr = el.querySelector("[data-clear]");
    if (clr) clr.addEventListener("click", async () => {
      clr.disabled = true;
      try {
        const r = await api.post("/api/clip-place", { nodeId: n.id, index: i, clear: true });
        if (!r.ok) throw new Error(r.error);
        await syncFromServer();
        toast(`段${i + 1} 已清除占位（不进入节点序列）`);
      } catch (err) {
        clr.disabled = false;
        return toast("清除失败：" + err.message);
      }
    });
    grid.appendChild(el);
  });
}

/* ── 音轨页（与视频页同构：左播放口 + 右通道区留空 + 下素材音轨集合） ── */
const APLAY = { list: [], idx: 0, single: false };

const audioPlaced = (n) => (n.audios || [])
  .map((a, i) => ({ a, i }))
  .filter(({ a }) => a.start != null && a.end != null)
  .sort((x, y) => x.a.start - y.a.start);

function audioDetailRows(a) {
  const on = a.start != null && a.end != null;
  return [
    ["出处", a.origin || "音频段"],
    ["提示词", a.prompt || "—"],
    ["本地地址", a.file ? "/data/" + a.file : "—"],
    ["占位", on ? `${a.start.toFixed(1)}–${a.end.toFixed(1)}s` : "未占位（不进入音轨序列）"],
  ];
}

function drawAudioBars(n) {
  const box = $("#audio-bars");
  if (!box) return;
  const seed = Number(String(n.id).replace(/\D/g, "")) || 7;
  let html = "";
  for (let i = 0; i < 56; i++) {
    const v = 22 + ((Math.sin(i * 0.7 + seed) + 1) / 2) * 68;
    html += `<i style="height:${v.toFixed(0)}%"></i>`;
  }
  box.innerHTML = html;
}

function playAudioIdx() {
  const el = $("#node-audio");
  const item = APLAY.list[APLAY.idx];
  if (!el || !item) return;
  el.src = "/data/" + item.a.file + "?v=" + encodeURIComponent("a" + APLAY.idx + "-" + Date.now());
  el.play().catch(() => toast("浏览器拦截播放：再点一次 ▶"));
}

function renderAudioChips(n) {
  const box = $("#audio-clip-list");
  if (!box) return;
  if (!APLAY.list.length) {
    box.innerHTML = `<span class="chip" style="color:var(--warn)">尚无已占位音轨段：音频通道接入后在此播放</span>`;
    return;
  }
  if (APLAY.single) {
    box.innerHTML = `<span class="chip">试听：音轨${APLAY.list[0].i + 1}（单段）</span>
      <span class="chip clickable" data-aback>⏹ 返回音轨序列</span>`;
    box.querySelector("[data-aback]")?.addEventListener("click", () => {
      APLAY.single = false;
      APLAY.list = audioPlaced(n);
      APLAY.idx = 0;
      renderAudioTab(n);
    });
    return;
  }
  box.innerHTML = APLAY.list.map(({ a, i }, k) =>
    `<span class="chip clickable" data-a="${k}" title="占位 ${a.start.toFixed(1)}–${a.end.toFixed(1)}s · 点击从此段播放">音轨${i + 1} · ${a.start.toFixed(1)}–${a.end.toFixed(1)}s</span>`).join(" ");
  box.querySelectorAll("[data-a]").forEach((el) => el.addEventListener("click", () => {
    APLAY.idx = Number(el.dataset.a);
    playAudioIdx();
  }));
}

/* 音频通道折叠态（跨重渲染保持） */
const AFOLD = {};
function bindAudioFold(el, key) {
  el.open = !!AFOLD[key];
  el.addEventListener("toggle", () => { AFOLD[key] = el.open; });
}

/* 本地挂载音轨（零积分）：上传原文件落盘 → 入素材音轨集合并接尾占位 */
async function mountLocalAudio(n, card, btn) {
  const f = card.querySelector("[data-afile]").files[0];
  if (!f) return toast("先选择一个音频文件（mp3 / wav / m4a / aac / flac / ogg）");
  if (f.size > 200 * 1024 * 1024) return toast("音频超过 200MB，请压缩后再挂载");
  btn.disabled = true;
  const text = btn.textContent;
  btn.textContent = "挂载中…";
  try {
    const dataUrl = await new Promise((res, rej) => {
      const rd = new FileReader();
      rd.onload = () => res(rd.result);
      rd.onerror = rej;
      rd.readAsDataURL(f);
    });
    const r = await api.post("/api/mount-audio", { nodeId: n.id, dataUrl });
    if (!r.ok) throw new Error(r.error);
    await syncFromServer();
    toast(`音轨已挂载：${r.duration.toFixed(2)}s（${r.audio.start != null ? `占位 ${r.audio.start.toFixed(1)}–${r.audio.end.toFixed(1)}s` : "未占位（序列已满，手动调整）"}）`);
  } catch (err) {
    toast("挂载失败：" + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = text;
  }
}

function renderAudioChannels(n) {
  const box = $("#audio-channel-cards");
  if (!box) return;
  box.innerHTML = "";
  const card = document.createElement("details");
  card.className = "ch-card ch-fold";
  card.innerHTML = `<summary class="ch-fold-head"><span class="ch-name">本地挂载 · 音轨</span><span class="ch-kind">LOCAL</span></summary>
    <div class="ch-fold-body">
      <div class="ch-channel">上传本地音频直接作为素材音轨（落盘原文件，零积分）</div>
      <section class="ch-sec"><div class="sec-label">1 · 说明</div><div class="gpin">本地操作：零积分 · 不调用 RunningHub</div></section>
      <section class="ch-sec"><div class="sec-label">2 · 选择音频</div>
        <label class="field">音频文件（mp3 / wav / m4a / aac / flac / ogg）
          <input type="file" accept="audio/*,.mp3,.wav,.m4a,.aac,.flac,.ogg" data-afile></label>
        <div class="gpin">📁 挂载后自动接尾占位（放不下则留未占位，可手动调整）</div>
      </section>
      <div class="ch-run"><button class="btn primary" data-amount>挂载为素材音轨</button></div>
    </div>`;
  bindAudioFold(card, "amount");
  const btn = card.querySelector("[data-amount]");
  btn.addEventListener("click", () => mountLocalAudio(n, card, btn));
  box.appendChild(card);

  const ph = document.createElement("div");
  ph.className = "ch-card audio-ch-empty";
  ph.innerHTML = `<div class="ch-channel" style="margin-bottom:6px">音频生成通道 · 暂留空</div>
    <div class="gpin">待接入：音频生成 / 音频剪辑通道卡（与视频页「首尾帧视频」「自环拓展」对称）。</div>`;
  box.appendChild(ph);
}

function renderAudios(n) {
  const grid = $("#audios-grid"), empty = $("#audios-empty"), count = $("#audios-count");
  if (!grid) return;
  const list = n.audios || [];
  const placed = list.filter((a) => a.start != null && a.end != null).length;
  if (count) count.textContent = list.length ? `共 ${list.length} 段 · 已占位 ${placed} 段` : "共 0 段";
  grid.innerHTML = "";
  if (!list.length) {
    empty.classList.remove("hidden");
    empty.textContent = "尚无素材音轨：音频通道接入后，每次生成自动入集合并接尾占位";
    return;
  }
  empty.classList.add("hidden");
  list.forEach((a, i) => {
    const on = a.start != null && a.end != null;
    const el = document.createElement("div");
    el.className = "audio-card" + (on ? " on" : "");
    const bars = Array.from({ length: 18 }, (_, k) =>
      `<i style="height:${(28 + ((Math.sin((k + 1) * (i + 2)) + 1) / 2) * 70).toFixed(0)}%"></i>`).join("");
    el.innerHTML = `
      <div class="audio-wave" data-aplay="${i}" title="点击试听本段">${bars}</div>
      <div class="clip-cap"><span>音轨${i + 1} · ${Number(a.seconds || 0).toFixed(2)}s</span>
        <span style="${on ? "color:var(--ok)" : "color:var(--warn)"}">${on ? `占位 ${a.start.toFixed(1)}–${a.end.toFixed(1)}s` : "未占位"}</span></div>
      <div class="clip-pos">
        <input type="number" step="0.1" min="0" max="${n.duration}" value="${on ? a.start : ""}" placeholder="开始" data-ak="start">
        <span class="mono">–</span>
        <input type="number" step="0.1" min="0" max="${n.duration}" value="${on ? a.end : ""}" placeholder="结束" data-ak="end">
        <button class="btn" data-aplace="${i}">占位</button>
        ${on ? `<button class="btn ghost" data-aclear="${i}" title="清除占位：本段不进入音轨序列">✕</button>` : ""}
        <span class="mat-detail" data-adetail="${i}">详情</span>
      </div>`;
    bindDetail(el.querySelector(".mat-detail"), () => audioDetailRows(a));
    el.querySelector("[data-aplay]").addEventListener("click", () => {
      APLAY.list = [{ a, i }];
      APLAY.idx = 0;
      APLAY.single = true;
      renderAudioChips(n);
      playAudioIdx();
    });
    el.querySelector("[data-aplace]").addEventListener("click", async (ev) => {
      const s = el.querySelector('[data-ak="start"]').value.trim();
      const e2 = el.querySelector('[data-ak="end"]').value.trim();
      if (s === "" || e2 === "") return toast("占位需同时填写开始与结束时间（秒）");
      ev.target.disabled = true;
      const r = await api.post("/api/audio-place", { nodeId: n.id, index: i, start: Number(s), end: Number(e2) });
      ev.target.disabled = false;
      if (!r.ok) return toast("占位失败：" + r.error);
      await syncFromServer();
      toast(`音轨${i + 1} 已占位 ${Number(s).toFixed(1)}–${Number(e2).toFixed(1)}s`);
    });
    const clr = el.querySelector("[data-aclear]");
    if (clr) clr.addEventListener("click", async () => {
      clr.disabled = true;
      const r = await api.post("/api/audio-place", { nodeId: n.id, index: i, clear: true });
      clr.disabled = false;
      if (!r.ok) return toast("清除失败：" + r.error);
      await syncFromServer();
      toast(`音轨${i + 1} 已清除占位（不进入音轨序列）`);
    });
    grid.appendChild(el);
  });
}

function renderAudioTab(n) {
  const list = audioPlaced(n);
  APLAY.single = false;
  APLAY.list = list;
  APLAY.idx = 0;
  renderAudios(n);
  renderAudioChannels(n);
  renderAudioChips(n);
  const el = $("#node-audio"), stage = $("#audio-empty-stage"), bars = $("#audio-bars");
  if (!list.length) {
    el.classList.add("hidden");
    el.removeAttribute("src");
    try { el.load(); } catch (e) { /* 无源 */ }
    stage.classList.remove("hidden");
    bars.classList.add("hidden");
    const pb = $("#btn-audio-play");
    if (pb) { pb.disabled = true; pb.title = "尚无已占位音轨段"; }
    $("#audio-time").textContent = "0.0 / 0.0s";
    $("#audio-progress").style.width = "0%";
    return;
  }
  stage.classList.add("hidden");
  bars.classList.remove("hidden");
  const pb2 = $("#btn-audio-play");
  if (pb2) { pb2.disabled = false; pb2.title = "播放 / 暂停（占位顺序连续播放）"; }
  el.classList.remove("hidden");
  drawAudioBars(n);
  el.src = "/data/" + list[0].a.file;
  $("#audio-time").textContent = `0.0 / ${Number(list[0].a.seconds || 0).toFixed(1)}s`;
  $("#audio-progress").style.width = "0%";
}

/* ── 详情悬浮（素材帧 / 素材视频段共用；行结构方便后续拓展） ── */
function bindDetail(anchor, rowsFn) {
  const box = $("#hover-detail");
  anchor.addEventListener("mouseenter", () => {
    const rows = rowsFn();
    box.innerHTML = rows.map(([k, v]) =>
      `<div class="hd-row"><div class="hd-label">${escapeHtml(k)}</div><div class="hd-value">${escapeHtml(v)}</div></div>`).join("");
    box.classList.remove("hidden");
    const r = anchor.getBoundingClientRect();
    const bw = box.offsetWidth, bh = box.offsetHeight;
    box.style.left = Math.max(8, Math.min(r.left + r.width / 2 - bw / 2, window.innerWidth - bw - 8)) + "px";
    box.style.top = (r.top - bh - 8 >= 8
      ? r.top - bh - 8
      : Math.min(r.bottom + 8, window.innerHeight - bh - 8)) + "px";
  });
  anchor.addEventListener("mouseleave", () => box.classList.add("hidden"));
}

const MAT_SOURCE = {
  keyframe: "引用 · 关键帧（素材帧集合第一帧）",
  material: "图生图 · 素材帧",
  align: "剪辑对齐（本地 ffmpeg）",
};
function materialDetailRows(m) {
  return [
    ["出处", m.origin || MAT_SOURCE[m.source] || m.source || "—"],
    ["提示词", m.prompt || "—"],
    ["本地地址", m.file ? "/data/" + m.file : "—"],
    ["参考图地址", m.refs && m.refs.length ? m.refs.map((r) => "/data/" + r).join("\n") : "—"],
  ];
}
function clipDetailRows(c) {
  const sl = c.selfLoop;
  const g = (channelsOf("loop")[0] || {}).loopGate || { meanMax: 2, maxMax: 10 };
  const loopText = !sl ? "—（未测：视频页「剪辑 · 自环拓展」点检查区间实测）"
    : `mean ${sl.mean} / max ${sl.max}（${sl.frames} 帧${sl.mean <= g.meanMax && sl.max <= g.maxMax ? " · 自环 ✓ 可拓展" : " · 非自环 ✕ 禁止拓展"}）`;
  return [
    ["出处", c.origin || "首尾帧视频"],
    ["提示词", c.prompt || "—"],
    ["本地地址", c.file ? "/data/" + c.file : "—"],
    ["参考图地址", c.refs && c.refs.length ? c.refs.map((r) => "/data/" + r).join("\n") : "—"],
    ["首尾一致性", loopText],
  ];
}

function drawNodeFrame() {
  const n = getNode(state.selectedId);
  const c = $("#node-canvas");
  if (!n || !c) return;
  drawScene(c.getContext("2d"), c.width, c.height, n, state.play.node.t);
  $("#node-progress").style.width = `${(state.play.node.t / n.duration) * 100}%`;
  $("#node-time").textContent = `${state.play.node.t.toFixed(1)} / ${n.duration.toFixed(1)}s`;
}

function toggleNodePlay() {
  const n = getNode(state.selectedId);
  if (!n) return;
  if ((n.clips || []).length) {
    const v = $("#node-video");
    if (v.paused) v.play().catch(() => toast("浏览器拦截自动播放：再点一次 ▶"));
    else v.pause();
    return;
  }
  const P = state.play.node;
  if (P.playing) {
    P.playing = false;
    cancelAnimationFrame(P.raf);
    $("#btn-node-play").textContent = "▶";
    return;
  }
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

export function initNodeView() {
  $("#btn-back")?.addEventListener("click", backToGlobal);
  $("#btn-kf-collapse")?.addEventListener("click", () => { state.kfCollapsed = true; applyKfCollapse(); });
  $("#btn-kf-expand")?.addEventListener("click", () => { state.kfCollapsed = false; applyKfCollapse(); });
  $("#btn-close-kf")?.addEventListener("click", closeKeyframeModal);
  $("#mask-kf")?.addEventListener("click", closeKeyframeModal);
  // 关键帧任务：提交成功 → 弹窗关闭，列表插入「生成中」条目；完成/失败 → 移除条目（列表由 syncFromServer 刷新）
  bus.addEventListener("kfsubmitted", (e) => {
    const d = e.detail || {};
    if (!d.nodeId || d.kind === "flf") return;
    closeKeyframeModal();
    state.kfPending.push({ nodeId: d.nodeId, ids: d.ids || [] });
    const n = getNode(state.selectedId);
    if (n) renderKfSidebar(n);
  });
  bus.addEventListener("kfdone", (e) => {
    const d = e.detail || {};
    state.kfPending = state.kfPending.filter((p) => p.nodeId !== d.nodeId);
    const n = getNode(state.selectedId);
    if (n) renderKfSidebar(n);
  });
  bus.addEventListener("kfmount", closeKeyframeModal);
  $$("#node-tabs .tab").forEach((b) => b.addEventListener("click", () => {
    state.nodeTab = b.dataset.tab;
    state.play.node.playing = false;
    cancelAnimationFrame(state.play.node.raf);
    bus.dispatchEvent(new CustomEvent("render"));
  }));
 $("#btn-node-play")?.addEventListener("click", toggleNodePlay);

  /* 音轨播放口：单按钮切换播放/暂停；ended 自动接下一段（占位顺序）；进度条可点击 seek */
  $("#btn-audio-play")?.addEventListener("click", () => {
    const el = $("#node-audio");
    if (!el) return;
    if (el.paused) {
      if (!el.getAttribute("src") && APLAY.list.length) playAudioIdx();
      else el.play().catch(() => toast("浏览器拦截自动播放：再点一次 ▶"));
    } else el.pause();
  });
  $("#audio-track")?.addEventListener("click", (e) => {
    const el = $("#node-audio");
    if (!el || !isFinite(el.duration) || el.duration <= 0) return;
    const r = $("#audio-track").getBoundingClientRect();
    el.currentTime = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * el.duration;
  });
  const na = $("#node-audio");
  if (na) {
    na.addEventListener("timeupdate", () => {
      const d = isFinite(na.duration) && na.duration > 0 ? na.duration : 0;
      $("#audio-time").textContent = `${na.currentTime.toFixed(1)} / ${(d || 0).toFixed(1)}s`;
      $("#audio-progress").style.width = d ? `${Math.min(100, (na.currentTime / d) * 100)}%` : "0%";
    });
    na.addEventListener("play", () => { $("#btn-audio-play").textContent = "⏸"; });
    na.addEventListener("pause", () => { $("#btn-audio-play").textContent = "▶"; });
    na.addEventListener("ended", () => {
      if (APLAY.single || APLAY.idx + 1 >= APLAY.list.length) {
        $("#btn-audio-play").textContent = "▶";
        return;
      }
      APLAY.idx += 1;
      playAudioIdx();
    });
  }
  // 切 tab / 返回全局：音轨一律暂停，不跨页漏声
  $$("#node-tabs .tab").forEach((b) => b.addEventListener("click", () => $("#node-audio")?.pause()));
  $("#btn-back")?.addEventListener("click", () => $("#node-audio")?.pause());

  const nv = $("#node-video");
  if (nv) {
    nv.addEventListener("timeupdate", () => {
      const n = getNode(state.selectedId);
      const d = isFinite(nv.duration) && nv.duration > 0 ? nv.duration : (n ? n.duration : 0);
      if (!d) return;
      $("#node-progress").style.width = `${Math.min(100, (nv.currentTime / d) * 100)}%`;
      $("#node-time").textContent = `${nv.currentTime.toFixed(1)} / ${d.toFixed(1)}s`;
    });
    nv.addEventListener("play", () => { $("#btn-node-play").textContent = "⏸"; });
    nv.addEventListener("loadedmetadata", () => {
      const n = getNode(state.selectedId);
      const d = isFinite(nv.duration) && nv.duration > 0 ? nv.duration : (n ? n.duration : 0);
      if (d && nv.paused) $("#node-time").textContent = `${nv.currentTime.toFixed(1)} / ${d.toFixed(1)}s`;
    });
    nv.addEventListener("pause", () => { $("#btn-node-play").textContent = "▶"; });
    nv.addEventListener("ended", () => { $("#btn-node-play").textContent = "▶"; });
  }

  $("#node-track")?.addEventListener("click", (e) => {
    const n = getNode(state.selectedId);
    if (!n) return;
    const box = $("#node-track").getBoundingClientRect();
    const ratio = Math.min(1, Math.max(0, (e.clientX - box.left) / box.width));
    if ((n.clips || []).length) {
      const v = $("#node-video");
      if (isFinite(v.duration)) {
        v.currentTime = ratio * v.duration;
        $("#node-time").textContent = `${(ratio * v.duration).toFixed(1)} / ${v.duration.toFixed(1)}s`;
        $("#node-progress").style.width = `${ratio * 100}%`;
      }
    } else {
      state.play.node.t = ratio * n.duration;
      drawNodeFrame();
    }
  });

  bus.addEventListener("select", () => {
    state.play.node.playing = false;
    cancelAnimationFrame(state.play.node.raf);
    $("#btn-node-play").textContent = "▶";
  });
}
