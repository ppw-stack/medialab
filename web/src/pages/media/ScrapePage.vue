<template>
  <div class="page">
    <PageHeader
      eyebrow="入库流水线 · PIPELINE"
      title="整理与刮削"
      sub="多任务定时调度：源目录视频 → TMDB 识别 → 规范媒体库结构 + NFO / 图片"
      compact
    />

    <!-- 多任务定时调度列表 -->
    <a-card size="small" class="tip">
      <template #title>
        定时任务
        <a-tag color="blue" class="cfg-tag">{{ tasks.length }} 条</a-tag>
      </template>
      <template #extra>
        <a-space>
          <a-button size="small" :loading="loadingTasks" @click="loadTasks">刷新</a-button>
          <a-button size="small" type="primary" @click="openCreateTask">新建任务</a-button>
        </a-space>
      </template>

      <a-alert v-if="config && !config.has_key" type="warning" show-icon class="mb">
        <template #message>
          尚未配置 TMDB API Key，请先前往
          <router-link to="/settings">系统 → 设置</router-link>
          配置凭据。
        </template>
      </a-alert>

      <a-table
        v-if="tasks.length"
        size="small"
        :columns="taskColumns"
        :data-source="tasks"
        :loading="loadingTasks"
        :pagination="false"
        row-key="id"
        :scroll="{ x: 960 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'name'">
            <div class="task-name-cell">
              <strong>{{ record.name }}</strong>
              <a-tag :color="record.mode === 'organize' ? 'purple' : 'blue'" class="mini">
                {{ record.mode === 'organize' ? '整理 + 刮削' : '仅刮削' }}
              </a-tag>
              <a-tag v-if="record.running" color="processing" class="mini">运行中</a-tag>
            </div>
          </template>

          <template v-else-if="column.key === 'paths'">
            <div class="path-cell">
              <div v-if="record.mode === 'organize'" class="path-line">
                <span class="muted">源：</span><code>{{ record.source_dir }}</code>
              </div>
              <div class="path-line">
                <span class="muted">库：</span><code>{{ record.target_dir }}</code>
              </div>
            </div>
          </template>

          <template v-else-if="column.key === 'policy'">
            <a-space size="small" wrap>
              <a-tag v-if="record.mode === 'organize'" class="mini">
                {{ record.organize_action === 1 ? '移动' : '复制' }}
              </a-tag>
              <a-tag v-if="record.mode === 'organize'" class="mini">
                {{ record.scrape_enabled ? '整理后刮削' : '不刮削' }}
              </a-tag>
              <a-tag class="mini">
                {{ record.scrape_policy === 1 ? '覆盖' : '仅补缺' }}
              </a-tag>
            </a-space>
          </template>

          <template v-else-if="column.key === 'schedule'">
            <div>
              <code>{{ record.cron }}</code>
              <span class="muted" style="margin-left: 6px">{{ describeCron(record.cron) }}</span>
            </div>
            <div v-if="record.enabled && record.next_run_at" class="muted mini">
              下次：{{ record.next_run_at }}
            </div>
          </template>

          <template v-else-if="column.key === 'last_run'">
            <template v-if="record.last_run_at">
              <a-tag :color="statusColor(record.last_status)" class="mini">
                {{ statusLabel(record.last_status) }}
              </a-tag>
              <span class="mini">{{ record.last_summary || '—' }}</span>
              <div class="muted mini">{{ record.last_run_at }}</div>
            </template>
            <span v-else class="muted">从未运行</span>
          </template>

          <template v-else-if="column.key === 'enabled'">
            <a-switch
              size="small"
              :checked="record.enabled"
              :loading="togglingId === record.id"
              @change="(checked: boolean) => handleToggleTask(record, checked)"
            />
          </template>

          <template v-else-if="column.key === 'action'">
            <a-space size="small">
              <a-button
                size="small"
                type="link"
                :loading="runningTaskId === record.id || record.running"
                @click="handleRunTask(record)"
              >
                立即执行
              </a-button>
              <a-button size="small" type="link" @click="openEditTask(record)">编辑</a-button>
              <a-popconfirm
                title="删除这条整理/刮削定时任务？"
                ok-text="删除"
                cancel-text="取消"
                @confirm="handleDeleteTask(record.id)"
              >
                <a-button size="small" danger type="link">删除</a-button>
              </a-popconfirm>
            </a-space>
          </template>
        </template>
      </a-table>

      <div v-else class="muted">
        还没有整理/刮削定时任务。点击右上角「新建任务」配置源目录、媒体库目录与定时计划。
      </div>
    </a-card>

    <!-- 最近刮削记录 -->
    <a-card size="small" title="最近刮削记录">
      <DataTable
        :columns="recordColumns"
        :data="records"
        :loading="loadingRecords"
        :pagination="{ pageSize: 15, total: recordTotal, current: page, onChange }"
        row-key="scope_key"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'action'">
            <a-button size="small" type="link" @click="openFix(record)">重刮</a-button>
          </template>
        </template>
      </DataTable>
      <template #extra>
        <a-button size="small" @click="loadRecords">刷新</a-button>
      </template>
    </a-card>

    <!-- 新建 / 编辑整理与刮削定时任务弹窗 -->
    <a-modal
      v-model:open="taskModalOpen"
      :title="editingTaskId === null ? '新建整理/刮削定时任务' : '编辑整理/刮削定时任务'"
      ok-text="保存"
      cancel-text="取消"
      width="680px"
      :confirm-loading="savingTask"
      @ok="submitTask"
    >
      <a-form layout="vertical">
        <a-row :gutter="[12, 0]">
          <a-col :xs="24" :md="14">
            <a-form-item label="任务名称" required>
              <a-input v-model:value="taskForm.name" placeholder="如：电影入库 / 剧集每日补刮" />
            </a-form-item>
          </a-col>
          <a-col :xs="24" :md="10">
            <a-form-item label="任务模式" required>
              <a-radio-group v-model:value="taskForm.mode" button-style="solid">
                <a-radio-button value="organize">整理 + 刮削</a-radio-button>
                <a-radio-button value="scrape">仅刮削</a-radio-button>
              </a-radio-group>
            </a-form-item>
          </a-col>
        </a-row>

        <a-form-item
          v-if="taskForm.mode === 'organize'"
          label="整理源目录（容器内绝对路径，多个用逗号分隔）"
          required
        >
          <a-input v-model:value="taskForm.source_dir" placeholder="/downloads/movies" />
        </a-form-item>

        <a-form-item label="目标本地媒体库目录（容器内绝对路径）" required>
          <a-input v-model:value="taskForm.target_dir" placeholder="/media/library/movies" />
        </a-form-item>

        <a-row v-if="taskForm.mode === 'organize'" :gutter="[12, 0]">
          <a-col :xs="24" :md="8">
            <a-form-item label="整理动作">
              <a-radio-group v-model:value="taskForm.organize_action">
                <a-radio-button :value="0">复制（保留源）</a-radio-button>
                <a-radio-button :value="1">移动（删源）</a-radio-button>
              </a-radio-group>
            </a-form-item>
          </a-col>
          <a-col :xs="24" :md="8">
            <a-form-item label="同名冲突策略">
              <a-radio-group v-model:value="taskForm.conflict_policy">
                <a-radio-button :value="0">记失败</a-radio-button>
                <a-radio-button :value="1">序号消歧</a-radio-button>
              </a-radio-group>
            </a-form-item>
          </a-col>
          <a-col :xs="24" :md="8">
            <a-form-item label="整理后立即刮削">
              <a-switch v-model:checked="taskForm.scrape_enabled" />
            </a-form-item>
          </a-col>
        </a-row>

        <a-alert
          v-if="taskForm.mode === 'organize' && taskForm.organize_action === 1"
          type="warning"
          show-icon
          class="mb"
          message="移动会删除源目录文件，做种中的任务会报错——请勿对辅种目录开启移动。"
        />

        <a-row :gutter="[12, 0]">
          <a-col :xs="24" :md="12">
            <a-form-item label="刮削产物已存在时">
              <a-radio-group v-model:value="taskForm.scrape_policy">
                <a-radio-button :value="0">仅补缺</a-radio-button>
                <a-radio-button :value="1">覆盖</a-radio-button>
              </a-radio-group>
            </a-form-item>
          </a-col>
          <a-col :xs="24" :md="12">
            <a-form-item label="启用定时调度">
              <a-switch v-model:checked="taskForm.enabled" />
            </a-form-item>
          </a-col>
        </a-row>

        <a-form-item label="定时计划（Cron）" required>
          <CronBuilder v-model="taskForm.cron" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 重刮修正弹窗 -->
    <a-modal
      v-model:open="fixOpen"
      title="重新刮削"
      ok-text="重刮"
      cancel-text="取消"
      :confirm-loading="fixing"
      @ok="submitFix"
    >
      <div class="param-label">当前记录</div>
      <p class="muted" style="margin-bottom: 12px">
        {{ fixRecord?.title }} {{ fixRecord?.season ? `S${fixRecord.season}` : ''
        }}{{ fixRecord?.episode ? `E${fixRecord.episode}` : '' }} （当前 tmdb={{
          fixRecord?.tmdb_id ?? '—'
        }}）
      </p>
      <div class="param-label">指定 TMDB ID（可选）</div>
      <a-input-number
        v-model:value="fixTmdbId"
        style="width: 100%"
        :min="1"
        placeholder="留空 = 按原识别重刮"
      />
    </a-modal>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import { message } from 'ant-design-vue';
import CronBuilder from '../../components/CronBuilder.vue';
import DataTable from '../../components/DataTable.vue';
import PageHeader from '../../components/PageHeader.vue';
import { mediaApi, errMsg } from '../../api';
import { describeCron } from '../../utils/cron';
import type {
  ScrapeConfig,
  ScrapeFileResult,
  ScrapeRecord,
  ScrapeTask,
  ScrapeTaskCreateInput,
} from '../../types';

// ---- 检查 TMDB 密钥就绪状态 ----

const config = ref<ScrapeConfig | null>(null);

async function loadConfig(): Promise<void> {
  config.value = await mediaApi.get<ScrapeConfig>('/scrape/config');
}

// ---- 多任务定时调度 ----

const tasks = ref<ScrapeTask[]>([]);
const loadingTasks = ref(false);
const togglingId = ref<number | null>(null);
const runningTaskId = ref<number | null>(null);

const taskColumns = [
  { title: '任务', key: 'name', width: 200 },
  { title: '目录', key: 'paths', width: 240 },
  { title: '策略', key: 'policy', width: 170 },
  { title: '定时计划', key: 'schedule', width: 200 },
  { title: '最近执行', key: 'last_run', width: 210 },
  { title: '启用', key: 'enabled', width: 70 },
  { title: '操作', key: 'action', width: 180 },
];

function statusColor(status: string | null): string {
  if (status === 'ok') return 'green';
  if (status === 'warn') return 'orange';
  if (status === 'fail') return 'red';
  return 'default';
}

function statusLabel(status: string | null): string {
  if (status === 'ok') return '成功';
  if (status === 'warn') return '部分失败';
  if (status === 'fail') return '失败';
  if (status === 'skip') return '跳过';
  return '未知';
}

async function loadTasks(): Promise<void> {
  loadingTasks.value = true;
  try {
    tasks.value = await mediaApi.get<ScrapeTask[]>('/scrape/tasks');
  } catch (e) {
    message.error(errMsg(e, '加载定时任务失败'));
  } finally {
    loadingTasks.value = false;
  }
}

const taskModalOpen = ref(false);
const editingTaskId = ref<number | null>(null);
const savingTask = ref(false);

const taskForm = reactive<ScrapeTaskCreateInput>({
  name: '',
  mode: 'organize',
  source_dir: '',
  target_dir: '',
  organize_action: 0,
  conflict_policy: 0,
  scrape_enabled: true,
  scrape_policy: 0,
  cron: '23 * * * *',
  enabled: true,
});

function openCreateTask(): void {
  editingTaskId.value = null;
  taskForm.name = '';
  taskForm.mode = 'organize';
  taskForm.source_dir = '';
  taskForm.target_dir = '';
  taskForm.organize_action = 0;
  taskForm.conflict_policy = 0;
  taskForm.scrape_enabled = true;
  taskForm.scrape_policy = 0;
  taskForm.cron = '23 * * * *';
  taskForm.enabled = true;
  taskModalOpen.value = true;
}

function openEditTask(record: ScrapeTask): void {
  editingTaskId.value = record.id;
  taskForm.name = record.name;
  taskForm.mode = record.mode;
  taskForm.source_dir = record.source_dir;
  taskForm.target_dir = record.target_dir;
  taskForm.organize_action = record.organize_action;
  taskForm.conflict_policy = record.conflict_policy;
  taskForm.scrape_enabled = record.scrape_enabled;
  taskForm.scrape_policy = record.scrape_policy;
  taskForm.cron = record.cron;
  taskForm.enabled = record.enabled;
  taskModalOpen.value = true;
}

async function submitTask(): Promise<void> {
  if (!taskForm.name.trim()) {
    message.warning('请填写任务名称');
    return;
  }
  if (taskForm.mode === 'organize' && !taskForm.source_dir.trim()) {
    message.warning('整理模式必须填写源目录');
    return;
  }
  if (!taskForm.target_dir.trim()) {
    message.warning('请填写目标本地媒体库目录');
    return;
  }
  savingTask.value = true;
  try {
    const payload: ScrapeTaskCreateInput = {
      name: taskForm.name.trim(),
      mode: taskForm.mode,
      source_dir: taskForm.mode === 'organize' ? taskForm.source_dir.trim() : '',
      target_dir: taskForm.target_dir.trim(),
      organize_action: taskForm.organize_action,
      conflict_policy: taskForm.conflict_policy,
      scrape_enabled: taskForm.scrape_enabled,
      scrape_policy: taskForm.scrape_policy,
      cron: taskForm.cron.trim(),
      enabled: taskForm.enabled,
    };
    if (editingTaskId.value === null) {
      await mediaApi.post<ScrapeTask>('/scrape/tasks', payload);
      message.success('任务已创建并加入定时调度');
    } else {
      await mediaApi.put<ScrapeTask>(`/scrape/tasks/${String(editingTaskId.value)}`, payload);
      message.success('任务已更新');
    }
    taskModalOpen.value = false;
    await loadTasks();
  } catch (e) {
    message.error(errMsg(e, '保存任务失败'));
  } finally {
    savingTask.value = false;
  }
}

async function handleToggleTask(record: ScrapeTask, checked: boolean): Promise<void> {
  togglingId.value = record.id;
  try {
    const updated = await mediaApi.post<ScrapeTask>(`/scrape/tasks/${String(record.id)}/toggle`, {
      enabled: checked,
    });
    tasks.value = tasks.value.map((t) => (t.id === updated.id ? updated : t));
    message.success(checked ? '任务已启用' : '任务已停用');
  } catch (e) {
    message.error(errMsg(e, '切换状态失败'));
  } finally {
    togglingId.value = null;
  }
}

async function handleRunTask(record: ScrapeTask): Promise<void> {
  runningTaskId.value = record.id;
  try {
    const updated = await mediaApi.post<ScrapeTask>(`/scrape/tasks/${String(record.id)}/run`);
    tasks.value = tasks.value.map((t) => (t.id === updated.id ? updated : t));
    message.success(updated.last_summary || '执行完成');
    await loadRecords();
  } catch (e) {
    message.error(errMsg(e, '执行失败'));
  } finally {
    runningTaskId.value = null;
  }
}

async function handleDeleteTask(taskId: number): Promise<void> {
  try {
    await mediaApi.del(`/scrape/tasks/${String(taskId)}`);
    message.success('任务已删除');
    await loadTasks();
  } catch (e) {
    message.error(errMsg(e, '删除失败'));
  }
}

// ---- 刮削记录 ----

const records = ref<ScrapeRecord[]>([]);
const recordTotal = ref(0);
const page = ref(1);
const loadingRecords = ref(false);

const recordColumns = [
  { title: '标题', dataIndex: 'title', key: 'title' },
  {
    title: '集',
    key: 'ep',
    width: 90,
    customRender: ({ record }: { record: ScrapeRecord }) => {
      if (record.season !== null && record.episode !== null) {
        return `S${String(record.season).padStart(2, '0')}E${String(record.episode).padStart(2, '0')}`;
      }
      return '—';
    },
  },
  { title: 'TMDB', dataIndex: 'tmdb_id', key: 'tmdb_id', width: 90 },
  { title: '状态', dataIndex: 'status', key: 'status', width: 90 },
  { title: '错误', dataIndex: 'error', key: 'error' },
  { title: '刮削时间', dataIndex: 'scraped_at', key: 'scraped_at', width: 170 },
  { title: '操作', key: 'action', width: 80 },
];

async function loadRecords(): Promise<void> {
  loadingRecords.value = true;
  try {
    const res = await mediaApi.get<{ items: ScrapeRecord[]; total: number }>(
      `/scrape/records?limit=15&offset=${String((page.value - 1) * 15)}`,
    );
    records.value = res.items;
    recordTotal.value = res.total;
  } catch (e) {
    message.error(errMsg(e, '加载记录失败'));
  } finally {
    loadingRecords.value = false;
  }
}

function onChange(current: number): void {
  page.value = current;
  void loadRecords();
}

// ---- 按记录重刮 ----

const fixOpen = ref(false);
const fixing = ref(false);
const fixRecord = ref<ScrapeRecord | null>(null);
const fixTmdbId = ref<number | undefined>(undefined);

function openFix(record: ScrapeRecord): void {
  fixRecord.value = record;
  fixTmdbId.value = undefined;
  fixOpen.value = true;
}

async function submitFix(): Promise<void> {
  if (!fixRecord.value) return;
  fixing.value = true;
  try {
    const result = await mediaApi.post<ScrapeFileResult>('/scrape/records/rescrape', {
      scope_key: fixRecord.value.scope_key,
      ...(fixTmdbId.value ? { tmdb_id: fixTmdbId.value } : {}),
    });
    if (result.status === 'ok') message.success(result.detail);
    else message.warning(result.detail);
    fixOpen.value = false;
    await loadRecords();
  } catch (e) {
    message.error(errMsg(e, '重刮失败'));
  } finally {
    fixing.value = false;
  }
}

onMounted(() => {
  void loadConfig();
  void loadTasks();
  void loadRecords();
});
</script>

<style scoped>
.tip {
  margin-bottom: 16px;
}
.cfg-tag {
  margin-left: 8px;
}
.mini {
  font-size: 11px;
}
.mb {
  margin-bottom: 12px;
}
.param-label {
  margin-bottom: 4px;
  color: var(--ant-color-text-secondary, #666);
}
.muted {
  color: #999;
}
.task-name-cell {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.path-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.path-line {
  font-size: 12px;
  word-break: break-all;
}
</style>
