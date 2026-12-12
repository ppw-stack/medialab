<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import {
  ArrowRightOutlined,
  ReloadOutlined,
  RadarChartOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons-vue';
import { message } from 'ant-design-vue';
import { ApiError, api, errMsg, mediaApi } from '../api';
import PageHeader from '../components/PageHeader.vue';
import type {
  AggregateGroupStats,
  DailyTrafficStatsResponse,
  Downloader,
  Driver,
  FreeSeedObservability,
  HealthReport,
  JobRunItem,
  JobRunPage,
  MediaStats,
  ReadyResponse,
  ScrapeTask,
  Site,
  UploadTask,
} from '../types';
import { formatBytes, formatSignedBytes } from '../utils/format';

const router = useRouter();
const loading = ref(false);
const scanning = ref(false);

const sites = ref<Site[]>([]);
const downloaders = ref<Downloader[]>([]);
const traffic7d = ref<DailyTrafficStatsResponse | null>(null);
const freeSeed = ref<FreeSeedObservability | null>(null);
const recentRuns = ref<JobRunItem[]>([]);
const scrapeTasks = ref<ScrapeTask[]>([]);
const uploadTasks = ref<UploadTask[]>([]);
const aggregateStats = ref<AggregateGroupStats[]>([]);
const mediaStats = ref<MediaStats | null>(null);
const healthReport = ref<HealthReport | null>(null);
const healthLoading = ref(false);
const ready = ref<ReadyResponse | null>(null);
/**
 * 本轮加载失败的接口名。
 *
 * 首页并发拉 10 个接口，任何一个失败都会让对应指标退化为 0/空——若仍
 * 按「全绿」渲染，等于把「拿不到数据」误报成「系统健康」。所以这里
 * 收集 rejected 的接口名并在页首渲染降级横幅。
 */
const failedChecks = ref<string[]>([]);
/** 与下面的请求数组一一对应，用于把 rejected 下标翻译成人话。 */
const REQ_LABELS = [
  '站点',
  '下载器',
  '流量统计',
  '免费种状态',
  '调度记录',
  '刮削任务',
  '上传任务',
  '聚合统计',
  '媒体库统计',
  '就绪探针',
] as const;

const JOB_LABELS: Record<string, { label: string; group: string; tone: 'info' | 'ok' | 'warn' }> = {
  fetch_all_sites: { label: '站点拉取', group: 'PT 养号', tone: 'warn' },
  push_and_monitor_free: { label: '免费种看护', group: 'PT 养号', tone: 'warn' },
  drain_task_queue: { label: '推送队列', group: 'PT 养号', tone: 'warn' },
  cross_seed_maintenance: { label: '辅种与空间', group: 'PT 养号', tone: 'warn' },
  aggregate_sync: { label: '网盘聚合', group: '入库流水线', tone: 'info' },
  cleanup_link_cache: { label: '缓存清理', group: '媒体库基建', tone: 'ok' },
  purge_dav_auth_cache: { label: 'WebDAV 清理', group: '媒体库基建', tone: 'ok' },
};

async function fetchReady(): Promise<ReadyResponse | null> {
  const resp = await fetch('/readyz');
  if (!resp.ok) return null;
  return (await resp.json()) as ReadyResponse;
}

/**
 * 拉取总览所需的轻量指标。
 *
 * **不含** `GET /health/library`：那是整库断链/签名/孤儿全量体检（扫盘，
 * CIFS 上可达数十秒），只应在用户主动点「刷新状态」时跑一次；首屏每次
 * 打开都跑会让请求长时间挂起并持续占用后端。
 *
 * @param trigger 用户手动刷新（点击事件）时传入——此时顺带跑一次健康体检。
 */
async function loadAll(trigger?: Event): Promise<void> {
  loading.value = true;
  try {
    const results = await Promise.allSettled([
      api.get<Site[]>('/sites'),
      api.get<Downloader[]>('/downloaders'),
      api.get<DailyTrafficStatsResponse>('/user-data/daily-stats?days=7'),
      api.get<FreeSeedObservability>('/scheduler/free-seed-status'),
      api.get<JobRunPage>('/scheduler/runs?limit=8'),
      mediaApi.get<ScrapeTask[]>('/scrape/tasks'),
      mediaApi.get<UploadTask[]>('/upload-tasks'),
      mediaApi.get<AggregateGroupStats[]>('/aggregate/stats'),
      mediaApi.get<MediaStats>('/media/stats'),
      fetchReady(),
    ]);

    if (results[0].status === 'fulfilled') sites.value = results[0].value;
    if (results[1].status === 'fulfilled') downloaders.value = results[1].value;
    if (results[2].status === 'fulfilled') traffic7d.value = results[2].value;
    if (results[3].status === 'fulfilled') freeSeed.value = results[3].value;
    if (results[4].status === 'fulfilled') recentRuns.value = results[4].value.items;
    if (results[5].status === 'fulfilled') scrapeTasks.value = results[5].value;
    if (results[6].status === 'fulfilled') uploadTasks.value = results[6].value;
    if (results[7].status === 'fulfilled') aggregateStats.value = results[7].value;
    if (results[8].status === 'fulfilled') mediaStats.value = results[8].value;
    if (results[9].status === 'fulfilled') ready.value = results[9].value;
    failedChecks.value = results.flatMap((r, i) =>
      r.status === 'rejected' ? [REQ_LABELS[i] ?? `接口 ${String(i + 1)}`] : [],
    );
  } finally {
    loading.value = false;
  }
  if (trigger) await loadHealth();
}
/**
 * 主动跑一次整库健康体检（耗时，只在用户手动刷新时触发）。
 *
 * 失败时把报告置空并提示——不保留旧报告，避免把上一轮的结果当成本轮状态。
 */
async function loadHealth(): Promise<void> {
  healthLoading.value = true;
  try {
    healthReport.value = await mediaApi.get<HealthReport>('/health/library');
  } catch (exc) {
    healthReport.value = null;
    message.error(errMsg(exc, '媒体健康检查失败'));
  } finally {
    healthLoading.value = false;
  }
}

onMounted(() => {
  void loadAll();
});

// ---- 流水线 5 阶段聚合指标 ----
const runningScrapeCount = computed(() => scrapeTasks.value.filter((t) => t.running).length);
const enabledScrapeCount = computed(() => scrapeTasks.value.filter((t) => t.enabled).length);

const activeUploadTasks = computed(() =>
  uploadTasks.value.filter((t) => t.enabled && (t.current || t.current_small)),
);
const listeningUploadCount = computed(() => uploadTasks.value.filter((t) => t.listening).length);
const totalUploadedBytes = computed(() =>
  uploadTasks.value.reduce((acc, t) => acc + t.total_bytes, 0),
);

const aggregatePendingCount = computed(() =>
  aggregateStats.value.reduce((acc, g) => acc + (g.counts.pending ?? 0), 0),
);
const aggregatePausedCount = computed(() =>
  aggregateStats.value.reduce((acc, g) => acc + (g.counts.paused ?? 0), 0),
);
const aggregatePendingBytes = computed(() =>
  aggregateStats.value.reduce((acc, g) => acc + g.pending_bytes, 0),
);

const healthIssueCount = computed(() => {
  const h = healthReport.value;
  if (!h) return 0;
  return h.stale_count + h.missing_files_count + h.orphan_files_count + h.invalid_signature_count;
});

const cacheHitRate = computed(() => {
  const c = ready.value?.cache;
  if (!c) return null;
  if (c.hits + c.misses === 0) return null;
  return Math.round(c.hit_rate * 100);
});

// ---- 主线 A：PT 养号指标 ----
const enabledSitesCount = computed(() => sites.value.filter((s) => s.enabled).length);
const breakerCount = computed(() => freeSeed.value?.breaker_sites.length ?? 0);

const netUpload7d = computed(() => {
  const s = traffic7d.value?.summary;
  if (!s) return null;
  return s.total_upload_delta - s.total_download_delta;
});

const watermarkPercent = computed(() => {
  const active = freeSeed.value?.active_downloads;
  const max = freeSeed.value?.max_active_downloads ?? 0;
  if (active === undefined || active === null || max <= 0) return 0;
  return Math.min(100, Math.round((active / max) * 100));
});

function shortTime(ts: string): string {
  const parts = ts.split(' ');
  return parts[1] ?? ts;
}

function jobTagOf(jobName: string): { label: string; tone: 'info' | 'ok' | 'warn' } {
  const meta = JOB_LABELS[jobName];
  if (meta) return { label: meta.label, tone: meta.tone };
  return { label: jobName, tone: 'info' };
}

function runSummary(run: JobRunItem): string {
  if (!run.ok && run.error) return run.error;
  if (run.result?.summary) return run.result.summary;
  return run.ok ? '执行完成' : '执行失败';
}

/**
 * 触发所有已配置存储源的 STRM 增量扫描。
 *
 * 调度中心没有 `scan_media` 这个作业名（`job_registry` 里不存在），旧实现
 * POST `/scheduler/scan_media/run` 永远触发不了扫描；媒体扫描的真实入口
 * 是 `POST /api/drivers/{id}/scan`（立即返回 job_id，后台跑，进度用
 * `/scan-jobs/{id}` 轮询，见 `DriversPage.vue`）。
 *
 * 这里遍历「启用且媒体库目录 / 本地目录都已配置」的存储源逐个触发：
 * - 409 = 该存储源已有扫描在跑，视为已在工作，不报错；
 * - 其余失败逐条收集，最后统一提示成功 / 失败数量。
 */
async function triggerScanAll(): Promise<void> {
  if (scanning.value) return;
  scanning.value = true;
  try {
    const drivers = await mediaApi.get<Driver[]>('/drivers');
    const targets = drivers.filter((d) => d.enabled && d.media_cid && d.output_dir);
    if (targets.length === 0) {
      message.warning('没有可扫描的存储源，请先在「媒体库 → 存储源」补齐媒体库目录与本地目录');
      return;
    }
    const results = await Promise.allSettled(
      targets.map((d) => mediaApi.post<{ job_id: string }>(`/drivers/${String(d.id)}/scan`)),
    );
    const failed: string[] = [];
    results.forEach((r, i) => {
      if (r.status === 'fulfilled') return;
      // 409 = 该存储源已有任务在跑：接管既有任务即可，不算失败
      if (r.reason instanceof ApiError && r.reason.status === 409) return;
      const name = targets[i]?.name ?? `存储源 #${String(i + 1)}`;
      failed.push(`${name}：${errMsg(r.reason)}`);
    });
    const started = results.length - failed.length;
    if (started > 0) message.success(`已触发 ${String(started)} 个存储源的 STRM 增量扫描`);
    if (failed.length > 0) message.error(`部分存储源触发失败：${failed.join('；')}`);
    void loadAll();
  } catch (exc) {
    message.error(`触发失败：${errMsg(exc)}`);
  } finally {
    scanning.value = false;
  }
}

function go(path: string): void {
  void router.push(path);
}
</script>

<template>
  <div class="overview-page">
    <PageHeader
      eyebrow="OVERVIEW · 控制平面"
      title="总览工作台"
      sub="个人云端媒体库闭环状态 —— PT 养号自治与媒体入库流水线一览"
    >
      <template #actions>
        <a-button :loading="loading" @click="loadAll">
          <template #icon><ReloadOutlined /></template>
          刷新状态
        </a-button>
        <a-button @click="go('/sites')">
          <template #icon><RadarChartOutlined /></template>
          站点测连
        </a-button>
        <a-button type="primary" :loading="scanning" @click="triggerScanAll">
          <template #icon><ThunderboltOutlined /></template>
          立即扫描 STRM
        </a-button>
      </template>
    </PageHeader>

    <div class="overview-body">
      <!-- 0. 降级横幅：任一接口 rejected 时提示「数据不可用」，避免误报全绿 -->
      <div v-if="failedChecks.length > 0" class="degraded-banner" role="status">
        <span class="degraded-banner__text">
          部分数据加载失败：{{ failedChecks.join('、') }} —— 相关指标可能为空或为
          0，不代表系统状态。
        </span>
        <a-button size="small" :loading="loading" @click="loadAll">重试</a-button>
      </div>
      <!-- 1. 5 阶段入库与播放闭环流条 -->
      <section class="pipeline-card">
        <div class="pipeline-card__head">
          <span class="pipeline-card__title">入库与播放闭环 · 实时接力</span>
          <span class="pipeline-card__meta mono">5 阶段自动串联</span>
        </div>

        <div class="pipeline-rail">
          <!-- Stage 01 -->
          <button
            type="button"
            class="stage-node"
            :class="{ 'stage-node--active': runningScrapeCount > 0 }"
            @click="go('/scrape')"
          >
            <div class="stage-node__top">
              <span class="stage-node__title">01 整理与刮削</span>
              <span
                class="status-pill"
                :class="runningScrapeCount > 0 ? 'status-pill--info' : 'status-pill--ok'"
              >
                {{ runningScrapeCount > 0 ? '运行中' : '就绪' }}
              </span>
            </div>
            <div class="stage-node__metric mono">
              {{ enabledScrapeCount }} / {{ scrapeTasks.length }} 定时任务
            </div>
            <div class="stage-node__sub">源目录 → 规范结构 + NFO</div>
          </button>

          <span class="stage-arrow" aria-hidden="true"><ArrowRightOutlined /></span>

          <!-- Stage 02 -->
          <button
            type="button"
            class="stage-node"
            :class="{ 'stage-node--active': activeUploadTasks.length > 0 }"
            @click="go('/uploads')"
          >
            <div class="stage-node__top">
              <span class="stage-node__title">02 双通道上云</span>
              <span
                class="status-pill"
                :class="
                  activeUploadTasks.length > 0
                    ? 'status-pill--info'
                    : listeningUploadCount > 0
                      ? 'status-pill--ok'
                      : 'status-pill--neutral'
                "
              >
                {{
                  activeUploadTasks.length > 0
                    ? '同步中'
                    : listeningUploadCount > 0
                      ? '监听中'
                      : '空闲'
                }}
              </span>
            </div>
            <div class="stage-node__metric mono">
              {{ listeningUploadCount }} 监听 · {{ formatBytes(totalUploadedBytes) }}
            </div>
            <div class="stage-node__sub">
              {{
                activeUploadTasks.length > 0
                  ? `${String(activeUploadTasks.length)} 个任务正在传输`
                  : '大文件串行 · 小文件并发'
              }}
            </div>
          </button>

          <span class="stage-arrow" aria-hidden="true"><ArrowRightOutlined /></span>

          <!-- Stage 03 -->
          <button
            type="button"
            class="stage-node"
            :class="{ 'stage-node--warn': aggregatePausedCount > 0 }"
            @click="go('/aggregate')"
          >
            <div class="stage-node__top">
              <span class="stage-node__title">03 网盘聚合</span>
              <span
                class="status-pill"
                :class="
                  aggregatePausedCount > 0
                    ? 'status-pill--warn'
                    : aggregatePendingCount > 0
                      ? 'status-pill--info'
                      : 'status-pill--ok'
                "
              >
                {{
                  aggregatePausedCount > 0
                    ? `限额暂停 ${String(aggregatePausedCount)}`
                    : aggregatePendingCount > 0
                      ? `待归拢 ${String(aggregatePendingCount)}`
                      : '已归拢'
                }}
              </span>
            </div>
            <div class="stage-node__metric mono">
              {{ aggregateStats.length }} 聚合组 · {{ formatBytes(aggregatePendingBytes) }}
            </div>
            <div class="stage-node__sub">副盘缓冲 → 主盘（3 次/天额度）</div>
          </button>

          <span class="stage-arrow" aria-hidden="true"><ArrowRightOutlined /></span>

          <!-- Stage 04 -->
          <button type="button" class="stage-node" @click="go('/library')">
            <div class="stage-node__top">
              <span class="stage-node__title">04 STRM 媒体库</span>
              <span class="status-pill status-pill--ok">自动联动</span>
            </div>
            <div class="stage-node__metric mono">
              {{ (mediaStats?.total ?? 0).toLocaleString() }} 条目
            </div>
            <div class="stage-node__sub">
              {{
                mediaStats ? `总计 ${formatBytes(mediaStats.total_size)}` : '上传/归拢后防抖更新'
              }}
            </div>
          </button>

          <span class="stage-arrow" aria-hidden="true"><ArrowRightOutlined /></span>

          <!-- Stage 05 -->
          <button
            type="button"
            class="stage-node"
            :class="{ 'stage-node--warn': healthIssueCount > 0 }"
            @click="go('/library?tab=health')"
          >
            <div class="stage-node__top">
              <span class="stage-node__title">05 302 / WebDAV</span>
              <span
                class="status-pill"
                :class="
                  healthReport === null
                    ? 'status-pill--neutral'
                    : healthIssueCount > 0
                      ? 'status-pill--warn'
                      : 'status-pill--ok'
                "
              >
                {{
                  healthLoading
                    ? '检查中'
                    : healthReport === null
                      ? '未检查'
                      : healthIssueCount > 0
                        ? `异常 ${String(healthIssueCount)}`
                        : '健康'
                }}
              </span>
            </div>
            <div class="stage-node__metric mono">
              {{ cacheHitRate !== null ? `缓存命中 ${String(cacheHitRate)}%` : '302 直链中转' }}
            </div>
            <div class="stage-node__sub">
              {{
                healthReport === null
                  ? '点「刷新状态」跑一次全库体检'
                  : healthIssueCount > 0
                    ? '点击前往断链自愈清理'
                    : '零带宽播放底座就绪'
              }}
            </div>
          </button>
        </div>
      </section>

      <!-- 2. 下方双栏：主线 A（PT 养号） + 最近闭环动态 -->
      <div class="overview-grid">
        <!-- 左栏：主线 A -->
        <section class="editorial-card">
          <div class="editorial-card__head">
            <span class="editorial-card__title">主线 A · PT 养号与空间自治</span>
            <span class="editorial-card__eyebrow mono">AUTONOMOUS PT</span>
          </div>

          <div class="pt-kpi-row">
            <div class="pt-kpi-box">
              <div class="pt-kpi-box__label">启用站点</div>
              <div class="pt-kpi-box__value mono">
                {{ enabledSitesCount }} <span class="pt-kpi-box__unit">/ {{ sites.length }}</span>
              </div>
              <div class="pt-kpi-box__foot">
                <span v-if="breakerCount > 0" class="status-pill status-pill--warn">
                  {{ breakerCount }} 站熔断中
                </span>
                <span v-else class="status-pill status-pill--ok">规则包正常</span>
              </div>
            </div>

            <div class="pt-kpi-box">
              <div class="pt-kpi-box__label">近 7 日净上传</div>
              <div class="pt-kpi-box__value mono">
                {{ netUpload7d !== null ? formatSignedBytes(netUpload7d) : '—' }}
              </div>
              <div class="pt-kpi-box__foot">
                <span v-if="traffic7d" class="muted mono">
                  ↑ {{ formatBytes(traffic7d.summary.total_upload_delta) }} · ↓
                  {{ formatBytes(traffic7d.summary.total_download_delta) }}
                </span>
                <span v-else class="muted">暂无快照</span>
              </div>
            </div>

            <div class="pt-kpi-box">
              <div class="pt-kpi-box__label">下载器在途水位</div>
              <div class="pt-kpi-box__value mono">
                {{ freeSeed?.active_downloads ?? '—' }}
                <span v-if="freeSeed" class="pt-kpi-box__unit">
                  / {{ freeSeed.max_active_downloads }}
                </span>
              </div>
              <div class="pt-kpi-box__foot">
                <div class="mini-bar">
                  <div class="mini-bar__fill" :style="{ width: `${String(watermarkPercent)}%` }" />
                </div>
              </div>
            </div>
          </div>

          <div class="dl-mini-table">
            <div class="dl-mini-table__head">
              <span>下载器实例</span>
              <span>类型 / 角色</span>
              <span>状态</span>
            </div>
            <div v-if="downloaders.length === 0" class="dl-mini-table__empty muted">
              暂未配置下载器，点击下方前往添加
            </div>
            <div v-for="dl in downloaders" :key="dl.id" class="dl-mini-table__row">
              <span class="dl-mini-table__name">{{ dl.name }}</span>
              <span class="dl-mini-table__meta mono">
                {{ dl.type }}
                <template v-if="dl.is_default"> · 默认</template>
                <template v-if="dl.is_cross_seed"> · 辅种</template>
              </span>
              <span>
                <span
                  class="status-pill"
                  :class="dl.enabled ? 'status-pill--ok' : 'status-pill--neutral'"
                >
                  {{ dl.enabled ? '已启用' : '已停用' }}
                </span>
              </span>
            </div>
          </div>

          <div class="editorial-card__foot">
            <button type="button" class="text-link-btn" @click="go('/downloads')">
              管理下载器与免费种 <ArrowRightOutlined />
            </button>
            <button type="button" class="text-link-btn" @click="go('/sites?tab=trends')">
              查看流量趋势 <ArrowRightOutlined />
            </button>
          </div>
        </section>

        <!-- 右栏：最近闭环动态（最新置顶） -->
        <section class="editorial-card">
          <div class="editorial-card__head">
            <span class="editorial-card__title">最近闭环动态 · 最新置顶</span>
            <span class="editorial-card__eyebrow mono">LIVE FEED</span>
          </div>

          <div v-if="recentRuns.length === 0" class="feed-empty muted">暂无近期调度执行记录</div>
          <div v-else class="feed-list">
            <div v-for="run in recentRuns" :key="run.id" class="feed-item">
              <div class="feed-item__time mono">{{ shortTime(run.started_at) }}</div>
              <div class="feed-item__content">
                <div class="feed-item__top">
                  <span class="status-pill" :class="`status-pill--${jobTagOf(run.job_name).tone}`">
                    {{ jobTagOf(run.job_name).label }}
                  </span>
                  <span v-if="!run.ok" class="status-pill status-pill--danger">失败</span>
                  <span v-if="run.duration_ms !== null" class="muted mono">
                    {{ (run.duration_ms / 1000).toFixed(1) }}s
                  </span>
                </div>
                <div class="feed-item__summary">{{ runSummary(run) }}</div>
              </div>
            </div>
          </div>

          <div class="editorial-card__foot">
            <button type="button" class="text-link-btn" @click="go('/scheduler')">
              查看全部定时任务与执行历史 <ArrowRightOutlined />
            </button>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.overview-page {
  min-height: 100%;
}

.overview-body {
  padding: 0 var(--sp-8) var(--sp-8);
  display: flex;
  flex-direction: column;
  gap: var(--sp-5);
}
.degraded-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  padding: 8px 12px;
  border: 1px solid var(--status-amber);
  border-radius: var(--r-md);
  background: var(--status-amber-soft);
  color: var(--text-secondary);
  font-size: var(--text-xs);
}
.degraded-banner__text {
  line-height: 1.5;
}

.pipeline-card,
.editorial-card {
  background: var(--bg-surface);
  border: 1px solid var(--border-hairline);
  border-radius: var(--r-md);
  box-shadow: var(--shadow-sm);
  padding: var(--sp-5);
}

.pipeline-card__head,
.editorial-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  margin-bottom: var(--sp-4);
}

.pipeline-card__title,
.editorial-card__title {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
  letter-spacing: -0.01em;
}

.pipeline-card__meta,
.editorial-card__eyebrow {
  font-size: var(--text-2xs);
  color: var(--text-tertiary);
  letter-spacing: 0.06em;
}

.pipeline-rail {
  display: flex;
  align-items: stretch;
  gap: 6px;
  overflow-x: auto;
  padding-bottom: 2px;
}

.stage-node {
  flex: 1 1 0;
  min-width: 152px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border-radius: var(--r-sm);
  border: 1px solid var(--border-hairline);
  background: var(--bg-surface);
  text-align: left;
  cursor: pointer;
  transition:
    border-color var(--t-fast) var(--ease),
    background var(--t-fast) var(--ease),
    transform var(--t-fast) var(--ease);
}

.stage-node:hover {
  border-color: var(--border-strong);
  background: var(--bg-hover);
}

.stage-node--active {
  border-color: var(--accent-red);
  background: var(--bg-active);
}

.stage-node--warn {
  border-color: rgba(180, 83, 9, 0.45);
}

.stage-node__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
}

.stage-node__title {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-primary);
}

.stage-node--active .stage-node__title {
  color: var(--accent-red);
}

.stage-node__metric {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-primary);
}

.stage-node__sub {
  font-size: var(--text-xs);
  color: var(--text-tertiary);
}

.stage-arrow {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--border-active);
  font-size: 12px;
  flex-shrink: 0;
}

.overview-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
  gap: var(--sp-5);
  align-items: start;
}

.pt-kpi-row {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--sp-3);
  margin-bottom: var(--sp-4);
}

.pt-kpi-box {
  background: var(--bg-inset);
  border: 1px solid var(--border-hairline);
  border-radius: var(--r-sm);
  padding: var(--sp-3) var(--sp-4);
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.pt-kpi-box__label {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.pt-kpi-box__value {
  font-size: 22px;
  font-weight: 700;
  line-height: 1.1;
  color: var(--text-primary);
  white-space: nowrap;
}

.pt-kpi-box__unit {
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--text-tertiary);
}

.pt-kpi-box__foot {
  min-height: 22px;
  display: flex;
  align-items: center;
}

.mini-bar {
  width: 100%;
  height: 6px;
  border-radius: 999px;
  background: var(--border-hairline);
  overflow: hidden;
}

.mini-bar__fill {
  height: 100%;
  background: var(--accent-red);
  border-radius: 999px;
  transition: width var(--t-base) var(--ease);
}

.dl-mini-table {
  border: 1px solid var(--border-hairline);
  border-radius: var(--r-sm);
  overflow: hidden;
}

.dl-mini-table__head,
.dl-mini-table__row {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1.2fr) auto;
  align-items: center;
  gap: var(--sp-3);
  padding: 10px var(--sp-4);
}

.dl-mini-table__head {
  background: var(--bg-inset);
  font-size: var(--text-xs);
  color: var(--text-secondary);
  font-weight: 500;
  border-bottom: 1px solid var(--border-hairline);
}

.dl-mini-table__row {
  font-size: var(--text-sm);
  border-bottom: 1px solid var(--border-hairline);
}

.dl-mini-table__row:last-child {
  border-bottom: none;
}

.dl-mini-table__name {
  font-weight: 500;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dl-mini-table__meta {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.dl-mini-table__empty {
  padding: var(--sp-4);
  text-align: center;
}

.feed-list {
  display: flex;
  flex-direction: column;
}

.feed-item {
  display: flex;
  gap: var(--sp-3);
  padding: var(--sp-3) 0;
  border-bottom: 1px solid var(--border-hairline);
}

.feed-item:first-child {
  padding-top: 0;
}

.feed-item:last-child {
  border-bottom: none;
  padding-bottom: 0;
}

.feed-item__time {
  font-size: var(--text-xs);
  color: var(--text-tertiary);
  width: 64px;
  flex-shrink: 0;
  padding-top: 2px;
}

.feed-item__content {
  min-width: 0;
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.feed-item__top {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-wrap: wrap;
}

.feed-item__summary {
  font-size: var(--text-sm);
  color: var(--text-primary);
  line-height: 1.45;
  word-break: break-word;
}

.feed-empty {
  padding: var(--sp-6) 0;
  text-align: center;
}

.editorial-card__foot {
  margin-top: var(--sp-4);
  padding-top: var(--sp-3);
  border-top: 1px solid var(--border-hairline);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  flex-wrap: wrap;
}

.text-link-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: none;
  background: transparent;
  padding: 0;
  color: var(--accent-red);
  font-size: var(--text-xs);
  font-weight: 500;
  cursor: pointer;
}

.text-link-btn:hover {
  color: var(--accent-red-strong);
}

@media (max-width: 1100px) {
  .overview-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 991px) {
  .overview-body {
    padding: 0 var(--sp-5) var(--sp-6);
  }

  .pt-kpi-row {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 767px) {
  .overview-body {
    padding: 0 var(--sp-3) var(--sp-5);
  }

  .pipeline-card,
  .editorial-card {
    padding: var(--sp-4);
  }
}
</style>
