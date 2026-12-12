<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue';
import { useRouter, useRoute } from 'vue-router';
import { message } from 'ant-design-vue';
import {
  AppstoreOutlined,
  LineChartOutlined,
  CloudDownloadOutlined,
  SafetyOutlined,
  FileImageOutlined,
  SwapOutlined,
  ClusterOutlined,
  PlaySquareOutlined,
  HddOutlined,
  ClockCircleOutlined,
  SettingOutlined,
  LogoutOutlined,
  UserOutlined,
  MenuOutlined,
} from '@ant-design/icons-vue';
import { useAuthStore } from '../stores/auth';
import { useResponsive } from '../composables/useResponsive';
import type { ReadyResponse } from '../types';
import { resolveBreadcrumb } from '../utils/nav';

const router = useRouter();
const route = useRoute();
const auth = useAuthStore();
const collapsed = ref(false);
const drawerOpen = ref(false);
const { isMobile } = useResponsive();

/**
 * 收敛后的扁平分组导航（对齐 `docs/product-blueprint.md` 与 Warm Editorial 2.0 规范）。
 *
 * - 顶置：总览工作台（`/`）
 * - 主分组：PT 养号 / 入库流水线 / 媒体库与基建
 * - 底置：系统（定时任务 / 系统设置）
 *
 * 所有页面一目了然，无需手风琴二级展开；图标统一暖墨灰，仅当前项使用朱砂红。
 */
const mainGroups = [
  {
    key: 'pt',
    title: 'PT 养号',
    items: [
      { key: '/sites', icon: LineChartOutlined, label: '站点与趋势' },
      { key: '/downloads', icon: CloudDownloadOutlined, label: '免费种与下载' },
      { key: '/cross-seed', icon: SafetyOutlined, label: '辅种与空间' },
    ],
  },
  {
    key: 'pipeline',
    title: '入库流水线',
    items: [
      { key: '/scrape', icon: FileImageOutlined, label: '整理与刮削' },
      { key: '/uploads', icon: SwapOutlined, label: '上云同步' },
      { key: '/aggregate', icon: ClusterOutlined, label: '网盘聚合' },
    ],
  },
  {
    key: 'library',
    title: '媒体库与基建',
    items: [
      { key: '/library', icon: PlaySquareOutlined, label: '媒体库与健康' },
      { key: '/infra', icon: HddOutlined, label: '存储与访问' },
    ],
  },
];

const systemItems = [
  { key: '/scheduler', icon: ClockCircleOutlined, label: '定时任务' },
  { key: '/settings', icon: SettingOutlined, label: '系统设置' },
];

const currentPath = computed(() => route.path);

const breadcrumb = computed(() => resolveBreadcrumb(currentPath.value));

function navigateTo(path: string) {
  if (route.path !== path) {
    void router.push(path);
  }
  drawerOpen.value = false;
}

// ---- 全局系统状态胶囊（轮询 /readyz，只读缓存不阻塞后端） ----
const ready = ref<ReadyResponse | null>(null);
let readyTimer: number | null = null;

async function loadReady() {
  try {
    const resp = await fetch('/readyz');
    if (resp.ok) {
      ready.value = (await resp.json()) as ReadyResponse;
    }
  } catch {
    // 探针失败不弹 toast 打扰日常操作，胶囊自动显示「状态未知」
  }
}

const degradationEntries = computed(() => {
  const map = ready.value?.degradations;
  if (!map || typeof map !== 'object') return [];
  return Object.entries(map).map(([k, v]) => ({
    key: k,
    detail: typeof v === 'string' ? v : JSON.stringify(v),
  }));
});

const isDegraded = computed(
  () =>
    ready.value !== null && (ready.value.status !== 'ok' || degradationEntries.value.length > 0),
);

const cacheHitText = computed(() => {
  const c = ready.value?.cache;
  if (!c) return '';
  const total = c.hits + c.misses;
  if (total === 0) return '';
  return `缓存命中 ${String(Math.round(c.hit_rate * 100))}%`;
});

const healthPillLabel = computed(() => {
  if (!ready.value) return '状态检测中';
  if (isDegraded.value) {
    const cnt = degradationEntries.value.length;
    return cnt > 0 ? `降级告警 · ${String(cnt)} 项` : '系统降级';
  }
  return cacheHitText.value ? `系统正常 · ${cacheHitText.value}` : '系统正常';
});

onMounted(() => {
  void loadReady();
  readyTimer = window.setInterval(() => {
    void loadReady();
  }, 60_000);
});

onUnmounted(() => {
  if (readyTimer !== null) {
    window.clearInterval(readyTimer);
    readyTimer = null;
  }
});

async function handleLogout() {
  const ok = await auth.logout();
  void router.push('/login');
  if (!ok) {
    message.error('服务端登出失败，已清除本地登录态');
  }
}
</script>

<template>
  <a-layout class="shell-layout">
    <!-- 桌面常驻侧栏（248px，可收起到 64px）；手机端隐藏改走抽屉 -->
    <a-layout-sider
      v-model:collapsed="collapsed"
      collapsible
      :width="248"
      :collapsed-width="64"
      :class="{ 'layout-sider--mobile-hidden': isMobile }"
    >
      <div class="sider-inner">
        <div class="brand" :class="{ 'brand--collapsed': collapsed }">
          <span class="brand__dot" />
          <template v-if="!collapsed">
            <span class="brand__name">MediaLab</span>
            <span class="brand__name-mono">v4.0</span>
          </template>
        </div>

        <nav class="nav-scroll" aria-label="主导航">
          <!-- 顶置：总览工作台 -->
          <div class="nav-section nav-section--top">
            <button
              type="button"
              class="nav-item"
              :class="{ 'nav-item--active': currentPath === '/', 'nav-item--collapsed': collapsed }"
              :title="collapsed ? '总览工作台' : undefined"
              @click="navigateTo('/')"
            >
              <span class="nav-item__icon"><AppstoreOutlined /></span>
              <span v-if="!collapsed" class="nav-item__label">总览工作台</span>
            </button>
          </div>

          <!-- 业务分组 -->
          <div v-for="group in mainGroups" :key="group.key" class="nav-section">
            <div v-if="!collapsed" class="nav-section__title">{{ group.title }}</div>
            <div v-else class="nav-section__divider" />
            <button
              v-for="item in group.items"
              :key="item.key"
              type="button"
              class="nav-item"
              :class="{
                'nav-item--active': currentPath === item.key,
                'nav-item--collapsed': collapsed,
              }"
              :title="collapsed ? item.label : undefined"
              @click="navigateTo(item.key)"
            >
              <span class="nav-item__icon"><component :is="item.icon" /></span>
              <span v-if="!collapsed" class="nav-item__label">{{ item.label }}</span>
            </button>
          </div>
        </nav>

        <!-- 底置：系统 -->
        <div class="nav-footer">
          <div v-if="!collapsed" class="nav-section__title">系统</div>
          <button
            v-for="item in systemItems"
            :key="item.key"
            type="button"
            class="nav-item"
            :class="{
              'nav-item--active': currentPath === item.key,
              'nav-item--collapsed': collapsed,
            }"
            :title="collapsed ? item.label : undefined"
            @click="navigateTo(item.key)"
          >
            <span class="nav-item__icon"><component :is="item.icon" /></span>
            <span v-if="!collapsed" class="nav-item__label">{{ item.label }}</span>
          </button>
        </div>
      </div>
    </a-layout-sider>

    <a-layout>
      <a-layout-header>
        <div class="header-left">
          <a-button
            v-if="isMobile"
            type="text"
            class="header-menu-btn"
            aria-label="打开菜单"
            @click="drawerOpen = true"
          >
            <MenuOutlined />
          </a-button>
          <div class="header-crumb">
            <template v-if="breadcrumb.group">
              <span class="header-crumb__group">{{ breadcrumb.group }}</span>
              <span class="header-crumb__sep">/</span>
            </template>
            <span class="header-crumb__current">{{ breadcrumb.label }}</span>
          </div>
        </div>

        <div class="header-right">
          <a-popover placement="bottomRight" trigger="click">
            <template #content>
              <div class="health-pop">
                <div class="health-pop__row">
                  <span class="muted">数据库</span>
                  <span class="mono">{{ ready?.database ? '正常' : '异常' }}</span>
                </div>
                <div v-if="ready?.cache" class="health-pop__row">
                  <span class="muted">302 缓存</span>
                  <span class="mono">
                    {{ ready.cache.l1_size }} / {{ ready.cache.l1_capacity }} · 命中
                    {{ Math.round(ready.cache.hit_rate * 100) }}%
                  </span>
                </div>
                <template v-if="degradationEntries.length > 0">
                  <div class="health-pop__divider" />
                  <div class="health-pop__warn-title">启动降级明细</div>
                  <div v-for="d in degradationEntries" :key="d.key" class="health-pop__warn-item">
                    <span class="mono">{{ d.key }}</span>：{{ d.detail }}
                  </div>
                </template>
              </div>
            </template>
            <button type="button" class="health-pill" :class="{ 'health-pill--warn': isDegraded }">
              <span
                class="health-pill__dot"
                :class="{
                  'health-pill__dot--ok': ready && !isDegraded,
                  'health-pill__dot--warn': isDegraded,
                }"
              />
              <span class="health-pill__text">{{ healthPillLabel }}</span>
            </button>
          </a-popover>

          <a-dropdown :trigger="['click']">
            <button type="button" class="user-chip">
              <a-avatar :size="26"><UserOutlined class="user-chip__icon" /></a-avatar>
              <span v-if="!isMobile" class="user-chip__name">{{ auth.username }}</span>
            </button>
            <template #overlay>
              <a-menu>
                <a-menu-item key="logout" @click="handleLogout">
                  <LogoutOutlined />
                  <span>退出登录</span>
                </a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>
        </div>
      </a-layout-header>

      <a-layout-content>
        <RouterView />
      </a-layout-content>
    </a-layout>

    <!-- 手机端抽屉菜单 -->
    <a-drawer
      v-model:open="drawerOpen"
      placement="left"
      :width="248"
      :closable="false"
      :body-style="{ padding: 0, background: 'var(--bg-surface)' }"
      class="mobile-menu-drawer"
    >
      <div class="sider-inner">
        <div class="brand brand--drawer">
          <span class="brand__dot" />
          <span class="brand__name">MediaLab</span>
          <span class="brand__name-mono">v4.0</span>
        </div>

        <nav class="nav-scroll" aria-label="移动端主导航">
          <div class="nav-section nav-section--top">
            <button
              type="button"
              class="nav-item"
              :class="{ 'nav-item--active': currentPath === '/' }"
              @click="navigateTo('/')"
            >
              <span class="nav-item__icon"><AppstoreOutlined /></span>
              <span class="nav-item__label">总览工作台</span>
            </button>
          </div>
          <div v-for="group in mainGroups" :key="group.key" class="nav-section">
            <div class="nav-section__title">{{ group.title }}</div>
            <button
              v-for="item in group.items"
              :key="item.key"
              type="button"
              class="nav-item"
              :class="{ 'nav-item--active': currentPath === item.key }"
              @click="navigateTo(item.key)"
            >
              <span class="nav-item__icon"><component :is="item.icon" /></span>
              <span class="nav-item__label">{{ item.label }}</span>
            </button>
          </div>
        </nav>

        <div class="nav-footer">
          <div class="nav-section__title">系统</div>
          <button
            v-for="item in systemItems"
            :key="item.key"
            type="button"
            class="nav-item"
            :class="{ 'nav-item--active': currentPath === item.key }"
            @click="navigateTo(item.key)"
          >
            <span class="nav-item__icon"><component :is="item.icon" /></span>
            <span class="nav-item__label">{{ item.label }}</span>
          </button>
        </div>
      </div>
    </a-drawer>
  </a-layout>
</template>

<style scoped>
.shell-layout {
  min-height: 100vh;
}

.sider-inner {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 48px);
  position: sticky;
  top: 0;
}

.brand--collapsed {
  justify-content: center;
  padding: 0;
}

.brand--drawer {
  border-bottom: 1px solid var(--border-hairline);
}

.nav-scroll {
  flex: 1 1 auto;
  overflow-y: auto;
  padding: var(--sp-2) var(--sp-3);
}

.nav-section {
  margin-top: 10px;
}

.nav-section--top {
  margin-top: 0;
}

.nav-section__title {
  padding: 0 var(--sp-3) 2px;
  font-size: var(--text-2xs);
  font-weight: 600;
  color: var(--text-tertiary);
  letter-spacing: 0.04em;
}

.nav-section__divider {
  height: 1px;
  background: var(--border-hairline);
  margin: var(--sp-2) var(--sp-2);
}

.nav-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px var(--sp-3);
  margin: 1px 0;
  border: none;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--text-secondary);
  font-family: var(--font-sans);
  font-size: 13.5px;
  font-weight: 500;
  text-align: left;
  cursor: pointer;
  transition:
    background var(--t-fast) var(--ease),
    color var(--t-fast) var(--ease);
}

.nav-item:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}

.nav-item--active {
  background: var(--bg-active);
  color: var(--accent-red);
  font-weight: 600;
}

.nav-item--active:hover {
  background: var(--bg-active);
  color: var(--accent-red);
}

.nav-item--collapsed {
  justify-content: center;
  padding: 10px 0;
}

.nav-item__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 15px;
  flex-shrink: 0;
}

.nav-item__label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.nav-footer {
  border-top: 1px solid var(--border-hairline);
  padding: var(--sp-2) var(--sp-3);
  flex-shrink: 0;
}

.header-left {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  min-width: 0;
}

.header-menu-btn {
  flex: 0 0 auto;
  font-size: 16px;
}

.header-crumb {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  font-size: 13.5px;
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.header-crumb__group {
  color: var(--text-tertiary);
}

.header-crumb__sep {
  color: var(--border-active);
}

.header-crumb__current {
  color: var(--text-primary);
  font-weight: 600;
}

.header-right {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  flex-shrink: 0;
}

.health-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 5px 12px;
  border-radius: 999px;
  border: 1px solid var(--border-hairline);
  background: var(--bg-inset);
  color: var(--text-secondary);
  font-size: var(--text-xs);
  font-weight: 500;
  cursor: pointer;
  transition:
    border-color var(--t-fast) var(--ease),
    background var(--t-fast) var(--ease);
}

.health-pill:hover {
  border-color: var(--border-strong);
  background: var(--bg-hover);
}

.health-pill--warn {
  background: var(--status-amber-soft);
  border-color: rgba(180, 83, 9, 0.25);
  color: var(--status-amber);
}

.health-pill__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--text-tertiary);
  flex-shrink: 0;
}

.health-pill__dot--ok {
  background: var(--status-green);
}

.health-pill__dot--warn {
  background: var(--status-amber);
}

.health-pill__text {
  white-space: nowrap;
}

.health-pop {
  min-width: 240px;
  max-width: 340px;
  font-size: var(--text-xs);
}

.health-pop__row {
  display: flex;
  justify-content: space-between;
  gap: var(--sp-4);
  padding: 3px 0;
}

.health-pop__divider {
  height: 1px;
  background: var(--border-hairline);
  margin: var(--sp-2) 0;
}

.health-pop__warn-title {
  color: var(--status-amber);
  font-weight: 600;
  margin-bottom: var(--sp-1);
}

.health-pop__warn-item {
  color: var(--text-secondary);
  margin-top: 2px;
  word-break: break-word;
}

.user-chip {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  cursor: pointer;
  padding: 3px 10px 3px 4px;
  border-radius: 999px;
  border: 1px solid var(--border-hairline);
  background: var(--bg-surface);
  transition:
    background var(--t-fast) var(--ease),
    border-color var(--t-fast) var(--ease);
}

.user-chip:hover {
  background: var(--bg-hover);
  border-color: var(--border-strong);
}

.user-chip__icon {
  font-size: 12px;
}

.user-chip__name {
  font-size: var(--text-sm);
  color: var(--text-primary);
  font-weight: 500;
}

.layout-sider--mobile-hidden {
  display: none !important;
}

:deep(.ant-layout-sider-zero-width-trigger) {
  display: none !important;
}

:deep(.mobile-menu-drawer .ant-drawer-body) {
  padding: 0;
  overflow-y: auto;
}

@media (max-width: 767px) {
  .health-pill {
    padding: 4px 9px;
  }
}
</style>
