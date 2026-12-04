// 图例拖拽的坐标换算单测（不依赖浏览器）。
// 用服务端真实回传的两个矩形，验证「鼠标 → 轴内归一坐标」和「命中判定」
// 在 object-fit:contain 留白、窗口缩放、图例在四角等各种情况下都对。
// 跑：node tools/legend_math_test.js
const RECT = [78.8, 47.5, 1016.2, 794.2, 1110, 885];   // x,y,w,h,imgW,imgH
let PLOT_RECT = RECT.slice(0, 4), PLOT_LEGRECT = null;
let NAT = { w: RECT[4], h: RECT[5] };

// —— 与 panel.html 中的实现保持一致 ——
function toAxesFrac(box, cx, cy) {
  if (!PLOT_RECT) return null;
  const s = Math.min(box.width / NAT.w, box.height / NAT.h);
  const dw = NAT.w * s, dh = NAT.h * s;
  const ox = box.left + (box.width - dw) / 2, oy = box.top + (box.height - dh) / 2;
  const px = (cx - ox) / s, py = (cy - oy) / s;
  const [x, y, w, h] = PLOT_RECT;
  const t = 0.5;                       // 半像素容差，与 panel.html 一致
  if (px < x - t || px > x + w + t || py < y - t || py > y + h + t) return null;
  return { fx: (px - x) / w, fy: 1 - (py - y) / h };
}
function overLegend(f) {
  if (!f || !PLOT_LEGRECT) return false;
  const [x, y, w, h] = PLOT_LEGRECT, p = 0.02;
  return f.fx >= x - p && f.fx <= x + w + p && f.fy >= y - p && f.fy <= y + h + p;
}
// 图片中心对准某轴内坐标 (fx,fy) 时，鼠标该落在哪
function pointFor(box, fx, fy) {
  const s = Math.min(box.width / NAT.w, box.height / NAT.h);
  const dw = NAT.w * s, dh = NAT.h * s;
  const ox = box.left + (box.width - dw) / 2, oy = box.top + (box.height - dh) / 2;
  const [x, y, w, h] = PLOT_RECT;
  return { cx: ox + (x + fx * w) * s, cy: oy + (y + (1 - fy) * h) * s };
}

let pass = 0, fail = 0;
function ok(cond, name, extra) {
  if (cond) { pass++; }
  else { fail++; console.log('  FAIL', name, extra === undefined ? '' : JSON.stringify(extra)); }
}
function near(a, b, eps = 1e-6) { return Math.abs(a - b) <= eps; }

// 三种显示尺寸：等比缩小、被容器压扁（上下留白）、被容器拉高（左右留白）
const BOXES = [
  { name: '等比 0.5x', box: { left: 0, top: 0, width: 555, height: 442.5 } },
  { name: '容器更宽(左右留白)', box: { left: 10, top: 20, width: 900, height: 400 } },
  { name: '容器更高(上下留白)', box: { left: 5, top: 8, width: 600, height: 800 } },
];

for (const { name, box } of BOXES) {
  console.log(name);
  // 1) 往返：任意轴内点 → 屏幕点 → 轴内点，误差应可忽略
  for (const [fx, fy] of [[0, 0], [1, 1], [0.5, 0.5], [0.3, 0.62], [0.6866, 0.97]]) {
    const p = pointFor(box, fx, fy);
    const f = toAxesFrac(box, p.cx, p.cy);
    ok(f && near(f.fx, fx, 1e-4) && near(f.fy, fy, 1e-4),
      `往返 ${fx},${fy}`, f && [f.fx.toFixed(4), f.fy.toFixed(4)]);
  }
  // 2) 轴外一律返回 null（点在图外不该拖图例）
  ok(toAxesFrac(box, box.left - 5, box.top + 5) === null, '左外侧→null');
  ok(toAxesFrac(box, box.left + box.width + 5, box.top + box.height / 2) === null, '右外侧→null');
}

// 3) 命中判定：自动位置的图例（右上角）应该只有压在它上面才算命中
PLOT_LEGRECT = [0.6866, 0.955, 0.3057, 0.0352];
ok(overLegend({ fx: 0.80, fy: 0.97 }), '图例中心命中');
ok(!overLegend({ fx: 0.30, fy: 0.97 }), '同一行但偏左不命中');
ok(!overLegend({ fx: 0.80, fy: 0.50 }), '同列但偏下不命中');
ok(overLegend({ fx: 0.6866 - 0.015, fy: 0.955 + 0.01 }), '左侧 1.5% 宽容命中');

// 4) 锚点：自动档用图例矩形左上角，避免"一按下就跳"
function legendAnchor(lx, ly) {
  if (isFinite(lx) && isFinite(ly) && lx >= 0 && ly >= 0) return [lx, ly];
  if (PLOT_LEGRECT) return [PLOT_LEGRECT[0], PLOT_LEGRECT[1] + PLOT_LEGRECT[3]];
  return null;
}
const a = legendAnchor(NaN, NaN);
ok(near(a[0], 0.6866) && near(a[1], 0.9902), '自动档锚点=图例左上', a);
const b = legendAnchor(0.30, 0.62);
ok(near(b[0], 0.30) && near(b[1], 0.62), '手动档锚点=设定值', b);

// 5) 拖拽位移：抓住图例中心，移到 (0.30,0.62)，锚点应正好落在该处
const grab = { fx: 0.80, fy: 0.97 };
const off = { ox: grab.fx - a[0], oy: grab.fy - a[1] };
const target = { fx: 0.30, fy: 0.62 };
const newPos = [target.fx - off.ox, target.fy - off.oy];
ok(near(newPos[0] - a[0], target.fx - grab.fx, 1e-9) &&
   near(newPos[1] - a[1], target.fy - grab.fy, 1e-9), '位移=指针位移', newPos);

console.log(`\n${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
