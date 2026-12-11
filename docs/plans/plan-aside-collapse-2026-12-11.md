# Plan：外壳主导航侧栏展开 / 收回 — 2026-12-11

> 类型：Plan（交互规则 + 影响面 + 验收，先定义后编码）。
> 基准：工作区 `367f49c9`（改动前）。
> 需求：用户拍板「左侧菜单能展开/收回」，目标为 `App.vue` 的外壳主导航侧栏，交互为**整体折叠为窄条 + 顶栏汉堡按钮切换 + 状态刷新保持**。
> 原则：遵循 `docs/principles/README.md` 纲要（用户视角）与 P3（全局统一靠机制）——折叠态仍要能识别、能点击、能恢复，不让用户重新学一套操作。

## 1. 现状事实（取证坐标）

- `web/src/App.vue:91-95`：`.ry-layout` 外壳下 `.ry-aside` 侧栏固定 `var(--ry-aside-w)`，无折叠开关。
- `web/src/styles/tokens.css:131`：`--ry-aside-w: 200px`，仅在 `:root` 定义（dark 两副本未重复，故新增窄条宽度令牌也不触发 check-tokens 断言 5）。
- `web/src/styles/base.css:419-427`：`.ry-layout` 是 `grid-template-columns: var(--ry-aside-w) 1fr` 的两列网格。
- `web/src/App.vue:134-184`：仅「质量与发布」一个分组有展开/收回（`qualityMenuOpen`），由 `readUiState/writeUiState`（`theme.ts`）持久化。
- `web/src/components/icons.ts` 是 SSE 事件图标专用映射，`web/` 无通用菜单图标资产。

## 2. 交互规则（用户视角）

| 状态 | 侧栏宽度 | 菜单呈现 | 汉堡按钮 |
|---|---|---|---|
| 展开（默认） | 200px | 完整文字（现状不变） | `aria-label=收起侧边栏` |
| 收回 | `--ry-aside-w-collapsed`（56px） | 每项首字徽标 + `title` 完整名；logo 缩写 `AP` | `aria-label=展开侧边栏` |

规则：
1. 汉堡按钮置于顶栏最左，图标恒为 `☰`（不来回换图标给用户增加记忆负担），动作由 `aria-label` / `title` 说明。
2. 折叠态每个菜单项仍可点击直接导航（首字即入口），不是空白占位。
3. 「质量与发布」分组在折叠态点击首字 **先展开侧栏并打开子菜单**，再让用户选子项——避免在 56px 里塞不下的二级菜单，也不会让点击看起来"没反应"。
4. 折叠偏好落 `localStorage`（非凭据 UI 状态，走 `theme.ts` 白名单写者 `readUiState/writeUiState`），刷新后保持。
5. 子菜单展开态 `qualityMenuOpen` 保持既有语义（进入 `/quality|/evaluations|/releases` 自动展开），折叠态仅隐藏其可见性，不改动这条逻辑。

## 3. 影响面（文件清单）

| 文件 | 改动 |
|---|---|
| `web/src/App.vue` | 新增 `asideCollapsed` 状态 + 持久化 watch + `toggleAside`；`.ry-layout` 绑定 `is-aside-collapsed`；顶栏加汉堡按钮；logo 拆全名/缩写；6 个菜单项加首字徽标 + 折叠态 `title`；「质量与发布」分组点击适配折叠态 |
| `web/src/styles/tokens.css` | `:root` 新增 `--ry-aside-w-collapsed: 56px`（不进 dark 双副本，断言 5 不覆盖此处） |
| `web/src/styles/base.css` | `.ry-layout.is-aside-collapsed` 覆盖栅格列宽；徽标/标签/logo/子菜单的折叠态显隐；汉堡按钮形状；一律用 `var(--sp-*)` / `var(--fs-*)`，不写色值字面量 |
| 本方案文档 | 记录方案与验收 |

## 4. 不做范围

- 不改路由、能力码显隐、服务端断言。
- 不引入新图标体系（折叠态用首字徽标）。
- 不改「质量与发布」子菜单的自动展开逻辑与持久化 key。
- 不动知识库页左栏 / 对话页会话列表的折叠（那是另一类侧栏，且 UX plan §6.3 对话抽屉另有安排）。

## 5. 验收标准

| 场景 | 通过标准 |
|---|---|
| 默认 | 侧栏 200px，菜单完整文字，与现状一致 |
| 点汉堡 | 侧栏收到 56px，菜单变首字徽标，logo 变 AP，内容区变宽 |
| 折叠态点击菜单 | 直接跳转到对应路由，首字有 `title` 完整名 |
| 折叠态点「质」 | 侧栏展开 + 子菜单展开，可见四个子项 |
| 刷新 | 折叠/展开状态保持 |
| 无障碍 | 汉堡按钮有 `aria-label` / `aria-expanded`；徽标 `aria-hidden`，完整名由 `title` 提供 |
| 门禁 | `pnpm run check:tokens` / `check:events` / `check:ui-consistency` / `lint` / `typecheck` / `verify:sse` / `build` 全绿 |
| 渲染 | 真浏览器实测展开/收回两态截图确认（P5：视觉问题不能只靠 typecheck/lint） |
| 分组标题 | 「质量与发布」与其余菜单项同形：深底、无系统按钮边框、无下划线 |
| 配色 | 激活项为半透明蓝底 + 左侧强调线，无大块渐变/投影；hover 有极淡叠加 |

## 6. 追加：侧栏配色升级（用户截图反馈）

### 6.1 根因（不是配色选错，是控件样式漏接）

- 截图里「质量与发布」发白：该行是 `<button>`（分组标题），其余行是 `<RouterLink>`（`<a>`）。`.ry-menu-item` 只写全了 `<a>` 语义的样式，没重置 `<button>` 的浏览器默认浅灰底 + 系统边框；浅灰文字压在浅灰底上 ⇒ 看起来是白色块。
- 所有主菜单项带下划线：`.ry-menu-item` 漏 `text-decoration: none`（只有 `.ry-menu-subitem` 写了）。
- 激活态是大块亮蓝渐变 + 蓝色投影，偏 RuoYi 老派，与深色侧栏不协调。

### 6.2 设计取向

参考 Linear / Vercel / Arco Design 暗色侧栏：深蓝石墨底、柔和平铺文字、激活态用**半透明品牌蓝底 + 左侧强调线**代替大块渐变和投影、hover 用极淡叠加。菜单项 `<a>` / `<button>` 统一控件外观；文字层次靠亮度而非色相区分，不让用户重新学。

### 6.3 令牌变更（全部落 `tokens.css`，dark 副本 A/B 逐条同值）

| 令牌 | light | dark |
|---|---|---|
| `--ry-aside-bg` | `#0f172a`（slate-900） | `#020617`（slate-950） |
| `--ry-aside-border` | `#020617` | `#000000` |
| `--ry-aside-text` | `#cbd5e1`（slate-300） | 同左 |
| `--ry-aside-text-muted` | `#64748b`（slate-500） | 同左 |
| `--ry-aside-active-bg` | `rgba(24,144,255,.16)` | `rgba(64,158,255,.16)` |
| `--ry-aside-hover-bg` | `rgba(255,255,255,.05)` | 同左 |

断言 3 要求新令牌被 `base.css` 引用；断言 5 要求 dark 两副本同值。

### 6.4 形状修复（`base.css`）

- `.ry-menu-item` 重置 `appearance` / `border` / `background` / `text-decoration`，`a` 与 `button` 同形。
- 激活态改半透明底 + `--ry-primary` 左边条，去掉蓝色投影。
- hover 加极淡叠加，保留既有渐变指示线。

## 7. 复审触发条件

- check-tokens 断言 1/3/4 因本改动报红且需用色值/裸尺寸绕过时，先复审方案再改门禁。
- 折叠后出现菜单项不可点 / 子菜单无法到达 / 刷新状态丢失，回退本方案并重新设计窄条呈现。
