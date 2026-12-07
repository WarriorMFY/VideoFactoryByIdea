/* channel-cards —— 统一四段式通道卡：1 全局参数(只读) · 2 参考图 · 3 提示词 · 4 运行 */
"use strict";

import {
  $, state, api, toast, escapeHtml, emit, getNode, isRoot, treePickChannel, channelsOf, pickOf,
  paramText, parseWH, nearestAspect, loadImgWH, syncFromServer, LIVE,
  selectedRefs, refSlotCount, waitJobs,
} from "./core.js";

/* ── 结构片段 ── */
const sec = (label, body, cls = "") => `<section class="ch-sec ${cls}"><div class="sec-label">${label}</div>${body}</section>`;

function gpSection(n, kind) {
  return sec("1 · 通道参数（只读，跟随全局通道配置）", `<div class="gpin">⚙ ${escapeHtml(paramText(n, kind))}</div>`);
}

/* 提示词栏 = 通用提示词按钮（按通道类别来自 prompts.json，文案唯一来源）+ 输入框，两者界面联动：
   开启按钮即在输入框末尾追加对应文案，关闭即移除——拼接只发生在界面，传给通道的始终是一段字符串 */
const PFLAGS = {};
function flagOn(kind, f) {
  const key = kind + ":" + f.id;
  return PFLAGS[key] !== undefined ? PFLAGS[key] : !!f.default;
}
function promptSection(kind, phOverride) {
  const flags = (state.prompts && state.prompts[kind]) || [];
  const btns = flags.map((f) =>
    `<button type="button" class="pflag${flagOn(kind, f) ? " on" : ""}" data-flag="${escapeHtml(f.id)}" data-ptext="${escapeHtml(f.prompt)}" title="${escapeHtml(f.prompt)}">${escapeHtml(f.label)}</button>`
  ).join("");
  const initial = flags.filter((f) => flagOn(kind, f)).map((f) => f.prompt).join("，");
  const ph = phOverride || (kind === "i2i"
    ? "镜头变化描述"
    : "提示词（必填）：本次文生图的画面描述");
  return sec("3 · 提示词", `
    ${btns ? `<div class="pflags">${btns}</div>` : ""}
    <textarea rows="2" data-p="prompt" placeholder="${ph}">${escapeHtml(initial)}</textarea>`);
}
function bindFlags(card, kind) {
  const ta = card.querySelector('[data-p="prompt"]');
  card.querySelectorAll(".pflag").forEach((b) => b.addEventListener("click", () => {
    const on = !b.classList.contains("on");
    b.classList.toggle("on", on);
    PFLAGS[kind + ":" + b.dataset.flag] = on;
    const p = b.dataset.ptext;
    let v = ta.value;
    if (on) {
      v = v.trim() ? v.trimEnd() + "，" + p : p;
    } else {
      for (const c of ["，" + p, p + "，", p]) {
        if (v.includes(c)) { v = v.replace(c, ""); break; }
      }
    }
    ta.value = v;
  }));
}

function runRow(kind, canRun, label = "运行生成") {
  return `<div class="ch-run">
    <button class="btn primary" data-run="${kind}" ${canRun ? "" : "disabled"}>${label}</button>
    <div class="ch-progress"><div></div></div>
  </div>`;
}

const block = (reason, danger = false) =>
  `<div class="ch-block${danger ? " danger" : ""}">🚫 ${escapeHtml(reason)}</div>`;

function refTile(src, caption, cls = "") {
  return `<figure class="ref ${cls}">
    <img src="${src || ""}" alt="">
    <figcaption>${caption}</figcaption>
  </figure>`;
}

function keyframeRefs(n, caption) {
  if (!n.assetImage) return `<div class="gpin">🖼 尚无关键帧</div>`;
  const url = "/data/" + n.assetImage;
  return `<div class="ref-row">${refTile(url, caption)}</div>`;
}

function parentKeyframeRefs(n) {
  const p = getNode(n.parentId);
  if (!p || !p.assetImage) return `<div class="gpin">🖼 父节点尚无关键帧</div>`;
  return `<div class="ref-row">${refTile("/data/" + p.assetImage, `参考图 = 父节点关键帧（引用不拷贝）`)}</div>`;
}

/* 通道折叠卡：展开状态跨重渲染保持（key = kind / mount / align / flf） */
const FOLD = {};
function bindFold(el, key) {
  el.open = !!FOLD[key];
  el.addEventListener("toggle", () => { FOLD[key] = el.open; });
}

/* ── 帧页：文生图 / 图生图 卡 ── */
function genCard(n, kind) {
  const ch = treePickChannel(n, kind);
  const card = document.createElement("details");
  card.className = "ch-card ch-fold";
  let refs, canRun = !!(ch && ch.webappId), reason = "";
  if (!ch) { canRun = false; reason = "该类别无注册通道"; }
  else if (!ch.webappId) { canRun = false; reason = `通道「${ch.label}」未绑定 webappId（预留），不能提交`; }

  // i2i 卡只出现在子节点：固定关键帧派生模式（素材帧统一由帧页「素材帧集合」区生成，可带变化描述）
  const mode = kind === "i2i" ? "keyframe" : null;
  let title = "文生图 · 关键帧", note = "";
  if (kind === "i2i") {
    title = "图生图 · 关键帧派生";
    refs = parentKeyframeRefs(n);
    const p = getNode(n.parentId);
    if (canRun && (!p || !p.assetImage)) { canRun = false; reason = "父节点尚无关键帧：子关键帧只能经「关键帧派生」生成（以父关键帧为参考图图生图）"; }
  } else {
    title = "文生图 · 关键帧";
    refs = `<div class="gpin">无参考图（纯文本生成；输出即关键帧 = 素材帧集合第一帧）</div>`;
    note = "📦 1 张/次（当前通道固定最低配置）· 新关键帧追加进左侧列表（不自动切换启用）";
  }

  const label = kind === "i2i" ? "生成新关键帧（追加）" : "生成关键帧（追加）";
  const chLine = `本树通道：${escapeHtml(ch ? ch.label : "—")}${ch && !ch.webappId ? "（未绑定）" : ""}`;
  card.innerHTML = `<summary class="ch-fold-head"><span class="ch-name">${escapeHtml(title)}</span><span class="ch-kind">${kind.toUpperCase()}</span></summary>
    <div class="ch-fold-body">
      <div class="ch-channel">${chLine}</div>
      ${gpSection(n, kind)}
      ${sec("2 · 参考图", `${refs}${note ? `<div class="gpin">${note}</div>` : ""}`)}
      ${promptSection(kind)}
      ${runRow(kind, canRun, label)}
      ${canRun ? "" : block(reason, true)}
    </div>`;
  bindFold(card, kind);
  bindFlags(card, kind);
  const btn = card.querySelector("[data-run]");
  btn.addEventListener("click", () => runChannel(n, kind, card, btn, mode ? { mode } : {}));
  return card;
}

/* ── 帧页：图生图 · 素材帧卡（参考自身启用关键帧，一次一张、逐张追加进集合） ── */
function materialCard(n) {
  const ch = treePickChannel(n, "i2i");
  const card = document.createElement("details");
  card.className = "ch-card ch-fold";
  let canRun = !!(ch && ch.webappId), reason = "";
  if (!ch) { canRun = false; reason = "该类别无注册通道"; }
  else if (!ch.webappId) { canRun = false; reason = `通道「${ch.label}」未绑定 webappId（预留），不能提交`; }
  else if (!n.assetImage) { canRun = false; reason = "节点尚无启用关键帧：先在左侧「＋ 新建」产关键帧（素材帧以它为参考图）"; }
  const chLine = `本树通道：${escapeHtml(ch ? ch.label : "—")}${ch && !ch.webappId ? "（未绑定）" : ""}`;
  card.innerHTML = `<summary class="ch-fold-head"><span class="ch-name">图生图 · 素材帧</span><span class="ch-kind">I2I</span></summary>
    <div class="ch-fold-body">
      <div class="ch-channel">${chLine}</div>
      ${gpSection(n, "i2i")}
      ${sec("2 · 参考图", `${keyframeRefs(n, "参考图 = 自身启用关键帧（图1/图2 同锚，不带平台默认服装参考）")}
        <div class="gpin">📦 一次一张 · 每次生成追加一张新素材帧 · 入库自动对齐视频通道画幅</div>`)}
      ${promptSection("i2i", "素材帧描述（必填）：如「笔尖右移继续书写，墨迹反光」")}
      ${runRow("i2i", canRun, "＋ 追加素材帧")}
      ${canRun ? "" : block(reason, true)}
    </div>`;
  bindFold(card, "material");
  bindFlags(card, "i2i");
  const btn = card.querySelector("[data-run]");
  btn.addEventListener("click", () => runChannel(n, "i2i", card, btn, { mode: "material" }));
  return card;
}

/* ── 帧页：本地挂载卡（仅根节点） ── */
function mountCard(n) {
  const card = document.createElement("details");
  card.className = "ch-card ch-fold";
  card.innerHTML = `
    <summary class="ch-fold-head"><span class="ch-name">本地挂载 · 关键帧</span><span class="ch-kind">LOCAL</span></summary>
    <div class="ch-fold-body">
      <div class="ch-channel">上传本地图片直接作为关键帧（落盘原文件，作为素材帧集合第一帧）</div>
      ${sec("1 · 说明", `<div class="gpin">本地操作：零积分 · 不调用 RunningHub</div>`)}
      ${sec("2 · 参考图", `<label class="field">选择图片（png / jpg / webp）
          <input type="file" accept="image/png,image/jpeg,image/webp" data-p="file"></label>
        <div class="gpin">📁 图片落盘为独立文件，追加进关键帧列表（不自动切换启用）</div>`)}
      <div class="ch-run"><button class="btn primary" data-mount>挂载为关键帧</button></div>
    </div>`;
  bindFold(card, "mount");
  const btn = card.querySelector("[data-mount]");
  btn.addEventListener("click", () => mountLocalImage(n, card, btn));
  return card;
}

/* ── 视频页：剪辑·自环拓展卡（本地 ffmpeg 零积分；仅自环段可拓展） ── */
const LOOPSEL = {};   // nodeId -> 选中源段下标（界面态）
const LOOPCHK = {};   // `${file}|${s}|${e}` -> {selfLoop,pass,reason}（只读判定缓存，零积分）

const loopGate = () => (channelsOf("loop")[0] || {}).loopGate || { meanMax: 2, maxMax: 10 };
const loopGateText = () => {
  const g = loopGate();
  return `mean ≤ ${g.meanMax} 且 max ≤ ${g.maxMax}`;
};

function loopCard(n) {
  const ch = channelsOf("loop")[0];
  if (!ch) return null;
  const clips = n.clips || [];
  const card = document.createElement("details");
  card.className = "ch-card ch-fold";
  const head = `<summary class="ch-fold-head"><span class="ch-name">自环拓展</span><span class="ch-kind">LOOP</span></summary>`;
  if (!clips.length) {
    card.innerHTML = `${head}
      <div class="ch-fold-body">
        <div class="ch-channel">${escapeHtml(ch.label)}</div>
        ${sec("1 · 判定门槛（注册表）", `<div class="gpin">🧭 自环判据：复制区间首帧 vs 末帧 64×36 灰度差 ${loopGateText()}</div>`)}
        ${block("本节点尚无素材视频段：先跑首尾帧通道生成段")}
      </div>`;
    bindFold(card, "loop");
    return card;
  }
  const sel = Math.min(Math.max(LOOPSEL[n.id] ?? 0, 0), clips.length - 1);
  const dur = Number(clips[sel].seconds || 0);
  const opts = clips.map((x, i) => {
    const on = x.start != null && x.end != null;
    return `<option value="${i}"${i === sel ? " selected" : ""}>段${i + 1} · ${Number(x.seconds || 0).toFixed(2)}s${on ? ` · 占位 ${x.start.toFixed(1)}–${x.end.toFixed(1)}s` : " · 未占位"}</option>`;
  }).join("");
  card.innerHTML = `${head}
    <div class="ch-fold-body">
      <div class="ch-channel">${escapeHtml(ch.label)}</div>
      ${sec("1 · 判定门槛（注册表）", `<div class="gpin">🧭 自环判据：复制区间首帧 vs 末帧 64×36 灰度差 ${loopGateText()}；不满足禁止拓展（非自环段的复制接点是回跳硬切）</div>`)}
      ${sec("2 · 源段与复制区间", `
        <label class="field">源段<select data-p="clip">${opts}</select></label>
        <div class="gpin">✂ 复制区间（段内秒）· 段长 ${dur.toFixed(2)}s · 默认整段</div>
        <div class="loop-range">
          <input type="number" step="0.1" min="0" max="${dur}" value="0.00" data-p="s" title="复制区间起点（段内秒）">
          <span class="mono">–</span>
          <input type="number" step="0.1" min="0" max="${dur}" value="${dur.toFixed(2)}" data-p="e" title="复制区间终点（段内秒）">
        </div>
        <div class="ch-run"><button class="btn ghost" type="button" data-check>检查区间</button></div>
        <div class="loop-verdict wait" data-verdict>判定中…</div>`)}
      ${sec("3 · 倍数与结果", `
        <label class="field">总倍率 n（2–20）<input type="number" min="2" max="20" step="1" value="2" data-p="n"></label>
        <div class="gpin" data-calc>—</div>`)}
      ${runRow("loop", false, "复制拓展 → 生成新段")}
      <div data-block></div>
    </div>`;
  bindFold(card, "loop");
  bindLoop(card, n, clips, sel);
  return card;
}

function bindLoop(card, n, clips, sel) {
  const sEl = card.querySelector('[data-p="s"]');
  const eEl = card.querySelector('[data-p="e"]');
  const nEl = card.querySelector('[data-p="n"]');
  const vEl = card.querySelector("[data-verdict]");
  const calcEl = card.querySelector("[data-calc]");
  const runBtn = card.querySelector('[data-run="loop"]');
  let pass = false;

  const calc = () => {
    const d = Math.max(0, Number(eEl.value) - Number(sEl.value));
    const k = Math.max(2, Math.min(20, Math.round(Number(nEl.value) || 2)));
    const total = d * k;
    const over = total > n.duration + 1e-6;
    calcEl.textContent = `源区间 ${d.toFixed(2)}s × ${k} = ${total.toFixed(2)}s（节点时长 ${n.duration.toFixed(1)}s${over ? " · 超长：占位放不下" : ""}）`;
    calcEl.style.color = over ? "var(--danger)" : "";
    return { d, k, over };
  };
  const verdict = (cls, text) => { vEl.className = "loop-verdict " + cls; vEl.textContent = text; };
  const apply = (r) => {
    const sl = r.selfLoop || {};
    pass = !!r.pass;
    if (pass) verdict("ok", `自环 ✓ mean ${sl.mean} / max ${sl.max}（${sl.frames} 帧）`);
    else verdict("bad", `非自环 ✕ mean ${sl.mean} / max ${sl.max} —— ${r.reason || "禁止复制拓展"}`);
    const { over } = calc();
    runBtn.disabled = !pass || over;
    runBtn.title = pass ? (over ? "拓展后超过节点时长：缩短倍数或区间" : "") : "仅自环段可拓展";
  };

  const check = async () => {
    const s = Number(sEl.value), e = Number(eEl.value);
    const key = `${clips[sel].file}|${s}|${e}`;
    if (LOOPCHK[key]) return apply(LOOPCHK[key]);
    verdict("wait", "判定中…");
    runBtn.disabled = true;
    let r;
    try { r = await api.post("/api/loopcheck", { nodeId: n.id, index: sel, start: s, end: e }); }
    catch (err) { return verdict("bad", "判定失败：" + err.message); }
    if (!r.ok) return verdict("bad", "判定失败：" + r.error);
    LOOPCHK[key] = r;
    apply(r);
  };

  card.querySelector('[data-p="clip"]').addEventListener("change", (e) => {
    LOOPSEL[n.id] = Number(e.target.value);
    renderVideoChannel(getNode(n.id));
  });
  [sEl, eEl].forEach((el) => el.addEventListener("input", () => {
    pass = false;
    runBtn.disabled = true;
    verdict("wait", "区间已改：点「检查区间」重新判定");
    calc();
  }));
  nEl.addEventListener("input", calc);
  card.querySelector("[data-check]").addEventListener("click", check);
  runBtn.addEventListener("click", async () => {
    const { k, over } = calc();
    if (over) return toast("拓展后超过节点时长：缩短倍数或复制区间");
    if (!pass) return toast("仅自环段可拓展：先点「检查区间」");
    runBtn.disabled = true;
    const text = runBtn.textContent;
    runBtn.textContent = "拓展中…";
    let r;
    try {
      r = await api.post("/api/repeat", { nodeId: n.id, index: sel, factor: k,
        start: Number(sEl.value), end: Number(eEl.value) });
    } catch (err) {
      runBtn.textContent = text; runBtn.disabled = false;
      return toast("拓展失败：" + err.message);
    }
    runBtn.textContent = text;
    runBtn.disabled = false;
    if (!r.ok) return toast("拓展失败：" + r.error);
    await syncFromServer();
    toast(`自环拓展完成：×${r.factor} → ${r.total.toFixed(2)}s（区间裁切 ${r.cut}s + 帧级复制 · 零积分${r.placed[0] != null ? ` · 占位 ${r.placed[0].toFixed(1)}–${r.placed[1].toFixed(1)}s` : " · 未占位（序列已满，手动调整）"}）`);
  });
  calc();
  check(); // 打开即判（结果按 file|a|b 缓存，重渲染不重复解码）
}

/* ── 帧页：剪辑·全局对齐卡（本地 ffmpeg · 零积分） ── */
function alignCard(n) {
  const alignCh = channelsOf("align")[0];
  if (!alignCh) return null;
  const flfPick = pickOf(n, "flf") || {};
  const tsz = parseWH(flfPick.resolution);
  const resList = [...new Set([...(alignCh.resolutions || []).map(String), ...(tsz ? [`${tsz.w}×${tsz.h}`] : [])])];
  const defRes = tsz ? `${tsz.w}×${tsz.h}` : (resList[0] || "");
  const aspList = (alignCh.aspects || []).map(String);
  const defAsp = flfPick.aspect && flfPick.aspect !== "auto" && aspList.includes(flfPick.aspect)
    ? flfPick.aspect : (aspList[0] || "16:9");
  const card = document.createElement("details");
  card.className = "ch-card ch-fold";
  card.innerHTML = `
    <summary class="ch-fold-head"><span class="ch-name">剪辑 · 全局对齐</span><span class="ch-kind">ALIGN</span></summary>
    <div class="ch-fold-body">
      <div class="ch-channel">${escapeHtml(alignCh.label)} · 本地 ffmpeg 零积分</div>
      ${sec("1 · 画幅准绳（只读）", `<div class="gpin">🎯 默认目标 = 视频通道画幅（${escapeHtml(paramText(n, "flf"))}）</div>`)}
      ${sec("2 · 参考图", keyframeRefs(n, "剪辑对象 = 当前关键帧（对齐后素材帧集合重置）"))}
      <section class="ch-sec">
        <div class="sec-label">目标画幅（本地参数）</div>
        <label class="field">目标分辨率<select data-p="resolution">${resList.map((v) => `<option${v === defRes ? " selected" : ""}>${escapeHtml(v)}</option>`).join("")}</select></label>
        <label class="field">目标比例<select data-p="aspect">${aspList.map((v) => `<option${v === defAsp ? " selected" : ""}>${escapeHtml(v)}</option>`).join("")}</select></label>
      </section>
      <div class="ch-run"><button class="btn" data-align ${n.assetImage ? "" : "disabled"}>对齐关键帧</button></div>
      ${n.assetImage ? `<div class="gpin">⚠ 对齐 = 以新图替换关键帧：素材帧集合重置为 [新关键帧]，需重新生成素材帧</div>` : block("节点尚无关键帧：先生成或挂载关键帧，再做对齐")}
    </div>`;
  bindFold(card, "align");
  const btn = card.querySelector("[data-align]");
  btn.addEventListener("click", () => alignFrame(n, card, btn));
  return card;
}

/* ── 视频页：首尾帧视频卡（参考图只从本节点素材帧集合选） ── */
async function flfCard(n) {
  const ch = treePickChannel(n, "flf");
  const card = document.createElement("details");
  card.className = "ch-card ch-fold";
  const chLabel = (ch && ch.label) || "当前通道";
  const maxSlots = refSlotCount(ch);
  const mats = n.materials || [];
  const picked = mats.length ? selectedRefs(n) : [];
  let canRun = !!(ch && ch.webappId) && mats.length > 0;
  let blockedDanger = false; // 画幅不符 = 数据错误，提示块用红色
  let reason = "";
  if (!ch) { canRun = false; reason = "该类别无注册通道"; }
  else if (!ch.webappId) { canRun = false; reason = `通道「${ch.label}」未绑定 webappId（预留），不能提交`; }
  else if (!mats.length) {
    canRun = false;
    reason = isRoot(n)
      ? "本节点尚无素材帧集合：先在帧页用文生图 / 本地挂载产出关键帧（集合第一帧），再生成素材帧"
      : "本节点尚无关键帧：先在帧页用图生图（参考父关键帧）产出关键帧，再生成素材帧";
  }

  // 画幅预判：每张选中素材帧都必须符合视频通道准绳（不符 → 锁死报红）
  if (canRun) {
    const pick = pickOf(n, "flf") || {};
    const tsz = parseWH(pick.resolution);
    const badRefs = [];
    for (const i of picked) {
      const wh = await loadImgWH("/data/" + mats[i].file);
      if (state.selectedId !== n.id || state.currentView !== "node" || state.nodeTab !== "video") return null;
      if (!wh) continue;
      const real = nearestAspect(wh.w, wh.h);
      const aspectBad = !!pick.aspect && pick.aspect !== "auto" && real !== pick.aspect;
      const sizeBad = !!tsz && (wh.w !== tsz.w || wh.h !== tsz.h);
      if (aspectBad || sizeBad) {
        badRefs.push(`素材帧 ${i}（${wh.w}×${wh.h}${aspectBad ? ` 比例 ${real || "非标"} ≠ ${pick.aspect}` : ""}${sizeBad ? ` 分辨率 ≠ ${tsz.w}×${tsz.h}` : ""}）`);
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
  const sp = ch && ch.seamProfile;
  const profile = sp
    ? `<div class="ch-profile">🧭 通道画像：首帧残差 ${Number(sp.firstResid).toFixed(1)} · 尾帧残差 ${Number(sp.lastResid).toFixed(1)}
       <span class="dim">（语义级锚定；尾帧天然弱于首帧，无缝按语义连贯验收，不做后期掩盖）</span></div>`
    : "";
  const chLine = `本树通道：${escapeHtml(ch ? ch.label : "—")}${ch && !ch.webappId ? "（未绑定）" : ""}`;
  card.innerHTML = `<summary class="ch-fold-head"><span class="ch-name">首尾帧视频 · 生成段</span><span class="ch-kind">FLF</span></summary>
    <div class="ch-fold-body">
      <div class="ch-channel">${chLine}</div>
      ${gpSection(n, "flf")}
      ${sec("2 · 参考图（从本节点素材帧集合选）", `
        <div class="gpin">🎞 本树通道 ${maxSlots} 个参考图槽位 · 已选 ${picked.length} 张（第 1 张→首帧槽${picked.length > 1 ? "，第 2 张→尾帧槽" : "；只选 1 张 = 自环同锚"}）</div>
        ${mats.length ? `<div class="ref-grid">${grid}</div>` : `<div class="gpin">🖼 尚无素材帧（先在帧页产出关键帧 = 集合第一帧）</div>`}`)}
      ${sec("3 · 生成参数与提示词", `
        <label class="field">段时长（秒）
          <select data-p="dur">
            <option value="5"${n.duration <= 5 ? " selected" : ""}>5s（≈19–33 积分）</option>
            <option value="10"${n.duration > 5 ? " selected" : ""}>10s（≈30–33 积分）</option>
          </select>
        </label>
        <textarea rows="2" data-p="prompt" placeholder="提示词（必填）：本段运动与氛围，如「笔尖继续书写，发丝与窗光轻微流动」（空词禁止运行）"></textarea>`)}
      ${profile}
      ${runRow("flf", canRun)}
      ${canRun ? "" : block(reason, blockedDanger)}
    </div>`;
  bindFold(card, "flf");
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
  const btn = card.querySelector("[data-run]");
  btn.addEventListener("click", () => runChannel(n, "flf", card, btn));
  return card;
}

/* ── 渲染入口 ── */
export function renderGenChannels(n) {
  const box = $("#gen-channels");
  if (!box) return;
  box.innerHTML = "";
  // 帧页右栏：图生图·素材帧卡（追加素材帧的唯一入口）在上，剪辑·对齐在下；关键帧生成走左侧「＋ 新建」弹窗
  box.appendChild(materialCard(n));
  const ac = alignCard(n);
  if (ac) box.appendChild(ac);
}

/* 新建关键帧弹窗内容：子节点 = 图生图派生卡；根节点 = 文生图卡 + 本地挂载卡 */
export function fillKeyframeModal(n, box) {
  box.innerHTML = "";
  if (isRoot(n)) {
    box.appendChild(genCard(n, "t2i"));
    box.appendChild(mountCard(n));
  } else {
    box.appendChild(genCard(n, "i2i"));
  }
  const first = box.querySelector("details");
  if (first) first.open = true;
}

export async function renderVideoChannel(n) {
  const box = $("#video-channel-cards");
  if (!box) return;
  const card = await flfCard(n);
  if (!card) return; // 预判期间已切走
  box.innerHTML = "";
  box.appendChild(card);
  const lp = loopCard(n);
  if (lp) box.appendChild(lp);
}

/* ── 动作：运行 / 挂载 / 对齐 ── */
async function runChannel(node, kind, card, btn, extra = {}) {
  if (LIVE.stop) return toast("已紧急停止：先在顶栏恢复运行");
  btn.disabled = true;
  const bar = card.querySelector(".ch-progress > div");
  const body = { nodeId: node.id, channel: kind, ...extra };
  const promptEl = card.querySelector('[data-p="prompt"]');
  const promptText = promptEl ? promptEl.value.trim() : "";
  if (!promptText) { btn.disabled = false; return toast("提示词不能为空：填写描述或启用通用提示词"); }
  body.prompt = promptText; // 输入框所见即所传：一段拼接好的字符串
  if (kind === "flf") {
    const durEl = card.querySelector('[data-p="dur"]');
    body.duration = durEl && String(durEl.value) === "5" ? 5 : 10;
    body.count = 1;
    body.refs = selectedRefs(node); // 参考图只从本节点素材帧集合选（第1张→首帧槽，第2张→尾帧槽）
  }
  let pr;
  try { pr = await api.post("/api/run", body); }
  catch (e) { btn.disabled = false; return toast("提交失败：" + e.message); }
  if (!pr.ok) { btn.disabled = false; return toast("通道拒绝：" + pr.error); }
  const ids = pr.jobs || [];
  // 关键帧类任务：左侧列表插入「生成中」条目（弹窗由 node-view 关闭；完成前条目点击无效）；素材帧任务不入关键帧列表
  const isKeyframe = kind !== "flf" && extra.mode !== "material";
  if (isKeyframe) emit("kfsubmitted", { nodeId: node.id, ids, kind });
  toast(`${labelOf(kind)}已提交（${ids.length} 个真实任务），等待产出…`);
  const res = await waitJobs(ids, bar);
  btn.disabled = false; // 显式恢复：不依赖重渲染时序
  setTimeout(() => bar && (bar.style.width = "0%"), 900);
  if (!res.ok) {
    if (isKeyframe) emit("kfdone", { nodeId: node.id, ids, ok: false });
    return toast(`真实任务失败：${res.error}`);
  }
  await syncFromServer();
  if (isKeyframe) emit("kfdone", { nodeId: node.id, ids, ok: true });
  toast(extra.mode === "material"
    ? `素材帧已入库（+${res.charged.toFixed(2)} 积分 · 自动对齐视频画幅）`
    : `${labelOf(kind)}完成：产出已落盘（+${res.charged.toFixed(2)} 积分 · 用时 ${res.secs}s）`);
}

const labelOf = (kind) => ({ t2i: "文生图", i2i: "图生图", flf: "首尾帧视频" }[kind] || kind);

async function mountLocalImage(n, card, btn) {
  const f = card.querySelector('[data-p="file"]').files[0];
  if (!f) return toast("先选择一张本地图片（png / jpg / webp）");
  if (f.size > 30 * 1024 * 1024) return toast("图片超过 30MB，请压缩后再挂载");
  btn.disabled = true;
  const dataUrl = await new Promise((res, rej) => {
    const rd = new FileReader();
    rd.onload = () => res(rd.result);
    rd.onerror = rej;
    rd.readAsDataURL(f);
  });
  const r = await api.post("/api/mount", { nodeId: n.id, dataUrl });
  btn.disabled = false;
  if (!r.ok) return toast("挂载失败：" + r.error);
  await syncFromServer();
  emit("kfmount", { nodeId: n.id }); // 弹窗关闭（挂载 = 同步完成，无需进度条目）
  toast(`本地图片已挂载为关键帧（${r.assetImage}）· 已追加进关键帧列表`);
}

async function alignFrame(n, card, btn) {
  const res = card.querySelector('[data-p="resolution"]').value;
  const asp = card.querySelector('[data-p="aspect"]').value;
  btn.disabled = true;
  const text = btn.textContent;
  btn.textContent = "对齐中…";
  const r = await api.post("/api/align", { nodeId: n.id, resolution: res, aspect: asp });
  btn.disabled = false;
  btn.textContent = text;
  if (!r.ok) return toast("对齐失败：" + r.error);
  await syncFromServer();
  toast(`关键帧已对齐：${r.from ? r.from + " → " : ""}${r.resolution} · ${r.aspect}（零积分${r.materialsCleared ? ` · 素材帧重置 ${r.materialsCleared} 张` : ""}）`);
}
