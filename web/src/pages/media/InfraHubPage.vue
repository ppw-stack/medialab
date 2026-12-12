<script setup lang="ts">
import { computed } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import PageHeader from '../../components/PageHeader.vue';
import { resolveHubTab } from '../../utils/nav';
import DriversPage from './DriversPage.vue';
import DavUsers from './DavUsers.vue';
import MediaSettingsPage from './MediaSettingsPage.vue';

const route = useRoute();
const router = useRouter();

const TABS = ['drivers', 'dav', 'signing'] as const;
type TabKey = (typeof TABS)[number];

const activeTab = computed<TabKey>(() => resolveHubTab(route.query.tab, TABS, 'drivers'));

function setTab(tab: TabKey): void {
  if (activeTab.value === tab) return;
  void router.replace({ path: '/infra', query: tab === 'drivers' ? {} : { tab } });
}
</script>

<template>
  <div class="hub-page">
    <PageHeader
      eyebrow="MEDIA INFRA · 存储与访问"
      title="存储与访问"
      sub="统一管理网盘存储源账号、WebDAV 只读共享与 302 中转签名密钥"
      hide-sub-on-mobile
    >
      <template #tabs>
        <div class="hub-tabs" role="tablist" aria-label="存储与访问视图切换">
          <button
            type="button"
            role="tab"
            class="hub-tab"
            :class="{ 'hub-tab--active': activeTab === 'drivers' }"
            :aria-selected="activeTab === 'drivers'"
            @click="setTab('drivers')"
          >
            存储源
          </button>
          <button
            type="button"
            role="tab"
            class="hub-tab"
            :class="{ 'hub-tab--active': activeTab === 'dav' }"
            :aria-selected="activeTab === 'dav'"
            @click="setTab('dav')"
          >
            WebDAV 账号
          </button>
          <button
            type="button"
            role="tab"
            class="hub-tab"
            :class="{ 'hub-tab--active': activeTab === 'signing' }"
            :aria-selected="activeTab === 'signing'"
            @click="setTab('signing')"
          >
            签名密钥
          </button>
        </div>
      </template>
    </PageHeader>

    <div class="hub-body">
      <DriversPage v-if="activeTab === 'drivers'" embedded />
      <DavUsers v-else-if="activeTab === 'dav'" embedded />
      <MediaSettingsPage v-else embedded />
    </div>
  </div>
</template>

<style scoped>
.hub-page {
  min-height: 100%;
}
</style>
