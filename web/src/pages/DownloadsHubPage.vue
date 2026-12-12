<script setup lang="ts">
import { message } from 'ant-design-vue';
import { computed } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { errMsg } from '../api';
import PageHeader from '../components/PageHeader.vue';
import { resolveHubTab } from '../utils/nav';
import DownloadersPage from './DownloadersPage.vue';
import TorrentIndex from './TorrentIndex.vue';

const route = useRoute();
const router = useRouter();

const TABS = ['downloaders', 'index'] as const;
type TabKey = (typeof TABS)[number];

const activeTab = computed<TabKey>(() => resolveHubTab(route.query.tab, TABS, 'downloaders'));

function setTab(tab: TabKey): void {
  if (activeTab.value === tab) return;
  // replace() 返回 Promise：路由守卫抛错（权限拦截、组件加载失败）会变成
  // 未处理的 rejection，控制台只报错、界面无反馈。显式 catch 并提示用户。
  router
    .replace({ path: '/downloads', query: tab === 'downloaders' ? {} : { tab } })
    .catch((err: unknown) => {
      message.error(errMsg(err, '切换下载视图失败'));
    });
}
</script>

<template>
  <div class="hub-page">
    <PageHeader
      eyebrow="PT SEEDING · 养号自治"
      title="免费种与下载"
      sub="下载器在途水位动态调度、免费窗口看护与拉取免费种索引"
      hide-sub-on-mobile
    >
      <template #tabs>
        <div class="hub-tabs" role="tablist" aria-label="免费种与下载视图切换">
          <button
            type="button"
            role="tab"
            class="hub-tab"
            :class="{ 'hub-tab--active': activeTab === 'downloaders' }"
            :aria-selected="activeTab === 'downloaders'"
            @click="setTab('downloaders')"
          >
            下载器与实时任务
          </button>
          <button
            type="button"
            role="tab"
            class="hub-tab"
            :class="{ 'hub-tab--active': activeTab === 'index' }"
            :aria-selected="activeTab === 'index'"
            @click="setTab('index')"
          >
            免费种索引
          </button>
        </div>
      </template>
    </PageHeader>

    <div class="hub-body">
      <DownloadersPage v-if="activeTab === 'downloaders'" embedded />
      <TorrentIndex v-else embedded />
    </div>
  </div>
</template>

<style scoped>
.hub-page {
  min-height: 100%;
}
</style>
