#!/usr/bin/env node
/* ============================================================================
 * check-ui-consistency.mjs — 结构复用门禁（plan-ui-consistency-2026-11-19）
 *
 * 锁一条结构不变量：列表行的「描边浮起选中态」(蓝边 + raised 底色) 全仓恰好一处实现，
 * 且选择器必须正好是 .is-active（无前缀）。三个页面（会话列表 / 知识库侧栏 / 文档列表）
 * 共用它，杜绝 2026-11-19 审计发现的「同一套声明逐字复制三份」漂移。
 *
 * 脆断言：只锁结构，不锁渲染（渲染属 CDP 截图判据）。遵循 AGENTS.md 观测面规矩第8条：
 *   ① 真面参与判决——扫真实 base.css，找不到/多于一处即红；
 *   ② 合成违规能咬——内置「多一份 .rogue.is-active 声明」喂同一判定，期望判红，
 *      否则门禁自身瞎（报 SELF_TEST_FAIL）。
 * ==========================================================================*/
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const WEB = join(dirname(fileURLToPath(import.meta.url)), '..');
const basePath = join(WEB, 'src/styles/base.css');
const readText = (p) => readFileSync(p, 'utf8').replace(/\r\n/g, '\n');
const base = readText(basePath);

/** 判定函数：返回 selector 列表——声明体同时含蓝边 + raised 底色的规则块。 */
function findSelectStateBlocks(css) {
  const out = [];
  // 先剥 CSS 注释（/* ... */）：注释里提到 .is-active 不是选择器本身，
  // 同 check-tokens 断言1 的全文扫坑——不剥会把注释文本当选择器，误报前缀化。
  const clean = css.replace(/\/\*[\s\S]*?\*\//g, '');
  const re = /([^{}]+)\{([^{}]+)\}/g;
  for (const m of clean.matchAll(re)) {
    const selector = m[1].trim().replace(/\s+/g, ' ');
    const body = m[2];
    if (/border-color\s*:\s*var\(--ry-primary\)/.test(body)
      && /background\s*:\s*var\(--bg-raised\)/.test(body)) {
      out.push(selector);
    }
  }
  return out;
}

const fail = [];
const blocks = findSelectStateBlocks(base);

// ① 真面判决：恰好一处，且选择器正好是 .is-active
if (blocks.length !== 1) {
  fail.push(`描边浮起选中态声明块应恰好 1 处，实际 ${blocks.length} 处：${JSON.stringify(blocks)}`);
} else if (blocks[0] !== '.is-active') {
  fail.push(`唯一选中态选择器应是 '.is-active'，实际 '${blocks[0]}'（前缀化=又在复制一份）`);
}

// ② 合成反证：用**固定的最小样本**（不依赖当前 base，避免真面被污染时连带误判），
//    样本含一份合法 .is-active + 一份违规 .rogue.is-active，喂同一判定必须判出 2 处才算能咬。
const SYNTHETIC = [
  '.is-active { border-color: var(--ry-primary); background: var(--bg-raised); }',
  '.rogue.is-active { border-color: var(--ry-primary); background: var(--bg-raised); }',
].join('\n');
const syntheticBlocks = findSelectStateBlocks(SYNTHETIC);
if (syntheticBlocks.length !== 2) {
  fail.push(`SELF_TEST_FAIL: 合成违规应判出 2 处，实际 ${syntheticBlocks.length}——门禁瞎了`);
}

/* ---- R5c：图片预览弹层的无障碍结构齿 ----
 * 行为（Escape 真关闭 / 焦点真锁）属 CDP harness，本机不常驻；这里只锁结构不变量：
 * role=dialog + aria-modal + Escape 处理 + 关闭后焦点归还。合成违规必须被咬。 */
const dialogPath = join(WEB, 'src/components/ImageStrip.vue');
const dialogText = readText(dialogPath);
const A11Y_CHECKS = [
  ['role="dialog"', /role="dialog"/],
  ['aria-modal="true"', /aria-modal="true"/],
  ['Escape 关闭', /event\.key === 'Escape'/],
  ['焦点锁（Tab 处理）', /event\.key !== 'Tab'/],
  ['关闭后焦点归还触发按钮', /lastTrigger\?\.focus\(\)/],
];
const a11yMissing = (src) => A11Y_CHECKS.filter(([, re]) => !re.test(src)).map(([name]) => name);
const a11yMiss = a11yMissing(dialogText);
if (a11yMiss.length) fail.push(`弹层无障碍结构缺项（ImageStrip.vue）：${a11yMiss.join('、')}`);
const SYN_BAD_DIALOG = '<div role="dialog" aria-label="预览"><img /></div>';
if (a11yMissing(SYN_BAD_DIALOG).length === 0) fail.push('SELF_TEST_FAIL: 合成违规弹层（缺 aria-modal/Escape/焦点锁）未被判红——无障碍齿瞎了');

/* ---- 审核修复批次的结构齿（只锁结构不锁渲染；每条真面判决 + 合成违规能咬）----
 * 这批 bug 全是「门禁绿但交互错」：状态迁移已由 verify-sse.mjs §J 行为锁覆盖，
 * 这里锁的是模板/CSS 形状——按钮在不在宽屏可见、提示能不能点、依赖方向有没有回头。 */
const readRel = (rel) => readText(join(WEB, rel));
const evidenceText = readRel('src/components/EvidenceList.vue');
const timelineText = readRel('src/components/Timeline.vue');
const tasksApiText = readRel('src/api/tasks.ts');
const conversationsText = readRel('src/stores/conversations.ts');

/** detector(真面) 必须 true；detector(合成违规) 必须 false，否则门自己瞎（观测面规矩第 8 条）。 */
function gate(label, detector, real, bad) {
  if (!detector(real)) fail.push(`${label}：真面未通过`);
  if (detector(bad)) fail.push(`SELF_TEST_FAIL: ${label} 合成违规未被判红——齿瞎了`);
}

const tlToggleWide = (css) => {
  const clean = css.replace(/\/\*[\s\S]*?\*\//g, '');
  const m = clean.match(/\.tl-toggle\s*\{([^}]*)\}/);
  return m !== null && /display\s*:\s*inline-flex/.test(m[1]) && !/display\s*:\s*none/.test(m[1]);
};
gate('P0-1 .tl-toggle 基础规则宽屏可见', tlToggleWide, base,
  '.tl-toggle { display: none; justify-self: start; }');

const evClickable = (src) => /class="[^"]*ev-collapsed[^"]*"[\s\S]{0,120}@click="expandEvidence"/.test(src);
gate('P0-3 证据折叠提示可点击展开', evClickable, evidenceText,
  '<p class="hint ev-collapsed">已收集 3 条证据（点开查看片段）。</p>');

const genGuard = (src) => /const sessionId = currentId\.value/.test(src)
  && /currentId\.value === sessionId/.test(src);
gate('P1-5 loadTasks 有会话代次校验', genGuard, conversationsText,
  'async function loadTasks(){ taskList.value = await listSessionTasks(token, currentId.value) }');

const manualGuard = (src) => /clearTimeout\(collapseTimer\)/.test(src)
  && /!busy\.value && !manualOpen\.value/.test(src);
gate('P1-7 收敛定时器检查手动展开', manualGuard, timelineText,
  'setTimeout(() => { if (!busy.value) collapsed.value = true }, 300)');

const importsSession = (src) => /from\s+['"][^'"]*stores\/session/.test(src);
gate('P2-10 tasks.ts 不 import session store', (s) => !importsSession(s), tasksApiText,
  "import { useSessionStore } from '../stores/session.ts'");

const staleMountNote = (src) => /被挂载两次/.test(src);
gate('P2-11 无「挂载两次」过时注释', (s) => !staleMountNote(s), evidenceText + base,
  '本件在宽栏与窄栏被挂载两次');

if (fail.length) {
  console.error('❌ UI 结构复用门禁失败：');
  for (const f of fail) console.error('  ' + f);
  process.exit(1);
}
console.log(`✅ UI 结构复用门禁通过（选中态单一实现：${blocks[0]}，合成反证已咬）`);
