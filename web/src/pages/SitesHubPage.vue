<script setup lang="ts">
import { computed } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import PageHeader from '../components/PageHeader.vue';
import { resolveHubTab } from '../utils/nav';
import SitesPage from './SitesPage.vue';
import SiteStatsPage from './SiteStatsPage.vue';

const route = useRoute();
const router = useRouter();

const TABS = ['sites', 'trends'] as const;
type TabKey = (typeof TABS)[number];

const activeTab = computed<TabKey>(() => resolveHubTab(route.query.tab, TABS, 'sites'));

function setTab(tab: TabKey): void {
  if (activeTab.value === tab) return;
  void router.replace({ path: '/sites', query: tab === 'sites' ? {} : { tab } });
}
</script>

<template>
  <div class="hub-page">
    <PageHeader
      eyebrow="PT SEEDING · 养号自治"
      title="站点与趋势"
      sub="管理 NexusPHP 规则包站点、三态连通检测与每日上传下载趋势统计"
      hide-sub-on-mobile
    >
      <template #tabs>
        <div class="hub-tabs" role="tablist" aria-label="站点与趋势视图切换">
          <button
            type="button"
            role="tab"
            class="hub-tab"
            :class="{ 'hub-tab--active': activeTab === 'sites' }"
            :aria-selected="activeTab === 'sites'"
            @click="setTab('sites')"
          >
            站点列表
          </button>
          <button
            type="button"
            role="tab"
            class="hub-tab"
            :class="{ 'hub-tab--active': activeTab === 'trends' }"
            :aria-selected="activeTab === 'trends'"
            @click="setTab('trends')"
          >
            流量趋势
          </button>
        </div>
      </template>
    </PageHeader>

    <div class="hub-body">
      <SitesPage v-if="activeTab === 'sites'" embedded @go-trends="setTab('trends')" />
      <SiteStatsPage v-else embedded />
    </div>
  </div>
</template>

<style scoped>
.hub-page {
  min-height: 100%;
}
</style>
