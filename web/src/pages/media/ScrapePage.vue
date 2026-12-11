<template>
  <div class="page">
    <PageHeader
      eyebrow="入库流水线 · PIPELINE"
      title="整理与刮削"
      sub="多任务定时调度：源目录视频 → TMDB 识别 → 规范媒体库结构 + NFO / 图片"
      compact
    />

    <!-- 全局 TMDB 凭据（所有整理/刮削任务共用） -->
    <a-card size="small" class="tip">
      <template #title>
        TMDB 凭据
        <a-tag :color="config?.has_key ? 'green' : 'orange'" class="cfg-tag">
          {{ config?.has_key ? '已配置' : '未配置' }}
        </a-tag>
      </template>
      <template #extra>
        <a-button
          size="small"
          type="primary"
          ghost
          :loading="savingKey"
          :disabled="!tmdbKeyInput.trim()"
          @click="saveTmdbKey"
        >
          保存密钥
        </a-button>
      </template>
      <a-row :gutter="[12, 8]" align="middle">
        <a-col :xs="24" :md="12">
          <a-input-password
            v-model:value="tmdbKeyInput"
            :placeholder="
              config?.has_key ? '已配置（留空 = 不修改）' : '请输入 TMDB API Key（免费申请）'
            "
          />
        </a-col>
        <a-col :xs="24" :md="12">
          <span class="muted">
            所有整理与刮削任务共用此 TMDB API Key；密钥保存后永不回显，修改即刻生效。
          </span>
        </a-col>
      </a-row>
    </a-card>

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
        <template #message>请先在上方配置 TMDB API Key，任务执行识别与刮削依赖此密钥。</template>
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

    <!-- 手动刮削单个文件 -->
    <a-card size="small" title="手动刮削" class="tip">
      <a-row :gutter="[12, 8]" :wrap="true">
        <a-col :xs="24" :md="14">
          <a-input
            v-model:value="scrapePath"
            placeholder="视频文件绝对路径（如 /media/library/Movie Name (2025)/Movie.mkv）"
          />
        </a-col>
        <a-col :xs="24" :md="4">
          <a-input-number
            v-model:value="scrapeTmdbId"
            placeholder="TMDB ID"
            style="width: 100%"
            :min="1"
          />
        </a-col>
        <a-col :xs="24" :md="3">
          <a-button
            type="primary"
            ghost
            :loading="scraping"
            :disabled="!scrapePath.trim()"
            @click="scrapeFile"
          >
            刮削（覆盖）
          </a-button>
        </a-col>
        <a-col :xs="24" :md="3">
          <a-checkbox v-model:checked="scrapeRemember" :disabled="!scrapeTmdbId">
            记住此修正
          </a-checkbox>
        </a-col>
      </a-row>
      <div class="muted" style="margin-top: 8px">
        走<b>覆盖</b>策略——手动点按钮通常是想重刮。识别错了可填 TMDB ID 强制指定；
        勾选「记住此修正」会把该标题与 TMDB ID 存进<b>识别别名</b>，下次同标题直接命中
        （不再靠搜索猜）。
      </div>
    </a-card>

    <!-- 识别别名 -->
    <a-card size="small" title="识别别名" class="tip">
      <template #extra>
        <a-button size="small" @click="loadAliases">刷新</a-button>
      </template>

      <a-alert type="info" show-icon class="mb">
        <template #message>
          别名在识别时<b>优先于搜索</b>——固化一次，永久生效。适用于：TMDB
          的中文译名很机械、或自动识别选错了剧。
        </template>
      </a-alert>

      <a-row :gutter="[12, 8]" :wrap="true">
        <a-col :xs="24" :md="8">
          <div class="param">
            <div class="param-label">标题</div>
            <a-input v-model:value="aliasForm.aliasText" placeholder="文件里解析出的标题" />
          </div>
        </a-col>
        <a-col :xs="24" :md="4">
          <div class="param">
            <div class="param-label">TMDB ID</div>
            <a-input-number
              v-model:value="aliasForm.tmdbId"
              style="width: 100%"
              :min="1"
              placeholder="如 288328"
            />
          </div>
        </a-col>
        <a-col :xs="24" :md="4">
          <div class="param">
            <div class="param-label">类型</div>
            <a-select
              v-model:value="aliasForm.mediaType"
              :options="[
                { value: '', label: '不限' },
                { value: 'movie', label: '电影' },
                { value: 'tv', label: '剧集' },
              ]"
            />
          </div>
        </a-col>
        <a-col :xs="24" :md="5">
          <div class="param">
            <div class="param-label">备注</div>
            <a-input v-model:value="aliasForm.note" placeholder="为什么改" />
          </div>
        </a-col>
        <a-col :xs="24" :md="3">
          <div class="param">
            <a-button
              type="primary"
              ghost
              :loading="savingAlias"
              :disabled="!aliasForm.aliasText.trim() || !aliasForm.tmdbId"
              @click="saveAlias"
            >
              保存别名
            </a-button>
          </div>
        </a-col>
      </a-row>

      <a-table
        v-if="aliases.length"
        style="margin-top: 12px"
        size="small"
        :columns="aliasColumns"
        :data-source="aliases"
        :pagination="false"
        row-key="id"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'action'">
            <a-popconfirm
              title="删除这条别名？"
              ok-text="删除"
              cancel-text="取消"
              @confirm="removeAlias(record.id)"
            >
              <a-button size="small" danger type="link">删除</a-button>
            </a-popconfirm>
          </template>
        </template>
      </a-table>
      <div v-else class="muted" style="margin-top: 12px">
        还没有别名。自动识别选错剧时，在上面手动刮削并勾选「记住此修正」即可。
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
            <a-button size="small" type="link" @click="openFix(record)">修正</a-button>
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

    <!-- 一键修正弹窗 -->
    <a-modal
      v-model:open="fixOpen"
      title="修正识别结果"
      ok-text="重刮"
      cancel-text="取消"
      :confirm-loading="fixing"
      @ok="submitFix"
    >
      <a-alert type="info" show-icon style="margin-bottom: 12px">
        <template #message>
          识别错了？填上正确的 TMDB ID 重刮。勾选「记住修正」后，
          这个标题下次会直接命中该条目，不再靠搜索猜。
        </template>
      </a-alert>
      <div class="param-label">当前记录</div>
      <p class="muted" style="margin-bottom: 12px">
        {{ fixRecord?.title }} {{ fixRecord?.season ? `S${fixRecord.season}` : ''
        }}{{ fixRecord?.episode ? `E${fixRecord.episode}` : '' }} （当前 tmdb={{
          fixRecord?.tmdb_id ?? '—'
        }}）
      </p>
      <div class="param-label">正确的 TMDB ID</div>
      <a-input-number
        v-model:value="fixTmdbId"
        style="width: 100%"
        :min="1"
        placeholder="留空 = 按原识别重刮"
      />
      <a-checkbox v-model:checked="fixRemember" style="margin-top: 12px">
        记住此修正（写入识别别名）
      </a-checkbox>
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
  ScrapeAlias,
  ScrapeConfig,
  ScrapeFileResult,
  ScrapeRecord,
  ScrapeTask,
  ScrapeTaskCreateInput,
} from '../../types';

// ---- 全局 TMDB 密钥 ----

const config = ref<ScrapeConfig | null>(null);
const tmdbKeyInput = ref('');
const savingKey = ref(false);

async function loadConfig(): Promise<void> {
  config.value = await mediaApi.get<ScrapeConfig>('/scrape/config');
}

async function saveTmdbKey(): Promise<void> {
  const key = tmdbKeyInput.value.trim();
  if (!key) return;
  savingKey.value = true;
  try {
    config.value = await mediaApi.put<ScrapeConfig>('/scrape/config', {
      tmdb_api_key: key,
    });
    tmdbKeyInput.value = '';
    message.success('TMDB API Key 已保存');
  } catch (e) {
    message.error(errMsg(e, '保存失败'));
  } finally {
    savingKey.value = false;
  }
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

// ---- 手动刮削 ----

const scrapePath = ref('');
const scrapeTmdbId = ref<number | undefined>(undefined);
const scrapeRemember = ref(false);
const scraping = ref(false);

async function scrapeFile(): Promise<void> {
  if (!scrapePath.value.trim()) return;
  scraping.value = true;
  try {
    const result = await mediaApi.post<ScrapeFileResult>('/scrape/file', {
      path: scrapePath.value.trim(),
      ...(scrapeTmdbId.value ? { tmdb_id: scrapeTmdbId.value } : {}),
      ...(scrapeRemember.value ? { remember: true } : {}),
    });
    if (result.status === 'ok') message.success(result.detail);
    else message.warning(result.detail);
    if (result.remembered) {
      message.info('已记入识别别名');
      await loadAliases();
    }
    await loadRecords();
  } catch (e) {
    message.error(errMsg(e, '刮削失败'));
  } finally {
    scraping.value = false;
  }
}

// ---- 识别别名 ----

const aliases = ref<ScrapeAlias[]>([]);
const savingAlias = ref(false);
const aliasForm = reactive<{
  aliasText: string;
  tmdbId: number | undefined;
  mediaType: string;
  note: string;
}>({
  aliasText: '',
  tmdbId: undefined,
  mediaType: '',
  note: '',
});

const aliasColumns = [
  { title: '标题', dataIndex: 'alias_text', key: 'alias_text' },
  { title: 'TMDB ID', dataIndex: 'tmdb_id', key: 'tmdb_id', width: 100 },
  {
    title: '类型',
    dataIndex: 'media_type',
    key: 'media_type',
    width: 80,
    customRender: ({ text }: { text: string | null }) =>
      text === 'movie' ? '电影' : text === 'tv' ? '剧集' : '不限',
  },
  { title: '备注', dataIndex: 'note', key: 'note' },
  { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 170 },
  { title: '操作', key: 'action', width: 80 },
];

async function loadAliases(): Promise<void> {
  try {
    aliases.value = await mediaApi.get<ScrapeAlias[]>('/scrape/aliases');
  } catch {
    aliases.value = [];
  }
}

async function saveAlias(): Promise<void> {
  if (!aliasForm.aliasText.trim() || !aliasForm.tmdbId) return;
  savingAlias.value = true;
  try {
    await mediaApi.post<ScrapeAlias>('/scrape/aliases', {
      alias_text: aliasForm.aliasText.trim(),
      tmdb_id: aliasForm.tmdbId,
      media_type: aliasForm.mediaType || null,
      note: aliasForm.note.trim() || null,
    });
    message.success('别名已保存');
    aliasForm.aliasText = '';
    aliasForm.tmdbId = undefined;
    aliasForm.mediaType = '';
    aliasForm.note = '';
    await loadAliases();
  } catch (e) {
    message.error(errMsg(e, '保存别名失败'));
  } finally {
    savingAlias.value = false;
  }
}

async function removeAlias(id: number): Promise<void> {
  try {
    await mediaApi.del(`/scrape/aliases/${String(id)}`);
    message.success('已删除');
    await loadAliases();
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
  } finally {
    loadingRecords.value = false;
  }
}

function onChange(current: number): void {
  page.value = current;
  void loadRecords();
}

// ---- 一键修正（按记录重刮）----

const fixOpen = ref(false);
const fixing = ref(false);
const fixRecord = ref<ScrapeRecord | null>(null);
const fixTmdbId = ref<number | undefined>(undefined);
const fixRemember = ref(false);

function openFix(record: ScrapeRecord): void {
  fixRecord.value = record;
  fixTmdbId.value = undefined;
  fixRemember.value = false;
  fixOpen.value = true;
}

async function submitFix(): Promise<void> {
  if (!fixRecord.value) return;
  fixing.value = true;
  try {
    const result = await mediaApi.post<ScrapeFileResult>('/scrape/records/rescrape', {
      scope_key: fixRecord.value.scope_key,
      ...(fixTmdbId.value ? { tmdb_id: fixTmdbId.value } : {}),
      ...(fixRemember.value ? { remember: true } : {}),
    });
    if (result.status === 'ok') message.success(result.detail);
    else message.warning(result.detail);
    if (result.remembered) message.info('已记入识别别名');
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
  void loadAliases();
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
.param {
  width: 100%;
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
