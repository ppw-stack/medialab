<script setup lang="ts">
/**
 * 页面标题区（统一全站 Warm Editorial 2.0 骨架）。
 *
 * - 桌面：标题左、动作右（同一行，底部对齐）；可选 `#tabs` 插槽在标题下方挂载分段下划线 Tab。
 * - 手机：动作换行到标题下方。
 */
import { useResponsive } from '../composables/useResponsive';

defineProps<{
  /** 小标签（英文 + 分类），如「PIPELINE · 入库流水线」。 */
  eyebrow?: string;
  /** 主标题。 */
  title: string;
  /** 副标题（一行说明）。 */
  sub?: string;
  /** 是否在手机端隐藏副标题（空间紧张时）。 */
  hideSubOnMobile?: boolean;
  /** 紧凑模式——横向 padding 收紧（用于旧 `.page` 容器）。 */
  compact?: boolean;
}>();

const { isMobile } = useResponsive();
</script>

<template>
  <header class="page-header-wrap" :class="{ 'page-header-wrap--compact': compact }">
    <div class="page-header" :class="{ 'page-header--compact': compact }">
      <div class="page-header__main">
        <div v-if="eyebrow" class="page-header__eyebrow">{{ eyebrow }}</div>
        <h1 class="page-header__title">{{ title }}</h1>
        <div v-if="sub && !(hideSubOnMobile && isMobile)" class="page-header__sub">
          <slot name="sub">{{ sub }}</slot>
        </div>
      </div>
      <!-- 动作区：手机端换行到标题下方 -->
      <div v-if="$slots.actions" class="page-header__actions">
        <slot name="actions" />
      </div>
    </div>
    <div v-if="$slots.tabs" class="page-header__tabs">
      <slot name="tabs" />
    </div>
  </header>
</template>

<style scoped>
.page-header-wrap {
  width: 100%;
}

.page-header-wrap--compact {
  background: transparent;
}

.page-header {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--sp-4);
  flex-wrap: wrap;
  padding: var(--sp-6) var(--sp-8) var(--sp-4);
}

.page-header__main {
  min-width: 0;
  flex: 1 1 auto;
  word-break: break-word;
}

.page-header--compact {
  padding: var(--sp-5) var(--sp-4) var(--sp-3);
}

.page-header__actions {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-wrap: wrap;
  flex: 0 0 auto;
}

.page-header__tabs {
  padding: 0 var(--sp-8);
  border-bottom: 1px solid var(--border-hairline);
}

.page-header-wrap--compact .page-header__tabs {
  padding: 0 var(--sp-4);
}

/* 平板：横向 padding 收紧 */
@media (max-width: 991px) {
  .page-header {
    padding: var(--sp-5) var(--sp-5) var(--sp-3);
  }

  .page-header__tabs {
    padding: 0 var(--sp-5);
  }
}

/* 手机端：动作区占满一行，紧跟标题下方 */
@media (max-width: 767px) {
  .page-header {
    align-items: flex-start;
    flex-direction: column;
    gap: var(--sp-3);
    padding: var(--sp-4) var(--sp-3) var(--sp-3);
  }

  .page-header__tabs {
    padding: 0 var(--sp-3);
  }

  .page-header__actions {
    width: 100%;
  }
}
</style>
