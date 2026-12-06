/* modals —— 三个弹窗：开插槽（真实首尾帧预览）· 新建根节点 · 级联删除二次确认 */
"use strict";

import { $, state, api, toast, escapeHtml, getNode, childrenOf, isRoot, syncFromServer, select } from "./core.js";
import { frameDataURL } from "./scene.js";

/* ── 通用开关 ── */
function openMask(id) { $("#" + id)?.classList.remove("hidden"); }
function closeMask(id) { $("#" + id)?.classList.add("hidden"); }

/* ═══ 开插槽 ═══ */
let addParent = null;
let previewToken = 0;

export function openAddModal(parent) {
  if (!parent) return toast("先选中一个节点（插槽只能开在父序列内）");
  addParent = parent;
  openMask("mask-add");
  openMask("modal-add");
  const kids = childrenOf(parent.id);
  $("#add-parent-info").innerHTML =
    `父节点：<b style="color:#e8e8f0">${escapeHtml(parent.name)}</b> · 序列 0–${parent.duration.toFixed(1)}s` +
    (kids.length ? `<br>已有插槽：${kids.map((k) => `${k.slot.start}–${k.slot.end}s`).join("，")}（同级不交叉）` : "<br>暂无子插槽");
  const s1 = $("#slot-start"), s2 = $("#slot-end");
  s1.max = parent.duration; s2.max = parent.duration;
  s1.value = Math.min(2, Math.max(0, parent.duration - 1)).toFixed(1);
  s2.value = Math.min(5, parent.duration).toFixed(1);
  $("#add-name").value = "";
  s1.oninput = updateSlotPreview;
  s2.oninput = updateSlotPreview;
  updateSlotPreview();
  setTimeout(() => $("#add-name").focus(), 30);
}

function slotValidation() {
  if (!addParent) return { ok: false, msg: "未选择父节点" };
  const s = parseFloat($("#slot-start").value), e = parseFloat($("#slot-end").value);
  if (isNaN(s) || isNaN(e)) return { ok: false, msg: "请输入起止时间（秒）" };
  if (s < 0 || e > addParent.duration + 1e-6) return { ok: false, msg: `范围须在 0–${addParent.duration.toFixed(1)}s 内` };
  if (e <= s) return { ok: false, msg: "终点须大于起点（插槽不能为 0 或负长）" };
  if (e - s < 0.5) return { ok: false, msg: "插槽至少 0.5s（工艺下限：2–5s 观感最佳）" };
  for (const k of childrenOf(addParent.id)) {
    if (s < k.slot.end - 1e-6 && e > k.slot.start + 1e-6)
      return { ok: false, msg: `与已有插槽 ${k.slot.start.toFixed(1)}–${k.slot.end.toFixed(1)}s 交叉（同级插槽不能交叉；要覆盖请先删旧插槽）` };
  }
  return { ok: true, msg: `有效插槽 ${(e - s).toFixed(1)}s · 子节点 = 父关键帧的一次「关键帧派生」（镜头变化，如 笔尖特写 / 专注·脸部特写）`, s, e };
}

function updateSlotPreview() {
  const v = slotValidation();
  const hint = $("#slot-hint");
  hint.textContent = v.msg;
  hint.className = "drawer-note " + (v.ok ? "ok" : "err");
  $("#btn-confirm-add").disabled = !v.ok;
  const firstImg = $("#slot-first-img"), lastImg = $("#slot-last-img");
  // 不合法时保留上一帧并变暗（清空 src 会出现破图闪烁）
  firstImg.classList.toggle("dim", !v.ok);
  lastImg.classList.toggle("dim", !v.ok);
  if (!v.ok) {
    $("#slot-first-cap").textContent = "插槽非法 · 预览冻结";
    $("#slot-last-cap").textContent = "插槽非法 · 预览冻结";
    return;
  }
  const token = ++previewToken;
  if ((addParent.clips || []).length) {
    // 父已有成片：真实归化抽帧仅作插槽定位示意（子关键帧不再引用这些帧）
    $("#slot-first-cap").textContent = `父序列 ${v.s}s 帧（仅定位示意）`;
    $("#slot-last-cap").textContent = `父序列 ${v.e}s 帧（仅定位示意）`;
    Promise.all([
      api.post("/api/at-frame", { nodeId: addParent.id, t: v.s }),
      api.post("/api/at-frame", { nodeId: addParent.id, t: Math.max(0, v.e - 0.05) }),
    ]).then(([r1, r2]) => {
      if (token !== previewToken || !addParent) return;
      if (r1.ok) firstImg.src = `/data/${r1.file}?v=${addParent.clips.length}`;
      if (r2.ok) lastImg.src = `/data/${r2.file}?v=${addParent.clips.length}`;
    }).catch(() => {});
  } else {
    // 父尚无成片：预演画布（非成片）
    $("#slot-first-cap").textContent = "预演 · 父序列首帧（未产出）";
    $("#slot-last-cap").textContent = "预演 · 父序列尾帧（未产出）";
    firstImg.src = frameDataURL(addParent, v.s);
    lastImg.src = frameDataURL(addParent, v.e);
  }
}

async function confirmAdd() {
  const v = slotValidation();
  if (!v.ok || !addParent) return;
  const parent = addParent;
  const name = $("#add-name").value.trim() || `节点 ${state.nodes.length + 1}`;
  const r = await api.post("/api/child", { parentId: parent.id, name, slotStart: v.s, slotEnd: v.e });
  if (!r.ok) return toast("创建失败：" + r.error);
  closeAddModal();
  await syncFromServer();
  select(r.node.id);
  toast(`已创建子节点「${name}」（插槽 ${v.s}–${v.e}s；子关键帧只能经「关键帧派生」生成）`);
}

export function closeAddModal() {
  closeMask("mask-add");
  closeMask("modal-add");
  addParent = null;
  previewToken++;
}

/* ═══ 新建根节点 ═══ */
export function openRootModal() {
  $("#root-name").value = "";
  openMask("mask-root");
  openMask("modal-root");
  setTimeout(() => $("#root-name").focus(), 30);
}

function closeRootModal() {
  closeMask("mask-root");
  closeMask("modal-root");
}

async function confirmRoot() {
  const name = $("#root-name").value.trim() || "自习室·根";
  const duration = Math.max(1, +$("#root-duration").value || 25);
  const r = await api.post("/api/boot", { name, duration });
  if (!r.ok) return toast("创建失败：" + r.error);
  closeRootModal();
  await syncFromServer();
  select(r.node.id);
  toast(`根节点「${name}」已建立（${duration}s）：关键帧 = 文生图 / 本地挂载，素材帧 = 图生图，视频参考图从素材帧集合选`);
}

/* ═══ 级联删除（二次确认） ═══ */
let delTargetId = null;

function collectSubtree(id) {
  const out = [getNode(id)];
  for (const k of childrenOf(id)) out.push(...collectSubtree(k.id));
  return out.filter(Boolean);
}

export function requestDelete(id) {
  const n = getNode(id);
  if (!n) return toast("先选中一个节点");
  delTargetId = id;
  const sub = collectSubtree(id);
  $("#del-info").innerHTML = isRoot(n)
    ? `即将删除整棵树「<b style="color:#ffb0b0">${escapeHtml(n.name)}</b>」：根节点 + ${sub.length - 1} 个后代，共 ${sub.length} 个节点；该树的全局参数、通道配置与合成序列一并移除。<br><br>此操作不可撤销，请确认。`
    : `即将删除节点「<b style="color:#ffb0b0">${escapeHtml(n.name)}</b>」（插槽 ${n.slot.start.toFixed(1)}–${n.slot.end.toFixed(1)}s）及其后代 ${sub.length - 1} 个（共 ${sub.length} 个节点）。<br><br>此操作不可撤销，请确认。`;
  openMask("mask-del");
  openMask("modal-del");
}

function closeDelModal() {
  delTargetId = null;
  closeMask("mask-del");
  closeMask("modal-del");
}

async function confirmDelete() {
  const n = getNode(delTargetId);
  if (!n) return closeDelModal();
  const r = await api.post("/api/delete", { nodeId: n.id });
  closeDelModal();
  if (!r.ok) return toast("删除失败：" + r.error);
  if (state.currentView === "node") state.currentView = "global";
  await syncFromServer();
  toast(`节点「${n.name}」已删除（共 ${r.deleted.length} 个节点）`);
}

/* ═══ 装配 ═══ */
export function initModals() {
  $("#btn-close-add")?.addEventListener("click", closeAddModal);
  $("#add-name")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !$("#btn-confirm-add").disabled) confirmAdd();
  });
  $("#mask-add")?.addEventListener("click", closeAddModal);
  $("#btn-cancel-add")?.addEventListener("click", closeAddModal);
  $("#btn-confirm-add")?.addEventListener("click", confirmAdd);

  $("#btn-close-root")?.addEventListener("click", closeRootModal);
  $("#mask-root")?.addEventListener("click", closeRootModal);
  $("#btn-cancel-root")?.addEventListener("click", closeRootModal);
  $("#btn-confirm-root")?.addEventListener("click", confirmRoot);
  $("#root-name")?.addEventListener("keydown", (e) => { if (e.key === "Enter") confirmRoot(); });

  $("#btn-close-del")?.addEventListener("click", closeDelModal);
  $("#mask-del")?.addEventListener("click", closeDelModal);
  $("#btn-cancel-del")?.addEventListener("click", closeDelModal);
  $("#btn-confirm-del")?.addEventListener("click", confirmDelete);

  $("#btn-node-del")?.addEventListener("click", () => requestDelete(state.selectedId));
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!$("#modal-add")?.classList.contains("hidden")) closeAddModal();
    else if (!$("#modal-root")?.classList.contains("hidden")) closeRootModal();
    else if (!$("#modal-del")?.classList.contains("hidden")) closeDelModal();
  });
}
