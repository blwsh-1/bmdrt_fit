// 出图样式区的 DOM 回归（不需要真浏览器）。
// 当前版本：样式面板已删除，轴/图例参数固化在 figstyle._SCREEN；
// 工具条只留主题/配色/逐条样式/图例位置，颜色只有一个取色器。
// 首次需要 jsdom：npm install --no-save --no-package-lock jsdom
// 跑：node tools/ui_style_test.js
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const html = fs.readFileSync(path.join(__dirname, '..', 'panel', 'panel.html'), 'utf8');
const errors = [];
const dom = new JSDOM(html, {
  runScripts: 'dangerously',
  pretendToBeVisual: true,
  url: 'http://127.0.0.1:8813/',
  beforeParse(win) {
    win.fetch = () => Promise.resolve({
      ok: true, status: 200,
      headers: { get: () => null },
      json: () => Promise.resolve({ ok: true, specs: [], results: [], caps: {} }),
      text: () => Promise.resolve(''),
      blob: () => Promise.resolve({}),
    });
    win.addEventListener('error', e => errors.push(e.message || String(e.error)));
  },
});
const w = dom.window;
const d = w.document;
const $ = id => d.getElementById(id);

let pass = 0, fail = 0;
function ok(cond, name, extra) {
  if (cond) pass++;
  else { fail++; console.log('  FAIL', name, extra === undefined ? '' : extra); }
}

// 1. 「出图样式」面板真的删掉了，只用一条工具条
ok(!$('stylepanel'), '出图样式面板已删除');
ok(!d.querySelector('.stylepanel'), '无 .stylepanel 节点');
['globalStyle', 'saveGlobalStyle', 'loadGlobalStyle', 'color_scope',
 'g_fs', 'g_wmm', 'g_legbg', 'g_c_data'].forEach(id => ok(!$(id), id + ' 控件已移除'));
ok(!/\bglobalStyle\s*\(/.test(html), '前端不再下发 style JSON');
ok(!/style:JSON\.stringify/.test(html), 'plotQuery 无 style 参数');

// 1b. KK 坏点工作台：另有「另存新谱并拟合」按钮，apply 仍只写 mask
ok(!$('ckapply') && $('cksave') && $('ckderive'),
   '重复的坏点按钮已合并为「写入」');
ok(/api\/derive/.test(html) && /api\/derive/.test(
   fs.readFileSync(path.join(__dirname, '..', 'panel', 'server.py'), 'utf8')),
   '前端与服务端都有 derive 接口');
ok(/submitFit\(\[d\.id\]\)/.test(html), '另存后自动拟合新谱');
// 手动填的坏点优先于 KK 建议（ckmask 先解析，kkSug 仅在空时回退）
ok(/let arr=\$\('ckmask'\)\.value\.split/.test(html)
   && /if\(!arr\.length\)arr=kkSug/.test(html),
   '手动坏点优先于 KK 建议');
// 坏点标记：_plot_data 从谱读 mask；KK 重建图标注屏蔽/建议点
const srv = fs.readFileSync(path.join(__dirname, '..', 'panel', 'server.py'), 'utf8');
ok(srv.includes("spec = STATE['spectra'].get(sid) if sid else None")
   && srv.includes("get('mask') or []"),
   '拟合图从谱读取坏点下标画空心圈');
ok(/'已屏蔽 \{len\(idx\)\} 点'/.test(srv), 'KK 重建图标注已屏蔽点');
ok(/leg\.set_in_layout\(bool\(getattr\(leg, '_eis_outside', False\)\)\)/.test(srv),
   '轴外图例参与 tight bbox 不被裁掉');

// 2. 工具条控件齐全且只有一个取色器；主题/配色下拉已移除
['styleid', 'style_model', 'style_color', 'style_hide', 'style_marker',
 'style_ms', 'style_lw', 'style_ls_ny', 'style_ls_drt', 'plottitle',
 'legendx', 'legendy', 'legend_reset', 'legendmap', 'style_apply_all',
 'style_reset', 'style_reset_all', 'stylemsg', 'color_clear_all']
  .forEach(id => ok($(id), id + ' 存在'));
ok(!$('plot_theme') && !$('plot_palette'), '主题/配色下拉已移除');
ok(!/theme:\$\(|palette:\$\(/.test(html), '请求不再下发主题/配色');
ok(d.querySelectorAll('input[type=color]').length === 1, '只剩一个取色器');

// 2b. 自动色固定 okabe_ito，且每条谱不同色
w.eval('results=[{id:"a",name:"a.csv"},{id:"b",name:"b.csv"},{id:"c",name:"c.csv"}]');
const a0 = JSON.parse(w.eval('JSON.stringify(autoStyle(0))'));
const a1 = JSON.parse(w.eval('JSON.stringify(autoStyle(1))'));
const a2 = JSON.parse(w.eval('JSON.stringify(autoStyle(2))'));
ok(a0.color === '#0072B2' && a1.color === '#D55E00' && a2.color === '#009E73',
   '自动色固定 okabe_ito 且逐条不同', [a0.color, a1.color, a2.color]);

// 3. 逐条样式读写：颜色写进当前谱
// results/styleMap 是脚本里的 let 变量，不挂在 window 上，要在页面作用域里注入
w.eval('results=[{id:"a",name:"a.csv"},{id:"b",name:"b.csv"}]; styleMap={};');
$('styleid').innerHTML = '<option value="a">a</option><option value="b">b</option>';
$('styleid').value = 'a';
// 先模拟 loadStyleEditor 记下的 baseline（自动色）
$('style_color').dataset.baseline = '#0072b2';
$('style_color').value = '#123456';
$('style_ms').value = '5';
$('style_lw').value = '2.5';
w.eval('writeStyleEditor()');
const sm = JSON.parse(w.eval('JSON.stringify(styleMap)'));
ok(sm.a && sm.a.color === '#123456', '颜色写入 styleMap.a');
ok(sm.a && sm.a.ms === 5 && sm.a.lw === 2.5, '点大小/线宽写入 styleMap.a');
ok(!sm.b, '未影响其它谱');

// 3a. 只改线宽/点大小时不能顺手写颜色（默认按配色板分色的关键）
w.eval('styleMap={}; results=[{id:"a",name:"a.csv"}]');
$('styleid').innerHTML = '<option value="a">a</option>';
$('styleid').value = 'a';
$('style_color').dataset.baseline = '#0072b2';
$('style_color').value = '#0072B2';
$('style_lw').value = '3';
w.eval('writeStyleEditor()');
const smAuto = JSON.parse(w.eval('JSON.stringify(styleMap)'));
ok(smAuto.a && smAuto.a.lw === 3, '线宽已写入');
ok(!smAuto.a.color, '没碰颜色就不写 color（保持配色板分色）', JSON.stringify(smAuto));

// 3b. 「应用到全部」不能再把同一个颜色钉到每条谱上
w.eval('styleMap={};');
w.eval('results=[{id:"a",name:"a.csv"},{id:"b",name:"b.csv"}]');
$('style_color').dataset.baseline = '#0072b2';
$('style_color').value = '#ff0000';
$('style_apply_all').dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
const sm2 = JSON.parse(w.eval('JSON.stringify(styleMap)'));
ok(!(sm2.a && sm2.a.color) && !(sm2.b && sm2.b.color),
   '应用到全部不写颜色', JSON.stringify(sm2));

// 3c. 「清色」只删颜色，保留其它逐条设置
w.eval('styleMap={a:{color:"#ff0000",ms:6},b:{color:"#ff0000",lw:3}};');
$('color_clear_all').dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
const sm3 = JSON.parse(w.eval('JSON.stringify(styleMap)'));
ok(!sm3.a.color && !sm3.b.color, '清色删掉颜色覆盖', JSON.stringify(sm3));
ok(sm3.a.ms === 6 && sm3.b.lw === 3, '清色保留点大小/线宽');

// 4. 服务端默认 = 截图里的参数（读 figstyle.py 文本，避免加载 matplotlib）
const fsPy = fs.readFileSync(path.join(__dirname, '..', 'panel', 'figstyle.py'), 'utf8');
const screen = fsPy.slice(fsPy.indexOf('_SCREEN = dict'), fsPy.indexOf('# 旧观感'));
[['字号', "'font.size': 12"], ['标题字号', "'axes.titlesize': 14"],
 ['标签字号', "'axes.labelsize': 12"], ['刻度字号', "'xtick.labelsize': 11"],
 ['图例字号', "'legend.fontsize': 9.5"],
 ['刻度朝外', "'xtick.direction': 'out'"], ['上边无刻度', "'xtick.top': False"],
 ['右边无刻度', "'ytick.right': False"], ['次刻度开', "'xtick.minor.visible': True"],
 ['网格关', "'axes.grid': False"]].forEach(([name, pat]) =>
  ok(screen.includes(pat), '默认 ' + name + ' = ' + pat));
ok(fsPy.includes("'legend.framealpha': 0.0"), '图例背景透明');
ok(fsPy.includes("'leghalo': ('float', 2.0)"), '图例描边自动=2.0');

// 5. 点线同色 + Nyquist/对比图合并
const fsSrv = fs.readFileSync(path.join(__dirname, '..', 'panel', 'server.py'), 'utf8');
ok(!/opts\s*=\s*dict\(opts,\s*_dual=True\)/.test(fsSrv), '服务端不再启用点线双色');
ok(!/use\s*=\s*recs\[:1\]/.test(fsSrv), '服务端不再把 Nyquist 截成第一条');
ok(!$('pfit') && $('pcmp') && $('pcmp').textContent.trim() === 'Nyquist',
   'Nyquist 按钮已合并且改名');
ok(!/show\('fit'\)/.test(html), '前端不再调用 fit 图种');

// 5a. 多条谱时改「数据」只改样式、不动出图勾选
w.eval('checkedIds.clear(); ["a","b","c"].forEach(x=>checkedIds.add(x)); results=[{id:"a",name:"a.csv"},{id:"b",name:"b.csv"},{id:"c",name:"c.csv"}]');
$('styleid').innerHTML = '<option value="a">a</option><option value="b">b</option><option value="c">c</option>';
$('styleid').value = 'b';
$('styleid').dispatchEvent(new w.Event('change', { bubbles: true }));
let picked = JSON.parse(w.eval('JSON.stringify(Array.from(checkedIds))'));
ok(picked.length === 3 && picked.includes('a') && picked.includes('c'),
   '多条谱时改「数据」不缩小出图勾选', picked);

// 5b. 只有一条谱时改「数据」= 切换当前显示哪条谱
w.eval('checkedIds.clear(); checkedIds.add("a")');
$('styleid').value = 'c';
$('styleid').dispatchEvent(new w.Event('change', { bubbles: true }));
picked = JSON.parse(w.eval('JSON.stringify(Array.from(checkedIds))'));
ok(picked.length === 1 && picked[0] === 'c',
   '单条谱时「数据」可切换显示的谱', picked);

// 5c. 一条都没勾时，切到谁就勾谁（空勾选状态下切换也能出图）
w.eval('checkedIds.clear()');
$('styleid').value = 'b';
$('styleid').dispatchEvent(new w.Event('change', { bubbles: true }));
picked = JSON.parse(w.eval('JSON.stringify(Array.from(checkedIds))'));
ok(picked.length === 1 && picked[0] === 'b',
   '零勾选时「数据」切换即勾上该谱', picked);

// 6. KK 建议坏点明细：按残差排序、默认全不选、勾选写回坏点框
ok(/function renderSugTable\(d\)/.test(html), '有明细表渲染函数');
ok(/d\.combo\[b\]|data\.combo\[b\]/.test(html), '按组合残差降序');
ok(!/ckapply/.test(html), '「应用所选坏点」按钮已删除');
ok(!/setMask\(id,kkSug/.test(html), '不再一键写入全部 KK 建议');
ok(/勾选即填入左侧「坏点」框/.test(html), '明细勾选写回坏点框的说明');
ok(/cb\.checked=false/.test(html), '清除坏点时清空勾选');
// 用真实 KK 数据跑一遍渲染：最差的点排第一；表格默认全不选
w.renderSugTable({
  suggested: [7, 8, 53, 54, 55], mask: [],
  f: [0, 0, 0, 0, 0, 0, 0, 23320.31, 18867.19, 0, 0, 0, 0, 0, 0, 0,
      0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
      0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
  res_re: Array(56).fill(0), res_im: Array(56).fill(0),
  combo: (() => { const a = Array(56).fill(0);
    a[7] = 0.1155; a[8] = 0.0861; a[53] = 0.0882;
    a[54] = 0.1162; a[55] = 0.1817; return a; })(),
});
const rows = [...d.querySelectorAll('#sugtable tbody tr')];
ok(rows.length === 5, '明细表列出全部 5 个建议点', rows.length);
ok(rows[0].querySelector('td:nth-child(2)').textContent === '55',
   '残差最大的 55 排第一', rows[0].textContent);
ok(rows[0].querySelector('td:nth-child(6)').textContent === '18.17%',
   '显示组合残差数值', rows[0].textContent);
ok(d.querySelectorAll('.sugpick:checked').length === 0, '默认全不选');
const cb55 = rows[0].querySelector('.sugpick');
cb55.checked = true; cb55.dispatchEvent(new w.Event('change', { bubbles: true }));
ok($('ckmask').value === '55', '勾选后写入坏点框', $('ckmask').value);

// 7. 拟合进度条：真进度 + 假进度兜底
ok($('prog') && $('progtxt') && $('progpct'), '进度条与百分比元素齐全');
ok(/function startFitFake/.test(html) && /function stopFitFake/.test(html),
   '有假进度启动/停止');
ok(!/fitstripe|\.busy/.test(html), '没有流动条纹/动画');
ok(/fitCap=slow\?70:90/.test(html) && /slow\?0\.18:0\.5/.test(html),
   'bmdrt 爬升更慢、上限更低（70% / 0.18%）');
ok(/slow\?900:400/.test(html), 'bmdrt 更新间隔更长（900ms）');
ok(/if\(real>fitPct\)setFitBar\(real\)/.test(html), '真进度覆盖假进度');
ok(/startFitFake\(engine\)/.test(html), '提交时按引擎启动进度');
w.setFitBar(37);
ok($('prog').style.width === '37%' && $('progpct').textContent === '37%',
   'setFitBar 同步宽度与百分比', [$('prog').style.width, $('progpct').textContent]);
w.stopFitFake();w.setFitBar(0);

// 8. 候选页排序选择：默认残差，可切到与拟合页模型下拉一致的顺序
ok($('candsort') && $('candsort').options.length === 6, '候选页有 6 种排序');
ok($('candsort').options[0].value === 'rwp', '默认按加权残差');
ok($('candsort').options[1].value === 'sel'
   && /采纳优先 · BIC 递进/.test($('candsort').options[1].textContent),
   '第二项默认名「采纳优先 · BIC 递进」');
ok(/sel_metric/.test(html) && /options\[1\]\.textContent='采纳优先 · '\+m/.test(html),
   '排序项按引擎口径动态改名（BIC/ELPD/RMSE）');
ok(/function candPaint/.test(html) && /a\.sel_order\?\?1e6/.test(html),
   'candPaint 支持按 sel_order 排');
ok(/candsort'\).onchange=\(\)=>candPaint/.test(html), '切换排序即时重绘');
ok(/r\['sel_order'\] = sel_pos\.get/.test(
   fs.readFileSync(path.join(__dirname, '..', 'panel', 'server.py'), 'utf8')),
   '服务端返回 sel_order');

// 9. 新手指引条已删除；bmdrt 全自动档可手动选 V / n/a 族，默认自动判族
ok(!$('qs-work') && !/\.quickstart/.test(html), '新手指引条与样式已删除');
ok(!/qs-work/.test(html), '无 qs-work 残留引用');
ok(/BMD_MIX', label:'自动判族 · V \+ 并联（默认）'/.test(html),
   'bmdrt 默认跨族自动判族');
ok(/key:'BMD_V', label:'仅 V 族/.test(html)
   && /key:'BMD_NA', label:'仅 n\/a 族/.test(html),
   'bmdrt 档可手动限定 V 或 n/a 族');
ok(!/pickbox'\)\.classList\.toggle\('hide',full/.test(html)
   && !/colpick'\)\.classList\.toggle\('hide'/.test(html),
   'bmdrt 档不再隐藏电路族区块');
ok(!/族\/候选都不用选/.test(html), '引擎说明不再写"都不用选"');

console.log(`\n${pass} passed, ${fail} failed, ${errors.length} page errors`);
if (errors.length) console.log(errors.slice(0, 5).join('\n'));
process.exit(fail || errors.length ? 1 : 0);
