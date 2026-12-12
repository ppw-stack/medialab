import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router';
import { useAuthStore } from './stores/auth';

/**
 * 收敛后的路由表（MediaLab 4.0 Warm Editorial 2.0）。
 *
 * 按 `docs/product-blueprint.md` 收敛为「1 总览 + 8 核心视图 + 2 系统入口」：
 * - 总览 —— `/`（总览工作台）
 * - PT 养号 —— `/sites`（站点 + 流量趋势）、`/downloads`（下载器 + 免费种索引）、`/cross-seed`
 * - 入库流水线 —— `/scrape`、`/uploads`、`/aggregate`
 * - 媒体库与基建 —— `/library`（STRM 目录树 + 健康监控）、`/infra`（存储源 + WebDAV + 签名密钥）
 * - 系统 —— `/scheduler`、`/settings`
 *
 * 向后兼容：所有历史路径（`/site-stats` `/downloaders` `/torrent-index` `/health`
 * `/drivers` `/dav-users` `/media-settings`）均重定向至对应 Tab，旧书签不失效。
 *
 * ⚠️ 绝不注册 `/dav` 路由——后端将 `/dav` 挂给了 WebDAV 服务端。
 */
const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'login',
    component: () => import('./pages/LoginPage.vue'),
  },
  {
    path: '/',
    component: () => import('./layouts/MainLayout.vue'),
    children: [
      // -- 总览 --
      { path: '', name: 'overview', component: () => import('./pages/OverviewPage.vue') },

      // -- PT 养号 --
      { path: 'sites', name: 'sites', component: () => import('./pages/SitesHubPage.vue') },
      {
        path: 'downloads',
        name: 'downloads',
        component: () => import('./pages/DownloadsHubPage.vue'),
      },
      { path: 'cross-seed', name: 'cross-seed', component: () => import('./pages/CrossSeed.vue') },

      // -- 入库流水线 --
      { path: 'scrape', name: 'scrape', component: () => import('./pages/media/ScrapePage.vue') },
      {
        path: 'uploads',
        name: 'uploads',
        component: () => import('./pages/media/UploadsPage.vue'),
      },
      {
        path: 'aggregate',
        name: 'aggregate',
        component: () => import('./pages/media/AggregatePage.vue'),
      },

      // -- 媒体库与基建 --
      {
        path: 'library',
        name: 'library',
        component: () => import('./pages/media/LibraryHubPage.vue'),
      },
      {
        path: 'infra',
        name: 'infra',
        component: () => import('./pages/media/InfraHubPage.vue'),
      },

      // -- 系统 --
      {
        path: 'scheduler',
        name: 'scheduler',
        component: () => import('./pages/SchedulerPage.vue'),
      },
      { path: 'settings', name: 'settings', component: () => import('./pages/SettingsPage.vue') },

      // -- 历史路由兼容重定向 --
      { path: 'site-stats', redirect: { path: '/sites', query: { tab: 'trends' } } },
      { path: 'downloaders', redirect: '/downloads' },
      { path: 'torrent-index', redirect: { path: '/downloads', query: { tab: 'index' } } },
      { path: 'health', redirect: { path: '/library', query: { tab: 'health' } } },
      { path: 'drivers', redirect: '/infra' },
      // `/dav` 是 WebDAV 服务端路径（后端 mount_dav），面板页面必须避开
      { path: 'dav-users', redirect: { path: '/infra', query: { tab: 'dav' } } },
      { path: 'media-settings', redirect: { path: '/infra', query: { tab: 'signing' } } },
    ],
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
];

const router = createRouter({
  history: createWebHistory(),
  routes,
});

let authChecked = false;

router.beforeEach(async (to) => {
  const auth = useAuthStore();

  if (!authChecked) {
    await auth.refresh();
    authChecked = true;
  }

  if (!auth.authenticated && to.path !== '/login') {
    return '/login';
  }
  if (auth.authenticated && to.path === '/login') {
    return '/';
  }
  return true;
});

export default router;
