<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { ReloadOutlined } from '@ant-design/icons-vue';
import { message } from 'ant-design-vue';
import type { ColumnType } from 'ant-design-vue/es/table';
import { api, errMsg } from '../api';
import DataTable from '../components/DataTable.vue';
import PageHeader from '../components/PageHeader.vue';
import TrafficTrendChart from '../components/TrafficTrendChart.vue';
import type { DailyDetailRow, DailyTrafficStatsResponse, Site } from '../types';
import { formatBytes, formatSignedBytes } from '../utils/format';
import {
  buildDailyDetailRows,
  buildTrafficChartSeries,
  type TrafficChartType,
  type TrafficMetric,
  type TrafficMode,
  type TrafficScope,
} from '../utils/trafficStats';

const props = defineProps<{ embedded?: boolean }>();

const DAY_OPTIONS = [
  { label: '近 7 天', value: 7 },
  { label: '近 30 天', value: 30 },
  { label: '近 90 天', value: 90 },
];

const MODE_OPTIONS = [
  { label: '每日增量', value: 'delta' },
  { label: '累计总量', value: 'total' },
];

const SCOPE_OPTIONS = [
  { label: '汇总对比', value: 'aggregate' },
  { label: '分站对比', value: 'by_site' },
];

const METRIC_OPTIONS = [
  { label: '上传量', value: 'upload' },
  { label: '下载量', value: 'download' },
];

const CHART_TYPE_OPTIONS = [
  { label: '折线图', value: 'line' },
  { label: '柱状图', value: 'bar' },
];

const days = ref<number>(30);
const selectedSiteId = ref<number | undefined>(undefined);
const mode = ref<TrafficMode>('delta');
const scope = ref<TrafficScope>('aggregate');
const metric = ref<TrafficMetric>('upload');
const chartType = ref<TrafficChartType>('line');

const loading = ref(false);
const sites = ref<Site[]>([]);
const stats = ref<DailyTrafficStatsResponse | null>(null);

const siteFilterOptions = computed(() =>
  sites.value.map((s) => ({
    label: s.name,
    value: s.id,
  })),
);

/** 选中单站时固定走汇总视图（同图展示该站上传 vs 下载双曲线）。 */
const effectiveScope = computed<TrafficScope>(() =>
  selectedSiteId.value !== undefined ? 'aggregate' : scope.value,
);

/** 累计总量模式仅展示折线图；每日增量模式支持折线/柱状切换。 */
const effectiveChartType = computed<TrafficChartType>(() =>
  mode.value === 'total' ? 'line' : chartType.value,
);

const chartSeries = computed(() => {
  if (!stats.value) return [];
  return buildTrafficChartSeries(stats.value, {
    mode: mode.value,
    scope: effectiveScope.value,
    metric: metric.value,
  });
});

const hasAnyPointData = computed(() => {
  if (!stats.value) return false;
  return stats.value.sites.some((s) => s.points.some((p) => p.has_data));
});

const detailRows = computed<DailyDetailRow[]>(() => {
  if (!stats.value) return [];
  return buildDailyDetailRows(stats.value);
});

const netPeriodDelta = computed(() => {
  if (!stats.value) return 0;
  return stats.value.summary.total_upload_delta - stats.value.summary.total_download_delta;
});

const detailColumns: ColumnType<DailyDetailRow>[] = [
  {
    title: '日期',
    dataIndex: 'date',
    key: 'date',
    width: 120,
    sorter: (a, b) => a.date.localeCompare(b.date),
  },
  {
    title: '站点',
    dataIndex: 'siteName',
    key: 'siteName',
    width: 140,
    sorter: (a, b) => a.siteName.localeCompare(b.siteName),
  },
  {
    title: '当日新增上传',
    dataIndex: 'uploadDelta',
    key: 'uploadDelta',
    width: 140,
    align: 'right',
    sorter: (a, b) => a.uploadDelta - b.uploadDelta,
  },
  {
    title: '当日新增下载',
    dataIndex: 'downloadDelta',
    key: 'downloadDelta',
    width: 140,
    align: 'right',
    sorter: (a, b) => a.downloadDelta - b.downloadDelta,
  },
  {
    title: '当日净增',
    dataIndex: 'netDelta',
    key: 'netDelta',
    width: 140,
    align: 'right',
    sorter: (a, b) => a.netDelta - b.netDelta,
  },
  {
    title: '累计上传',
    dataIndex: 'uploadTotal',
    key: 'uploadTotal',
    width: 140,
    align: 'right',
    sorter: (a, b) => (a.uploadTotal ?? 0) - (b.uploadTotal ?? 0),
  },
  {
    title: '累计下载',
    dataIndex: 'downloadTotal',
    key: 'downloadTotal',
    width: 140,
    align: 'right',
    sorter: (a, b) => (a.downloadTotal ?? 0) - (b.downloadTotal ?? 0),
  },
  {
    title: '做种数',
    dataIndex: 'seedingCount',
    key: 'seedingCount',
    width: 96,
    align: 'right',
    sorter: (a, b) => (a.seedingCount ?? 0) - (b.seedingCount ?? 0),
  },
];

async function loadSites() {
  try {
    sites.value = await api.get<Site[]>('/sites');
  } catch (err) {
    message.error(`加载站点列表失败：${errMsg(err)}`);
  }
}

/** 请求序号：只有最新一次请求的响应/错误才允许写入状态，避免旧响应覆盖新结果。 */
let statsRequestSeq = 0;

async function loadStats() {
  // 序号代表「发起顺序」：必须在任何 await 之前自增；后续重构不要把它
  // 挪进 try 或在前面插入 await，否则旧请求的响应会重新覆盖新结果。
  const requestSeq = ++statsRequestSeq;
  loading.value = true;
  try {
    const params = new URLSearchParams({ days: String(days.value) });
    if (selectedSiteId.value !== undefined) {
      params.set('site_id', String(selectedSiteId.value));
    }
    const result = await api.get<DailyTrafficStatsResponse>(
      `/user-data/daily-stats?${params.toString()}`,
    );
    if (requestSeq === statsRequestSeq) {
      stats.value = result;
    }
  } catch (err) {
    if (requestSeq === statsRequestSeq) {
      message.error(`加载流量趋势失败：${errMsg(err)}`);
    }
  } finally {
    if (requestSeq === statsRequestSeq) {
      loading.value = false;
    }
  }
}

watch([days, selectedSiteId], () => {
  void loadStats();
});

onMounted(() => {
  void loadSites();
  void loadStats();
});
</script>

<template>
  <div class="stats-page">
    <PageHeader
      v-if="!props.embedded"
      eyebrow="辅种域 · TRAFFIC STATS"
      title="流量趋势"
      sub="按北京时间自然日统计各站点上传与下载量的每日增量和累计变化"
      hide-sub-on-mobile
    >
      <template #actions>
        <a-select
          v-model:value="selectedSiteId"
          allow-clear
          placeholder="全部站点"
          :options="siteFilterOptions"
          class="stats-site-select"
        />
        <a-segmented v-model:value="days" :options="DAY_OPTIONS" />
        <a-button :loading="loading" @click="loadStats">
          <template #icon><ReloadOutlined /></template>
          刷新
        </a-button>
      </template>
    </PageHeader>

    <div v-else class="embedded-toolbar">
      <span class="embedded-toolbar__hint">
        按北京时间自然日统计各站点上传与下载量的每日增量和累计变化
      </span>
      <div class="embedded-toolbar__actions">
        <a-select
          v-model:value="selectedSiteId"
          allow-clear
          placeholder="全部站点"
          :options="siteFilterOptions"
          class="stats-site-select"
        />
        <a-segmented v-model:value="days" :options="DAY_OPTIONS" />
        <a-button :loading="loading" @click="loadStats">
          <template #icon><ReloadOutlined /></template>
          刷新
        </a-button>
      </div>
    </div>

    <div class="stats-body" :class="{ 'stats-body--embedded': props.embedded }">
      <!-- 汇总指标卡片 -->
      <div class="stats-kpi-grid">
        <div class="stats-kpi-card">
          <div class="stats-kpi-card__label">近 {{ String(days) }} 天新增上传</div>
          <div class="stats-kpi-card__value stats-kpi-card__value--up">
            {{ formatBytes(stats?.summary.total_upload_delta ?? 0) }}
          </div>
          <div class="stats-kpi-card__sub">
            今日新增 {{ formatBytes(stats?.summary.today_upload_delta ?? 0) }}
          </div>
        </div>

        <div class="stats-kpi-card">
          <div class="stats-kpi-card__label">近 {{ String(days) }} 天新增下载</div>
          <div class="stats-kpi-card__value stats-kpi-card__value--down">
            {{ formatBytes(stats?.summary.total_download_delta ?? 0) }}
          </div>
          <div class="stats-kpi-card__sub">
            今日新增 {{ formatBytes(stats?.summary.today_download_delta ?? 0) }}
          </div>
        </div>

        <div class="stats-kpi-card">
          <div class="stats-kpi-card__label">近 {{ String(days) }} 天净增流量</div>
          <div
            class="stats-kpi-card__value"
            :class="
              netPeriodDelta >= 0 ? 'stats-kpi-card__value--up' : 'stats-kpi-card__value--neg'
            "
          >
            {{ formatSignedBytes(netPeriodDelta) }}
          </div>
          <div class="stats-kpi-card__sub">新增上传 − 新增下载</div>
        </div>

        <div class="stats-kpi-card">
          <div class="stats-kpi-card__label">当前累计总上传 / 下载</div>
          <div class="stats-kpi-card__value">
            {{ formatBytes(stats?.summary.total_upload ?? 0) }}
          </div>
          <div class="stats-kpi-card__sub">
            累计下载 {{ formatBytes(stats?.summary.total_download ?? 0) }} · 共
            {{ String(stats?.summary.site_count ?? 0) }} 站
          </div>
        </div>
      </div>

      <!-- 趋势图卡片 -->
      <a-card :bordered="false" class="stats-card">
        <div class="stats-chart-toolbar">
          <div class="stats-chart-toolbar__title">
            <span class="stats-section-title">每日变化趋势</span>
            <span v-if="stats" class="stats-date-range">
              {{ stats.start_date }} ~ {{ stats.end_date }}
            </span>
          </div>
          <div class="stats-chart-toolbar__controls">
            <a-segmented v-model:value="mode" :options="MODE_OPTIONS" />
            <a-segmented
              v-if="selectedSiteId === undefined"
              v-model:value="scope"
              :options="SCOPE_OPTIONS"
            />
            <a-segmented
              v-if="effectiveScope === 'by_site'"
              v-model:value="metric"
              :options="METRIC_OPTIONS"
            />
            <a-segmented
              v-if="mode === 'delta'"
              v-model:value="chartType"
              :options="CHART_TYPE_OPTIONS"
            />
          </div>
        </div>

        <a-spin :spinning="loading">
          <div v-if="hasAnyPointData && stats" class="stats-chart-wrap">
            <TrafficTrendChart
              :dates="stats.dates"
              :series="chartSeries"
              :chart-type="effectiveChartType"
              :height="360"
            />
          </div>
          <div v-else class="stats-empty">
            <a-empty description="暂无每日统计数据，等待站点刷新后将自动开始记录" />
          </div>
        </a-spin>
      </a-card>

      <!-- 每日明细表 -->
      <a-card :bordered="false" class="stats-card">
        <div class="stats-table-header">
          <span class="stats-section-title">每日明细</span>
          <span class="stats-date-range">共 {{ String(detailRows.length) }} 条记录</span>
        </div>
        <DataTable
          :columns="detailColumns"
          :data-source="detailRows"
          :loading="loading"
          row-key="key"
          size="small"
          :pagination="{ pageSize: 20, showSizeChanger: true }"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'uploadDelta'">
              <span class="stats-mono stats-mono--up">
                +{{ formatBytes((record as DailyDetailRow).uploadDelta) }}
              </span>
            </template>
            <template v-else-if="column.key === 'downloadDelta'">
              <span class="stats-mono stats-mono--down">
                +{{ formatBytes((record as DailyDetailRow).downloadDelta) }}
              </span>
            </template>
            <template v-else-if="column.key === 'netDelta'">
              <span
                class="stats-mono"
                :class="
                  (record as DailyDetailRow).netDelta >= 0 ? 'stats-mono--up' : 'stats-mono--neg'
                "
              >
                {{ formatSignedBytes((record as DailyDetailRow).netDelta) }}
              </span>
            </template>
            <template v-else-if="column.key === 'uploadTotal'">
              <span class="stats-mono">
                {{
                  (record as DailyDetailRow).uploadTotal !== null
                    ? formatBytes((record as DailyDetailRow).uploadTotal ?? 0)
                    : '—'
                }}
              </span>
            </template>
            <template v-else-if="column.key === 'downloadTotal'">
              <span class="stats-mono">
                {{
                  (record as DailyDetailRow).downloadTotal !== null
                    ? formatBytes((record as DailyDetailRow).downloadTotal ?? 0)
                    : '—'
                }}
              </span>
            </template>
            <template v-else-if="column.key === 'seedingCount'">
              <span class="stats-mono">
                {{
                  (record as DailyDetailRow).seedingCount !== null
                    ? String((record as DailyDetailRow).seedingCount)
                    : '—'
                }}
              </span>
            </template>
          </template>
        </DataTable>
      </a-card>
    </div>
  </div>
</template>

<style scoped>
.stats-page {
  min-height: 100%;
}

.stats-site-select {
  width: 180px;
}

.stats-body {
  padding: 0 var(--sp-8) var(--sp-8);
  display: flex;
  flex-direction: column;
  gap: var(--sp-5);
}

.stats-kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--sp-4);
}

.stats-kpi-card {
  background: var(--bg-surface);
  border: 1px solid var(--border-hairline);
  border-radius: var(--r-md);
  padding: var(--sp-4) var(--sp-5);
  box-shadow: var(--shadow-sm);
}

.stats-kpi-card__label {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  margin-bottom: var(--sp-2);
}

.stats-kpi-card__value {
  font-family: var(--font-mono);
  font-size: var(--text-lg);
  font-weight: 600;
  color: var(--text-primary);
  line-height: 1.3;
}

.stats-kpi-card__value--up {
  color: var(--status-green);
}

.stats-kpi-card__value--down {
  color: var(--icon-blue);
}

.stats-kpi-card__value--neg {
  color: var(--status-red);
}

.stats-kpi-card__sub {
  margin-top: var(--sp-1);
  font-size: var(--text-xs);
  color: var(--text-tertiary);
}

.stats-card {
  border: 1px solid var(--border-hairline);
  border-radius: var(--r-md);
  box-shadow: var(--shadow-sm);
}

.stats-chart-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  flex-wrap: wrap;
  margin-bottom: var(--sp-4);
}

.stats-chart-toolbar__title {
  display: flex;
  align-items: baseline;
  gap: var(--sp-2);
}

.stats-chart-toolbar__controls {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-wrap: wrap;
}

.stats-section-title {
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--text-primary);
}

.stats-date-range {
  font-size: var(--text-xs);
  color: var(--text-tertiary);
  font-family: var(--font-mono);
}

.stats-chart-wrap {
  width: 100%;
  padding-top: var(--sp-1);
}

.stats-empty {
  padding: var(--sp-10) 0;
}

.stats-table-header {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: var(--sp-3);
}

.stats-mono {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
}

.stats-mono--up {
  color: var(--status-green);
}

.stats-mono--down {
  color: var(--icon-blue);
}

.stats-mono--neg {
  color: var(--status-red);
}

@media (max-width: 1199px) {
  .stats-kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 991px) {
  .stats-body {
    padding: 0 var(--sp-5) var(--sp-6);
  }
}

@media (max-width: 767px) {
  .stats-body {
    padding: 0 var(--sp-3) var(--sp-5);
  }

  .stats-kpi-grid {
    grid-template-columns: 1fr;
  }

  .stats-site-select {
    width: 100%;
  }
}

.stats-body--embedded {
  padding: 0 !important;
}
</style>
