// T16：把 panel.html 里真实的结果行/样式下拉模板抽出来，用恶意字段渲染一遍，
// 检查输出里没有可执行的 HTML。测的是文件里的原字符串，不是重写的副本。
// 用法：node tests_review/_t16fix.js
const fs = require('fs');
const path = require('path');

// 可传参指定 panel.html（用于跑修复前版本做对照）
const target = process.argv[2] || path.join(__dirname, '..', 'panel', 'panel.html');
const html = fs.readFileSync(target, 'utf8');
console.log('目标文件：' + target);

// ---- 唯一 esc 实现 ----
const escSrc = html.match(/function esc\(s\)\{[^\n]*\}/g) || [];
if (escSrc.length === 0) {
  console.log('静态检查：找不到 function esc');
  process.exit(1);
}
if (escSrc.length > 1) {
  // 浏览器里靠函数提升由最后一份生效；对照旧版本时按同样规则取最后一份，
  // 但把"定义了多份"本身记为缺陷。
  console.log(`静态检查：function esc 定义了 ${escSrc.length} 份（应为 1）`);
}
const esc = eval('(' + escSrc[escSrc.length - 1].replace('function esc', 'function') + ')');

// ---- 模板字面量扫描器：正确处理 ${} 嵌套与内层反引号 ----
function readTemplate(s, start) {
  let i = start + 1, depth = 0;
  while (i < s.length) {
    const ch = s[i];
    if (ch === '\\') { i += 2; continue; }
    if (depth === 0 && ch === '`') return { tpl: s.slice(start, i + 1), end: i };
    if (ch === '$' && s[i + 1] === '{') { depth++; i += 2; continue; }
    if (depth > 0 && ch === '}') { depth--; i++; continue; }
    if (depth > 0 && ch === '`') { i = readTemplate(s, i).end + 1; continue; }
    i++;
  }
  throw new Error('模板未闭合');
}

function templateAround(marker) {
  // 标记在模板字面量**内部**，所以要往回找最近的那个反引号（开引号）
  const i = html.indexOf(marker);
  if (i < 0) throw new Error('找不到标记：' + marker);
  const start = html.lastIndexOf('`', i);
  if (start < 0) throw new Error('标记前没有反引号：' + marker);
  return readTemplate(html, start).tpl;
}

const EVIL = '<img src=x onerror=alert(1)>';
const r = {
  id: EVIL, name: EVIL, chosen: EVIL, reason: EVIL,
  potential_V: EVIL, current_mA: EVIL, Rs_hf: EVIL, Rpol: EVIL, f_peak: EVIL,
  fits: [], adopt: null, stale: '', worst_se: { name: EVIL, pct: EVIL },
};
const ctx = {
  esc, r, f: {}, stale: '', ad: null, adTip: '',
  checkedIds: new Set(), resExpanded: new Set(), results: [r],
  NAME_LABEL: {}, rankCell: () => '', modelTip: () => '',
};

function run(name, tpl) {
  const fn = new Function(...Object.keys(ctx), 'return ' + tpl + ';');
  const out = fn(...Object.values(ctx));
  const bad = out.includes('<img');
  console.log(`[${name}] 长度=${out.length} 含可执行 <img>=${bad}`);
  console.log('  片段：' + out.slice(0, 200).replace(/\n/g, ' '));
  return !bad && out.includes('&lt;img');
}

function tryRun(name, markers) {
  for (const mk of markers) {
    try { return run(name, templateAround(mk)); } catch (e) { /* 换下一个标记 */ }
  }
  console.log(`[${name}] 定位不到模板（标记都不存在）`);
  return false;
}
const okRow = tryRun('结果行', ['<tr data-id=']);
const okOpt = tryRun('样式下拉', ['<option value="${esc(r.id)}"', '<option value=']);

// ---- 静态：用户可控字段的插值必须包在 esc() 里 ----
// 只查 HTML 汇（innerHTML 模板）里的；pw.title=... 这类属性赋值不算。
const sinks = [];
const re = /\$\{([^{}]*\b(?:r|s|d)\.(?:name|id|reason|chosen|condition)\b[^{}]*)\}/g;
let m;
while ((m = re.exec(html))) {
  const expr = m[1].trim();
  const wrapped = /^esc\(/.test(expr) || /^esc\(/.test(expr.replace(/^\(/, ''));
  if (!wrapped) {
    const lineNo = html.slice(0, m.index).split('\n').length;
    const line = html.split('\n')[lineNo - 1] || '';
    // 非 HTML 汇可以放过：Set 查找（结果不输出）、DOM 属性赋值、textContent
    if (/\.has\(/.test(expr)) continue;
    if (/\.title\s*=/.test(line)) continue;
    if (/\b(msg|ckMsg)\(/.test(line)) continue;
    sinks.push({ lineNo, expr });
  }
}
console.log('\n未转义的 HTML 插值：' + (sinks.length ? JSON.stringify(sinks, null, 1) : '无'));

const ok = okRow && okOpt && sinks.length === 0 && escSrc.length === 1;
console.log('\n结论：' + (ok ? '通过' : '失败'));
process.exit(ok ? 0 : 1);
