<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ArrowRightOutlined, ExclamationCircleOutlined } from '@ant-design/icons-vue';
import { mediaApi } from '../../api';
import PageHeader from '../../components/PageHeader.vue';
import type { HealthReport } from '../../types';
import { resolveHubTab } from '../../utils/nav';
import LibraryPage from './LibraryPage.vue';
import HealthPage from './HealthPage.vue';

const route = useRoute();
const router = useRouter();

const TABS = ['tree', 'health'] as const;
type TabKey = (typeof TABS)[number];

const activeTab = computed<TabKey>(() => resolveHubTab(route.query.tab, TABS, 'tree'));

const healthSummary = ref<HealthReport | null>(null);

const issueCount = computed(() => {
  const h = healthSummary.value;
  if (!h) return 0;
  return h.stale_count + h.missing_files_count + h.orphan_files_count + h.invalid_signature_count;
});

async function loadHealthSummary(): Promise<void> {
  try {
    healthSummary.value = await mediaApi.get<HealthReport>('/health/library');
  } catch {
    // 顶部横幅为增强提示，不阻塞 STRM 列表
  }
}

onMounted(() => {
  void loadHealthSummary();
});

function setTab(tab: TabKey): void {
  if (activeTab.value === tab) return;
  void router.replace({ path: '/library', query: tab === 'tree' ? {} : { tab } });
}
</script>

<template>
  <div class="hub-page">
    <PageHeader
      eyebrow="MEDIA LIBRARY · 播放底座"
      title="媒体库与健康"
      sub="管理云端 STRM 目录树、302 中转链接批量重签与断链巡检自愈"
      hide-sub-on-mobile
    >
      <template #tabs>
        <div class="hub-tabs" role="tablist" aria-label="媒体库与健康视图切换">
          <button
            type="button"
            role="tab"
            class="hub-tab"
            :class="{ 'hub-tab--active': activeTab === 'tree' }"
            :aria-selected="activeTab === 'tree'"
            @click="setTab('tree')"
          >
            STRM 目录树
          </button>
          <button
            type="button"
            role="tab"
            class="hub-tab"
            :class="{ 'hub-tab--active': activeTab === 'health' }"
            :aria-selected="activeTab === 'health'"
            @click="setTab('health')"
          >
            <span>断链健康监控</span>
            <span v-if="issueCount > 0" class="hub-tab__badge hub-tab__badge--warn">
              {{ issueCount }} 待处理
            </span>
          </button>
        </div>
      </template>
    </PageHeader>

    <div class="hub-body">
      <div v-if="activeTab === 'tree' && issueCount > 0" class="health-banner">
        <div class="health-banner__main">
          <ExclamationCircleOutlined class="health-banner__icon" />
          <span>
            断链巡检发现 <strong>{{ issueCount }}</strong> 个异常 STRM 条目（失效
            {{ healthSummary?.stale_count ?? 0 }} / 缺失
            {{ healthSummary?.missing_files_count ?? 0 }} / 孤儿
            {{ healthSummary?.orphan_files_count ?? 0 }}）。
          </span>
        </div>
        <button type="button" class="health-banner__action" @click="setTab('health')">
          前往查看与自愈 <ArrowRightOutlined />
        </button>
      </div>

      <LibraryPage v-if="activeTab === 'tree'" embedded />
      <HealthPage v-else embedded />
    </div>
  </div>
</template>

<style scoped>
.hub-page {
  min-height: 100%;
}

.health-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-4);
  flex-wrap: wrap;
  padding: 10px var(--sp-4);
  margin-bottom: var(--sp-4);
  border-radius: var(--r-sm);
  background: var(--status-amber-soft);
  border: 1px solid rgba(180, 83, 9, 0.28);
  color: var(--text-primary);
  font-size: var(--text-sm);
}

.health-banner__main {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  min-width: 0;
}

.health-banner__icon {
  color: var(--status-amber);
  font-size: 15px;
  flex-shrink: 0;
}

.health-banner__action {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: none;
  background: transparent;
  padding: 0;
  color: var(--status-amber);
  font-size: var(--text-xs);
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}

.health-banner__action:hover {
  text-decoration: underline;
}
</style>
