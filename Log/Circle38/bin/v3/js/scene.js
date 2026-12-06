/* scene —— 缺成片时的“预演”画布：按节点种子绘制示意画面（永不当成片展示） */
"use strict";

export function drawScene(ctx, w, h, node, t) {
  const seed = node ? node.seed || 0 : 0;
  const hue = (seed * 53 + t * 24) % 360;
  const g = ctx.createLinearGradient(0, 0, w, h);
  g.addColorStop(0, `hsl(${hue}, 34%, 20%)`);
  g.addColorStop(0.55, `hsl(${(hue + 40) % 360}, 30%, 13%)`);
  g.addColorStop(1, `hsl(${(hue + 90) % 360}, 26%, 9%)`);
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, w, h);
  const glow = ctx.createRadialGradient(w * 0.78, h * 0.3, 4, w * 0.78, h * 0.3, w * 0.5);
  glow.addColorStop(0, "rgba(255,240,200,.16)");
  glow.addColorStop(1, "rgba(255,240,200,0)");
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, w, h);
  ctx.strokeStyle = "rgba(255,255,255,.05)";
  ctx.lineWidth = 1;
  for (let x = 0; x < w; x += w / 12) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke(); }
  for (let y = 0; y < h; y += h / 7) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke(); }
  ctx.fillStyle = "rgba(255,255,255,.10)";
  ctx.beginPath();
  ctx.ellipse(w * 0.38, h * 0.46, w * 0.09, h * 0.16, 0, 0, Math.PI * 2);
  ctx.fill();
  ctx.beginPath();
  ctx.ellipse(w * 0.38, h * 0.92, w * 0.22, h * 0.22, 0, 0, Math.PI * 2);
  ctx.fill();
  const name = node ? node.name : "空";
  ctx.fillStyle = "rgba(255,255,255,.85)";
  ctx.font = `600 ${Math.max(11, w * 0.028)}px "Microsoft YaHei", sans-serif`;
  ctx.textAlign = "left";
  ctx.fillText(`${name}`, w * 0.04, h * 0.12);
  ctx.fillStyle = "rgba(255,255,255,.5)";
  ctx.font = `${Math.max(10, w * 0.022)}px Consolas, monospace`;
  ctx.fillText(`t = ${(t ?? 0).toFixed(2)}s · 预演（非成片）`, w * 0.04, h * 0.12 + Math.max(14, w * 0.036));
  if (node && node.slot) {
    ctx.fillStyle = "rgba(229,181,92,.75)";
    ctx.font = `${Math.max(9, w * 0.02)}px Consolas, monospace`;
    ctx.fillText(`插槽 ${node.slot.start.toFixed(1)}–${node.slot.end.toFixed(1)}s`, w * 0.04, h - h * 0.06);
  }
}

export function frameDataURL(node, t, w = 288, h = 162) {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  drawScene(c.getContext("2d"), w, h, node, t);
  return c.toDataURL("image/png");
}
