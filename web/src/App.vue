<!-- ============================================================================
 * App.vue — RuoYi 三段式后台框架外壳（R4 起只排格位 + 路由出口）
 * 内容区由 <RouterView /> 承载：chat / role / kb / datasource / health 五视图。
 * 视图显隐由路由守卫按服务端断言的能力码决定；无权限回落 /chat。
 * 本件无 <style> 块，形状类落 base.css（理由见 ThemeToggle.vue 头注）。
 * ==========================================================================-->
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'

import LoginView from './components/LoginView.vue'
import ThemeToggle from './components/ThemeToggle.vue'
import { readUiState, writeUiState } from './theme.ts'
import { useConversationsStore } from './stores/conversations.ts'
import { useSessionStore } from './stores/session.ts'

const route = useRoute()
const router = useRouter()
const conversationsStore = useConversationsStore()
const sessionStore = useSessionStore()
const { banners, canChat, dropped, identityNote, loggedIn } = storeToRefs(sessionStore)
const { clearBanners, hasFeature, resumeSession, signOut } = sessionStore
const { clearConversations, loadSessions } = conversationsStore

/** 与旧 effectiveView 同一组渲染映射：判定仍在服务端 /auth/me，这里只决定菜单显隐。 */
const showRoleGate = computed(() =>
  hasFeature('kb.upload') || hasFeature('datasource.manage')
  || hasFeature('execution.control') || hasFeature('human_task.decide'))
const showKb = computed(() => hasFeature('kb.upload') || hasFeature('kb.publish'))
const showDatasource = computed(() => hasFeature('datasource.manage'))
const showEvaluation = computed(() => hasFeature('evaluation.view'))
const showRelease = computed(() => hasFeature('release.view'))
const showQualityGroup = computed(() => showEvaluation.value || showRelease.value)
const qualityActive = computed(() =>
  ['/quality', '/evaluations', '/releases'].some((prefix) => route.path.startsWith(prefix))
)
const QUALITY_MENU_KEY = 'ap.ui.qualityMenuOpen'
const qualityMenuOpen = ref(readUiState(QUALITY_MENU_KEY) === 'true')
if (qualityActive.value) qualityMenuOpen.value = true

watch(qualityActive, (active) => {
  qualityMenuOpen.value = active
})
watch(qualityMenuOpen, (open) => {
  writeUiState(QUALITY_MENU_KEY, open ? 'true' : 'false')
})

function toggleQualityMenu(): void {
  qualityMenuOpen.value = !qualityMenuOpen.value
}

/* 侧栏整体收回：偏好是非凭据 UI 状态，走 theme.ts 白名单写者，刷新后保持。 */
const ASIDE_COLLAPSED_KEY = 'ap.ui.asideCollapsed'
const asideCollapsed = ref(readUiState(ASIDE_COLLAPSED_KEY) === 'true')
watch(asideCollapsed, (collapsed) => {
  writeUiState(ASIDE_COLLAPSED_KEY, collapsed ? 'true' : 'false')
})
function toggleAside(): void {
  asideCollapsed.value = !asideCollapsed.value
}
/* 窄条放不下二级菜单：收回态点分组先展回侧栏并打开子菜单，不让点击看起来没反应。 */
function onQualityGroupClick(): void {
  if (asideCollapsed.value) {
    asideCollapsed.value = false
    qualityMenuOpen.value = true
    return
  }
  toggleQualityMenu()
}

const MENU_LABELS = {
  chat: '对话', role: '角色与能力', kb: '知识库', datasource: '数据源',
  quality: '质量与发布', health: '平台健康',
} as const
/** 收回态徽标取菜单首字；中文在 BMP 内，slice(0,1) 即一个完整字。 */
function glyphOf(label: string): string {
  return label.slice(0, 1)
}

const showHealth = computed(() => true)

const VIEW_LABELS: Record<string, string> = {
  chat: '对话页', role: '角色页', kb: '知识库页', datasource: '数据源页', qualityWorkbench: '质量与发布工作台', evaluations: '评估记录', quality: '质量治理', releases: '发布管理', releaseTrace: '发布追踪', health: '平台健康',
}
const viewLabel = computed(() => canChat.value ? (VIEW_LABELS[String(route.name ?? '')] ?? '对话页') : '登录面')

onMounted(async () => {
  await resumeSession()
  if (canChat.value) await loadSessions()
})

/* 同页登录/掉态：登录后拉目录，掉态清目录，避免把上一人的会话选中态带给下一个人。 */
watch(canChat, (ok) => {
  if (ok) void loadSessions()
  else clearConversations()
})

/* 能力码在导航之后才回读完成 ⇒ 守卫当时放行，这里补一次回落（对齐旧 effectiveView 的响应式语义）。 */
watch(() => [sessionStore.canChat, sessionStore.authFeatures], () => {
  if (!sessionStore.canChat) return
  const one = route.meta.feature as string | undefined
  const any = (route.meta.anyFeature as string[] | undefined) ?? []
  const required = one ? [one, ...any] : any
  if (required.length && !required.some((code) => sessionStore.hasFeature(code))) {
    void router.replace({ name: 'chat' })
  }
})

function onSignOut(): void {
  clearConversations()
  void signOut()
}
</script>

<template>
  <LoginView v-if="!canChat" />

  <div
    v-else
    class="ry-layout"
    :class="{ 'is-aside-collapsed': asideCollapsed }"
  >
    <aside class="ry-aside">
      <div
        class="ry-aside__logo"
        :title="asideCollapsed ? 'Agent Platform 控制台' : undefined"
      >
        <span class="ry-aside__logo-text">Agent Platform 控制台</span>
        <span
          class="ry-aside__logo-mark"
          aria-hidden="true"
        >AP</span>
      </div>
      <nav
        class="ry-menu"
        aria-label="主导航"
      >
        <RouterLink
          to="/chat"
          class="ry-menu-item"
          active-class="is-active"
          :title="asideCollapsed ? MENU_LABELS.chat : undefined"
        >
          <span
            class="ry-menu-item__glyph"
            aria-hidden="true"
          >{{ glyphOf(MENU_LABELS.chat) }}</span>
          <span class="ry-menu-item__label">{{ MENU_LABELS.chat }}</span>
        </RouterLink>
        <RouterLink
          v-if="showRoleGate"
          to="/role"
          class="ry-menu-item"
          active-class="is-active"
          :title="asideCollapsed ? MENU_LABELS.role : undefined"
        >
          <span
            class="ry-menu-item__glyph"
            aria-hidden="true"
          >{{ glyphOf(MENU_LABELS.role) }}</span>
          <span class="ry-menu-item__label">{{ MENU_LABELS.role }}</span>
        </RouterLink>
        <RouterLink
          v-if="showKb"
          to="/kb"
          class="ry-menu-item"
          active-class="is-active"
          :title="asideCollapsed ? MENU_LABELS.kb : undefined"
        >
          <span
            class="ry-menu-item__glyph"
            aria-hidden="true"
          >{{ glyphOf(MENU_LABELS.kb) }}</span>
          <span class="ry-menu-item__label">{{ MENU_LABELS.kb }}</span>
        </RouterLink>
        <RouterLink
          v-if="showDatasource"
          to="/datasource"
          class="ry-menu-item"
          active-class="is-active"
          :title="asideCollapsed ? MENU_LABELS.datasource : undefined"
        >
          <span
            class="ry-menu-item__glyph"
            aria-hidden="true"
          >{{ glyphOf(MENU_LABELS.datasource) }}</span>
          <span class="ry-menu-item__label">{{ MENU_LABELS.datasource }}</span>
        </RouterLink>
        <div
          v-if="showQualityGroup"
          class="ry-menu-group"
        >
          <button
            type="button"
            class="ry-menu-item ry-menu-group__title"
            :class="{ 'is-active': qualityActive }"
            :aria-expanded="!asideCollapsed && qualityMenuOpen"
            :title="asideCollapsed ? MENU_LABELS.quality : undefined"
            @click="onQualityGroupClick"
          >
            <span
              class="ry-menu-item__glyph"
              aria-hidden="true"
            >{{ glyphOf(MENU_LABELS.quality) }}</span>
            <span class="ry-menu-item__label">{{ MENU_LABELS.quality }}</span>
            <span class="ry-menu-caret">{{ qualityMenuOpen ? '▾' : '▸' }}</span>
          </button>
          <div
            v-if="qualityMenuOpen && !asideCollapsed"
            class="ry-menu-sub"
          >
            <RouterLink
              to="/quality-workbench"
              class="ry-menu-subitem"
              active-class="is-active"
            >
              工作台
            </RouterLink>
            <RouterLink
              v-if="showEvaluation"
              to="/evaluations"
              class="ry-menu-subitem"
              active-class="is-active"
            >
              评估记录
            </RouterLink>
            <RouterLink
              v-if="showEvaluation"
              to="/quality"
              class="ry-menu-subitem"
              active-class="is-active"
            >
              质量治理
            </RouterLink>
            <RouterLink
              v-if="showRelease"
              to="/releases"
              class="ry-menu-subitem"
              active-class="is-active"
            >
              发布管理
            </RouterLink>
          </div>
        </div>
        <RouterLink
          v-if="showHealth"
          to="/health"
          class="ry-menu-item"
          active-class="is-active"
          :title="asideCollapsed ? MENU_LABELS.health : undefined"
        >
          <span
            class="ry-menu-item__glyph"
            aria-hidden="true"
          >{{ glyphOf(MENU_LABELS.health) }}</span>
          <span class="ry-menu-item__label">{{ MENU_LABELS.health }}</span>
        </RouterLink>
      </nav>
    </aside>

    <header class="ry-header">
      <button
        type="button"
        class="ry-aside-toggle"
        :aria-expanded="!asideCollapsed"
        :aria-label="asideCollapsed ? '展开侧边栏' : '收起侧边栏'"
        :title="asideCollapsed ? '展开侧边栏' : '收起侧边栏'"
        @click="toggleAside"
      >
        <span aria-hidden="true">☰</span>
      </button>
      <span class="ry-header__title">{{ viewLabel }}</span>
      <span class="spacer" />
      <span
        class="ry-header__user"
        role="status"
      >{{ identityNote }}</span>
      <button
        v-if="loggedIn"
        type="button"
        class="ry-btn ry-btn--text"
        @click="onSignOut"
      >
        退出
      </button>
      <ThemeToggle />
    </header>

    <main class="ry-main">
      <!-- 错误态 banner 跨轮累积（四条要在同一屏可对比） -->
      <section
        v-if="banners.length > 0"
        class="stack"
        aria-label="本轮提示"
      >
        <div
          v-for="(line, i) in banners"
          :key="i"
          class="banner"
        >
          <strong>{{ line }}</strong>
        </div>
        <p
          v-if="dropped > 0"
          class="hint"
        >
          另有 {{ dropped }} 条更早的提示已折叠（超出上限时丢的是最旧那条，不静默丢）。
        </p>
        <button
          type="button"
          class="ry-btn"
          @click="clearBanners"
        >
          清除提示
        </button>
      </section>

      <RouterView />
    </main>
  </div>
</template>
