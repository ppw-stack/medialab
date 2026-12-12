<template>
  <div class="uploads-page">
    <PageHeader
      eyebrow="PIPELINE · 入库流水线"
      title="上云同步"
      sub="本地待传目录 → 网盘双通道同步（大文件串行保稳 · 小文件并发提速 · 冲突默认保留大的）"
    >
      <template #actions>
        <a-button type="primary" @click="openCreate">新建同步任务</a-button>
      </template>
    </PageHeader>

    <div class="uploads-grid">
      <!-- 左栏：任务列表 -->
      <div class="uploads-list-col">
        <a-spin :spinning="loading">
          <a-empty
            v-if="!tasks.length"
            description="暂无上传任务，点击右上角「新建同步任务」"
            class="uploads-empty"
          />
          <div v-else class="upload-cards">
            <div
              v-for="item in tasks"
              :key="item.id"
              class="upload-card"
              :class="{
                'upload-card--active': current?.id === item.id,
                'upload-card--disabled': !item.enabled,
              }"
            >
              <div class="upload-card__head">
                <button type="button" class="upload-card__select" @click="openDetail(item)">
                  <span class="upload-card__name">{{ item.name }}</span>
                  <span
                    class="status-pill"
                    :class="item.listening ? 'status-pill--info' : 'status-pill--neutral'"
                  >
                    {{ item.listening ? '监听中' : item.enabled ? '未监听' : '已停用' }}
                  </span>
                  <span v-if="item.aggregate_group_id" class="status-pill status-pill--neutral">
                    聚合组
                  </span>
                  <span class="status-pill status-pill--ok">
                    {{ item.conflict_policy === 1 ? '冲突: 保留大的' : '冲突: 本地优先' }}
                  </span>
                  <span v-if="item.delete_after_upload" class="status-pill status-pill--neutral">
                    传后删本地+空目录
                  </span>
                  <span v-if="item.dropped" class="status-pill status-pill--danger">
                    已丢 {{ item.dropped }}
                  </span>
                </button>
              </div>

              <button type="button" class="upload-card__body" @click="openDetail(item)">
                <div class="upload-path mono break-any">
                  {{ item.watch_root }} →
                  <template v-if="item.aggregate_group_id">
                    聚合组 {{ groupNameOf(item.aggregate_group_id) }}（{{
                      item.aggregate_sub_path || item.target_path || item.target_file_id
                    }}）
                  </template>
                  <template v-else>
                    {{ item.target_path || item.target_file_id }}
                  </template>
                </div>

                <!-- 双通道状态区 -->
                <div v-if="item.current || item.current_small" class="channel-box">
                  <div class="channel-row">
                    <span class="channel-row__label">大文件通道 · 串行 1/1</span>
                    <span class="mono break-any channel-row__val">
                      {{ item.current || '空闲' }}
                    </span>
                  </div>
                  <div class="channel-row">
                    <span class="channel-row__label">
                      小文件通道 · 并发 {{ item.concurrency }}
                    </span>
                    <span class="mono break-any channel-row__val">
                      {{ item.current_small || '空闲' }}
                    </span>
                  </div>
                </div>
              </button>

              <div class="upload-card__foot">
                <span class="mono muted">
                  已上传 {{ item.total_uploaded }} · 失败 {{ item.total_failed }} ·
                  {{ formatBytes(item.total_bytes) }}
                </span>
                <div class="upload-card__actions">
                  <a-button size="small" type="link" @click="openDetail(item)">详情</a-button>
                  <a-button size="small" type="link" @click="openEdit(item)">编辑</a-button>
                  <a-button size="small" type="link" @click="toggleEnabled(item)">
                    {{ item.enabled ? '停用' : '启用' }}
                  </a-button>
                  <a-popconfirm
                    title="删除这个上传任务？"
                    description="不会删除云端已有的文件。"
                    @confirm="remove(item)"
                  >
                    <a-button size="small" type="link" danger>删除</a-button>
                  </a-popconfirm>
                </div>
              </div>
            </div>
          </div>
        </a-spin>
      </div>

      <!-- 右栏：吸顶任务详情与暖炭黑实时日志终端 -->
      <aside class="inspector-card">
        <div class="inspector-card__head">
          <div class="inspector-card__title-wrap">
            <span class="inspector-dot" :class="{ 'inspector-dot--active': current?.listening }" />
            <span class="inspector-card__title">
              {{ current ? `任务详情 · ${current.name}` : '任务详情' }}
            </span>
          </div>
          <span class="mono inspector-card__eyebrow">INSPECTOR</span>
        </div>

        <a-empty v-if="!current" description="选择一个任务查看运行状态" class="uploads-empty" />

        <template v-else>
          <div class="inspector-actions">
            <a-button type="primary" size="small" :loading="syncing" @click="syncNow">
              立即全量同步
            </a-button>
            <a-button size="small" @click="openEdit(current)">编辑配置</a-button>
            <span class="muted">补偿事件流漏掉的文件</span>
          </div>

          <div class="telemetry-grid">
            <div class="telemetry-tile">
              <div class="telemetry-tile__label">大文件队列</div>
              <div class="telemetry-tile__val mono">
                {{ runtime?.queue_large ?? 0 }}
                <span class="muted">串行 1</span>
              </div>
            </div>
            <div class="telemetry-tile">
              <div class="telemetry-tile__label">小文件队列</div>
              <div class="telemetry-tile__val mono">
                {{ runtime?.queue_small ?? 0 }}
                <span class="muted">并发 {{ current.concurrency }}</span>
              </div>
            </div>
            <div class="telemetry-tile">
              <div class="telemetry-tile__label">溢出 / 丢弃</div>
              <div class="telemetry-tile__val mono">
                {{ runtime?.overflow ?? 0 }} / {{ runtime?.dropped ?? current.dropped }}
              </div>
            </div>
            <div class="telemetry-tile">
              <div class="telemetry-tile__label">监听事件</div>
              <div class="telemetry-tile__val mono">
                {{ watch?.events ?? 0 }}
                <span class="muted">投递 {{ watch?.dispatched ?? 0 }}</span>
              </div>
            </div>
          </div>

          <div class="inspector-meta">
            <div class="inspector-meta__row">
              <span class="muted">同步策略</span>
              <span>
                {{
                  current.conflict_policy === 1
                    ? '保留大的（云端更大时跳过并按配置清理本地）'
                    : '本地优先（覆盖云端旧版本）'
                }}
              </span>
            </div>
            <div class="inspector-meta__row">
              <span class="muted">监听状态</span>
              <span>
                <span
                  class="status-pill"
                  :class="current.listening ? 'status-pill--info' : 'status-pill--warn'"
                >
                  {{ current.listening ? '监听中' : '未监听' }}
                </span>
                <span v-if="runtime?.syncing" class="status-pill status-pill--info sync-tag">
                  全量同步中
                </span>
              </span>
            </div>
            <div v-if="runtime?.error || current.runtime_error" class="inspector-meta__row">
              <span class="muted">异常信息</span>
              <span class="error-text">{{ runtime?.error || current.runtime_error }}</span>
            </div>
          </div>

          <!-- 暖炭黑等宽实时日志终端（最新置顶） -->
          <div class="terminal-console">
            <div class="terminal-console__head">
              <span>实时运行日志 · 最新置顶</span>
              <span class="terminal-dot" />
            </div>
            <div class="terminal-console__body">
              <div v-if="!runtimeLogs.length" class="terminal-empty">暂无运行日志</div>
              <div v-for="(line, i) in runtimeLogs" :key="i" class="terminal-console__line">
                <span class="terminal-console__time">{{ logTime(line) }}</span>
                <span class="terminal-console__text">{{ logText(line) }}</span>
              </div>
            </div>
          </div>
        </template>
      </aside>
    </div>

    <!-- 新建 / 编辑 -->
    <a-modal
      v-model:open="formOpen"
      :title="editing ? '编辑任务' : '新建上传任务'"
      :confirm-loading="saving"
      ok-text="保存"
      cancel-text="取消"
      @ok="save"
    >
      <a-form layout="vertical">
        <a-form-item label="任务名" required>
          <a-input v-model:value="form.name" placeholder="例如：PT 下载目录" />
        </a-form-item>

        <a-form-item label="目标" required>
          <a-radio-group v-model:value="form.mode" @change="onModeChange">
            <a-radio-button value="driver">指定存储源</a-radio-button>
            <a-radio-button value="aggregate">网盘聚合</a-radio-button>
          </a-radio-group>
        </a-form-item>

        <a-form-item v-if="form.mode === 'driver'" label="目标网盘" required>
          <a-select
            v-model:value="form.driver_id"
            placeholder="选择目标网盘"
            @change="onDriverChange"
          >
            <a-select-option v-for="d in targetDrivers" :key="d.id" :value="d.id">
              {{ d.name }}
            </a-select-option>
          </a-select>
        </a-form-item>

        <a-form-item v-else label="聚合组" required>
          <a-select
            v-model:value="form.aggregate_group_id"
            placeholder="选择网盘聚合组"
            :disabled="aggregateGroups.length === 0"
          >
            <a-select-option v-for="g in aggregateGroups" :key="g.group_id" :value="g.group_id">
              {{ g.group_name }}（主盘：{{ g.master_driver_name || g.master_driver_id }}）
            </a-select-option>
          </a-select>
          <div class="muted hint">
            文件先落到组内副盘的缓冲根，再由「网盘聚合」的归拢作业搬回主盘。
            落点由系统自动分配：某个副盘撞到「本月上传限额」时会自动换下一个。
          </div>
          <a-alert
            v-if="aggregateGroups.length === 0"
            type="info"
            show-icon
            style="margin-top: 8px"
            message="没有可用的聚合组"
            description="聚合组需满足：已启用、已配主数据源、已配「归拢目标目录」，且组内至少有一个已配缓冲根的副数据源。请先到「网盘聚合」页配置。"
          />
          <div v-else-if="selectedGroup" class="candidate-box">
            <div class="muted">可用副盘（落点按此顺序挑选；剩余空间与额度状态来自测连缓存）：</div>
            <DataTable
              size="small"
              :pagination="false"
              :columns="candidateColumns"
              :data-source="selectedGroup.candidates"
              row-key="driver_id"
            >
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'root_path'">
                  <span class="mono">{{ record.root_path || record.root_id }}</span>
                </template>
                <template v-else-if="column.key === 'free'">
                  {{ record.free_bytes === null ? '未知' : formatBytes(record.free_bytes) }}
                </template>
                <template v-else-if="column.key === 'quota'">
                  <a-tag v-if="record.exhausted" color="red">本月已耗尽</a-tag>
                  <span v-else class="muted">可用</span>
                </template>
                <template v-else-if="column.key === 'healthy'">
                  <span v-if="record.healthy === null" class="muted">未探测</span>
                  <a-tag v-else :color="record.healthy ? 'green' : 'red'">
                    {{ record.healthy ? '正常' : '异常' }}
                  </a-tag>
                </template>
              </template>
            </DataTable>
          </div>
        </a-form-item>

        <a-form-item v-if="form.mode === 'aggregate'" label="目标子目录（可选）">
          <a-space direction="vertical" style="width: 100%">
            <a-input
              v-model:value="form.aggregate_sub_path"
              placeholder="留空 = 归拢目标目录根；例：电影/外语"
              allow-clear
            />
            <a-button size="small" @click="openSubPathPicker">从主盘目录选</a-button>
            <div class="muted hint">
              文件先落在副盘缓冲根的该子目录里，再由归拢作业搬到主盘「{{
                selectedGroup?.target_dir_path || '归拢目标目录'
              }}」下的同名子目录。
            </div>
          </a-space>
        </a-form-item>

        <a-form-item label="监听目录（本地）" required>
          <div class="target-picker">
            <DirBrowser
              title="本地目录"
              :stack="localStack"
              :dirs="localDirs"
              :loading="loadingLocal"
              @open="openLocal"
              @go="goLocal"
            />
          </div>
          <div class="muted hint">已选：{{ form.watch_root || '（未选）' }}</div>
          <a-alert
            type="warning"
            show-icon
            style="margin-top: 8px"
            message="服务能看到的所有目录都能选"
            description="包括容器内的 /app（含明文密钥的 .env）。请只监听确实需要同步到目标网盘的目录。"
          />
        </a-form-item>

        <a-form-item v-if="form.mode === 'driver'" label="云端目标目录" required>
          <div class="target-picker">
            <DirBrowser
              title="目标网盘目录"
              :stack="targetStack"
              :dirs="targetDirs"
              :loading="loadingTarget"
              :creatable="form.driver_id !== undefined"
              :creating="creatingTarget"
              @open="openTarget"
              @go="goTarget"
              @create="createTargetDir"
            />
          </div>
          <div class="muted hint">已选：{{ form.target_path || '（未选）' }}</div>
        </a-form-item>

        <a-form-item>
          <a-space direction="vertical">
            <a-checkbox v-model:checked="form.include_subdirs">递归子目录</a-checkbox>
            <a-checkbox v-model:checked="form.enabled">启用（立即开始监听）</a-checkbox>
            <a-checkbox v-model:checked="form.delete_after_upload">
              同步成功后删除本地文件（彻底删除，不可恢复）
            </a-checkbox>
            <a-alert
              v-if="form.delete_after_upload"
              type="warning"
              show-icon
              style="max-width: 460px"
              message="这是破坏性操作"
              description="上传成功后本地文件会被**彻底删除**（unlink，不进回收站）。只有「云端 fileId 存在且大小与本地一致」才会删；失败 / 冲突 / 云端已有（已存在）一律保留本地文件。**空文件夹会一并删除**（向上递归直到监听根，监听根本身保留）。云端是完整副本，需要时可从网盘重新下载。"
            />
          </a-space>
        </a-form-item>

        <a-form-item label="同名冲突处理（云端已有同名文件但大小不同）">
          <a-radio-group v-model:value="form.conflict_policy">
            <a-radio :value="1">保留较大文件</a-radio>
            <a-radio :value="0">始终上传本地</a-radio>
          </a-radio-group>
          <div class="muted hint" style="margin-top: 4px">
            「保留较大文件」：本地比云端小则跳过上传，保住云端那份更大的（本地原件也会保留）；
            本地更大则正常覆盖。「始终上传本地」：无论大小都删掉云端旧的、传本地的。
          </div>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 目标子目录浏览器（从主盘归拢目标目录往下钻） -->
    <a-modal
      v-model:open="subPathOpen"
      title="选择目标子目录"
      ok-text="使用此目录"
      cancel-text="取消"
      @ok="confirmSubPath"
    >
      <DirBrowser
        title="主盘归拢目标目录"
        :stack="subPathStack"
        :dirs="subPathDirs"
        :loading="loadingSubPath"
        :creatable="canCreateSubPath"
        :creating="creatingSubPath"
        @open="openSubPath"
        @go="goSubPath"
        @create="createSubPathDir"
      />
      <div class="muted hint" style="margin-top: 8px">
        选中的目录会作为主盘「归拢目标目录」下的相对子路径；回到起点 = 不覆盖。
      </div>
    </a-modal>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue';
import { message } from 'ant-design-vue';
import DirBrowser from '../../components/DirBrowser.vue';
import DataTable from '../../components/DataTable.vue';
import PageHeader from '../../components/PageHeader.vue';
import { errMsg, mediaApi as api } from '../../api';
import type {
  AggregateTargetGroup,
  CreateTargetDirResult,
  DirEntry,
  Driver,
  SyncNowResult,
  UploadCapabilities,
  UploadRuntime,
  UploadTask,
} from '../../types';
import { buildCloudTargetStack, buildLocalDirStack, cloudTargetPathOf } from '../../utils/dirStack';
import { formatBytes } from '../../utils/format';
import { newestFirst } from '../../utils/logs';
import { useSubPathPicker } from '../../composables/useSubPathPicker';

const tasks = ref<UploadTask[]>([]);
const drivers = ref<Driver[]>([]);
const loading = ref(false);
const saving = ref(false);
const syncing = ref(false);

/** 详情面板当前选中的任务 */
const current = ref<UploadTask | null>(null);
const runtime = ref<UploadRuntime | null>(null);
const runtimeLogs = computed(() => newestFirst(runtime.value?.logs));

/** 新建 / 编辑表单 */
const formOpen = ref(false);
const editing = ref<UploadTask | null>(null);
const form = reactive({
  name: '',
  /** 目标模式：``driver`` = 指定存储源 / ``aggregate`` = 网盘聚合 */
  mode: 'driver',
  driver_id: undefined as number | undefined,
  aggregate_group_id: undefined as number | undefined,
  /** 目标子目录（聚合模式专属）：组映射的子路径覆盖，空 = 不覆盖 */
  aggregate_sub_path: '',
  watch_root: '',
  include_subdirs: true,
  enabled: true,
  delete_after_upload: false,
  conflict_policy: 1,
  target_file_id: '',
  target_path: '',
});

/** 目标网盘目录浏览 */
const targetStack = ref<DirEntry[]>([]);

/** 本地监听目录浏览 */
const localStack = ref<DirEntry[]>([]);
const localDirs = ref<DirEntry[]>([]);
const loadingLocal = ref(false);
const targetDirs = ref<DirEntry[]>([]);
const loadingTarget = ref(false);
/** 「新建目录」请求在途 */
const creatingTarget = ref(false);

/** 可选的聚合组（「本地同步到网盘聚合」的目标） */
const aggregateGroups = ref<AggregateTargetGroup[]>([]);

let timer: number | undefined;

/**
 * **支持上传的驱动类型**（后端声明，前端据此过滤下拉）。
 *
 * 加新网盘时前端零改动——后端在 `UPLOADABLE_DRIVER_TYPES` 登记即可。
 */
const uploadableTypes = ref<string[]>([]);

/** 可作为同步目标的存储源 */
const targetDrivers = computed(() =>
  drivers.value.filter((d) => uploadableTypes.value.includes(d.type)),
);

/** 当前选中的聚合组 */
const selectedGroup = computed(() =>
  aggregateGroups.value.find((g) => g.group_id === form.aggregate_group_id),
);

/**
 * 聚合组的**主盘是否支持上传**（决定「目标子目录」里能否新建目录）。
 *
 * 建目录是上传能力（走 `UploadDriver.create_dir`）；主盘不支持上传时
 * 仍可手填子路径——归拢引擎会逐层建目录，只是没有这个按钮。
 */
const canCreateSubPath = computed(() => {
  const g = selectedGroup.value;
  if (!g) return false;
  const master = drivers.value.find((d) => d.id === g.master_driver_id);
  return master !== undefined && uploadableTypes.value.includes(master.type);
});

/** 目标子目录浏览器（从**主盘归拢目标目录**往下钻） */
const {
  subPathOpen,
  subPathStack,
  subPathDirs,
  loadingSubPath,
  creatingSubPath,
  openSubPathPicker,
  openSubPath,
  goSubPath,
  createSubPathDir,
  applySubPath,
} = useSubPathPicker(() => selectedGroup.value);

/** 候选落点表格的列 */
const candidateColumns = [
  { title: '副盘', dataIndex: 'driver_name', key: 'driver_name', width: 140 },
  { title: '缓冲根', dataIndex: 'root_path', key: 'root_path', width: 180 },
  { title: '剩余空间', key: 'free', width: 110 },
  { title: '本月额度', key: 'quota', width: 120 },
  { title: '测连', key: 'healthy', width: 90 },
];

const watch = computed(() => runtime.value?.watch);

onMounted(async () => {
  await reload();
  await loadDrivers();
  await loadCapabilities();
  await loadAggregateGroups();
  timer = window.setInterval(poll, 2000);
});

onUnmounted(() => {
  if (timer) window.clearInterval(timer);
});

async function reload(): Promise<void> {
  loading.value = true;
  try {
    tasks.value = await api.get<UploadTask[]>('/upload-tasks');
    // **默认展示第一个任务的详情**——用户打开页面不用再点一次。
    // 只在没选中任何任务时自动选（避免覆盖用户已选中的任务）。
    if (!current.value && tasks.value.length > 0) {
      const first = tasks.value[0];
      if (first) await openDetail(first);
    }
  } catch (e) {
    message.error(errMsg(e, '加载上传任务失败'));
  } finally {
    loading.value = false;
  }
}

async function loadDrivers(): Promise<void> {
  try {
    drivers.value = await api.get<Driver[]>('/drivers');
  } catch {
    // 没有可用的目标存储源时表单里选不到，不算错
  }
}

async function loadCapabilities(): Promise<void> {
  try {
    const caps = await api.get<UploadCapabilities>('/upload-tasks/capabilities');
    uploadableTypes.value = caps.uploadable_types;
  } catch {
    // 拿不到能力列表时保守处理：不显示任何存储源
    uploadableTypes.value = [];
  }
}

/** 载入可选的聚合组（「本地同步到网盘聚合」的目标）。 */
async function loadAggregateGroups(): Promise<void> {
  try {
    const resp = await api.get<{ groups: AggregateTargetGroup[] }>(
      '/upload-tasks/aggregate-targets',
    );
    aggregateGroups.value = resp.groups;
  } catch {
    aggregateGroups.value = [];
  }
}

/** 组名（任务列表展示用）。 */
function groupNameOf(groupId: number): string {
  return (
    aggregateGroups.value.find((g) => g.group_id === groupId)?.group_name ?? `#${String(groupId)}`
  );
}

async function poll(): Promise<void> {
  if (!current.value) return;
  try {
    runtime.value = await api.get<UploadRuntime>(
      `/upload-tasks/${String(current.value.id)}/status`,
    );
  } catch {
    // 任务被删了就算了
  }
}

// ---- 详情 ----

async function openDetail(task: UploadTask): Promise<void> {
  current.value = task;
  try {
    runtime.value = await api.get<UploadRuntime>(`/upload-tasks/${String(task.id)}/status`);
  } catch {
    runtime.value = null;
  }
}

async function toggleEnabled(task: UploadTask): Promise<void> {
  const next = !task.enabled;
  try {
    const updated = await api.patch<UploadTask>(`/upload-tasks/${String(task.id)}`, {
      enabled: next,
    });
    message.success(next ? '已启用' : '已停用');
    await reload();
    // 详情面板要拿**更新后**的任务对象——传旧对象会显示过期状态
    if (current.value?.id === task.id) {
      current.value = updated;
      await openDetail(updated);
    }
  } catch (e) {
    message.error(errMsg(e, '操作失败'));
  }
}

async function remove(task: UploadTask): Promise<void> {
  try {
    await api.del(`/upload-tasks/${String(task.id)}`);
    message.success('已删除');
    if (current.value?.id === task.id) {
      current.value = null;
      runtime.value = null;
    }
    await reload();
  } catch (e) {
    message.error(errMsg(e, '删除失败'));
  }
}

async function syncNow(): Promise<void> {
  if (!current.value) return;
  syncing.value = true;
  try {
    const result = await api.post<SyncNowResult>(`/upload-tasks/${String(current.value.id)}/sync`);
    message.success(
      `同步完成：上传 ${String(result.uploaded)}，覆盖 ${String(result.overwritten)}，` +
        `已存在 ${String(result.unchanged)}，失败 ${String(result.failed)}` +
        (result.deleted_local ? `，本地已删除 ${String(result.deleted_local)}` : '') +
        (result.skipped_inflight
          ? `，在传跳过 ${String(result.skipped_inflight)}（事件队列处理中，不会重复上传）`
          : ''),
    );
    await reload();
    await openDetail(current.value);
  } catch (e) {
    message.error(errMsg(e, '同步失败'));
  } finally {
    syncing.value = false;
  }
}

// ---- 新建 / 编辑 ----

function openCreate(): void {
  editing.value = null;
  form.name = '';
  form.mode = 'driver';
  form.driver_id = targetDrivers.value[0]?.id;
  form.aggregate_group_id = undefined;
  form.aggregate_sub_path = '';
  form.watch_root = '';
  localStack.value = buildLocalDirStack('/');
  localDirs.value = [];
  form.include_subdirs = true;
  form.enabled = true;
  form.delete_after_upload = false;
  form.conflict_policy = 1;
  form.target_file_id = '';
  form.target_path = '';
  targetStack.value = buildCloudTargetStack('');
  targetDirs.value = [];
  formOpen.value = true;
  if (form.driver_id) void loadTargetDirs('');
  void loadLocalDirs('/');
}

/** 打开编辑表单（预填已有任务的值）。 */
function openEdit(task: UploadTask): void {
  editing.value = task;
  form.name = task.name;
  form.mode = task.aggregate_group_id ? 'aggregate' : 'driver';
  form.driver_id = task.driver_id;
  form.aggregate_group_id = task.aggregate_group_id ?? undefined;
  form.aggregate_sub_path = task.aggregate_sub_path ?? '';
  form.watch_root = task.watch_root;
  localStack.value = buildLocalDirStack(task.watch_root);
  localDirs.value = [];
  form.include_subdirs = task.include_subdirs;
  form.enabled = task.enabled;
  form.delete_after_upload = task.delete_after_upload;
  form.conflict_policy = task.conflict_policy;
  form.target_file_id = task.target_file_id;
  form.target_path = task.target_path ?? '';
  // 保留「网盘根目录」作为第 0 项：编辑时停在当前目标目录可直接往下钻，
  // 需要换目录时也能点面包屑或「返回上一级」回到根目录重选。
  targetStack.value = buildCloudTargetStack(task.target_file_id, task.target_path);
  targetDirs.value = [];
  formOpen.value = true;
  if (form.mode === 'driver') void loadTargetDirs(task.target_file_id);
  void loadLocalDirs(task.watch_root);
}

/** 切换目标模式 —— 目标目录的选择互斥（fileId 是**另一个账号**的）。 */
function onModeChange(): void {
  if (form.mode === 'aggregate') {
    form.driver_id = undefined;
    form.target_file_id = '';
    form.target_path = '';
    targetStack.value = buildCloudTargetStack('');
    targetDirs.value = [];
    if (!form.aggregate_group_id && aggregateGroups.value.length > 0) {
      const firstGroup = aggregateGroups.value[0];
      if (firstGroup) form.aggregate_group_id = firstGroup.group_id;
    }
  } else {
    form.aggregate_group_id = undefined;
    form.aggregate_sub_path = '';
    form.driver_id = targetDrivers.value[0]?.id;
    form.target_file_id = '';
    form.target_path = '';
    targetStack.value = buildCloudTargetStack('');
    targetDirs.value = [];
    void loadTargetDirs('');
  }
}

async function save(): Promise<void> {
  if (!form.name || !form.watch_root) {
    message.warning('请填写任务名与监听根');
    return;
  }
  if (form.mode === 'aggregate' && !form.aggregate_group_id) {
    message.warning('请选择聚合组');
    return;
  }
  if (form.mode === 'driver' && !form.driver_id) {
    message.warning('请选择目标存储源');
    return;
  }
  saving.value = true;
  try {
    const payload =
      form.mode === 'aggregate'
        ? {
            name: form.name,
            aggregate_group_id: form.aggregate_group_id,
            aggregate_sub_path: form.aggregate_sub_path.trim() || null,
            watch_root: form.watch_root,
            include_subdirs: form.include_subdirs,
            enabled: form.enabled,
            delete_after_upload: form.delete_after_upload,
            conflict_policy: form.conflict_policy,
          }
        : {
            name: form.name,
            driver_id: form.driver_id,
            target_file_id: form.target_file_id,
            target_path: form.target_path,
            watch_root: form.watch_root,
            include_subdirs: form.include_subdirs,
            enabled: form.enabled,
            delete_after_upload: form.delete_after_upload,
            conflict_policy: form.conflict_policy,
          };
    if (editing.value) {
      await api.patch(`/upload-tasks/${String(editing.value.id)}`, payload);
      message.success('已保存');
    } else {
      await api.post('/upload-tasks', payload);
      message.success('已创建');
    }
    formOpen.value = false;
    await reload();
  } catch (e) {
    message.error(errMsg(e, '保存失败'));
  } finally {
    saving.value = false;
  }
}

/** 确认「目标子目录」：把面包屑转成相对子路径写进表单。 */
function confirmSubPath(): void {
  form.aggregate_sub_path = applySubPath();
}

// ---- 目标网盘目录浏览 ----

/** 切换存储源 —— 目标目录必须重置（fileId 是**另一个账号**的）。 */
function onDriverChange(driverId: number): void {
  form.target_file_id = '';
  form.target_path = '';
  targetStack.value = buildCloudTargetStack('');
  targetDirs.value = [];
  void loadTargetDirs('', driverId);
}

async function loadTargetDirs(parentId: string, driverId?: number): Promise<void> {
  const driver = driverId ?? form.driver_id;
  if (!driver) return;
  loadingTarget.value = true;
  try {
    const resp = await api.get<{ dirs: DirEntry[] }>(
      `/upload-tasks/targets?driver_id=${String(driver)}&parent_id=${encodeURIComponent(parentId)}`,
    );
    targetDirs.value = resp.dirs;
  } catch (e) {
    message.error(errMsg(e, '加载目标网盘目录失败'));
  } finally {
    loadingTarget.value = false;
  }
}

// ---- 本地目录浏览 ----

/** 加载本地目录的子目录列表。 */
async function loadLocalDirs(path: string): Promise<void> {
  loadingLocal.value = true;
  try {
    const resp = await api.get<{ dirs: DirEntry[] }>(
      `/upload-tasks/local-dirs?path=${encodeURIComponent(path)}`,
    );
    localDirs.value = resp.dirs;
  } catch (e) {
    message.error(errMsg(e, '加载本地目录失败'));
    localDirs.value = [];
  } finally {
    loadingLocal.value = false;
  }
}

/**
 * 进入本地子目录 —— **同时把它设为选中的监听目录**。
 *
 * 语义与目标网盘目录一致：「正在看哪个目录」=「要监听哪个目录」。
 */
function openLocal(entry: DirEntry): void {
  localStack.value = [...localStack.value, entry];
  form.watch_root = entry.id;
  void loadLocalDirs(entry.id);
}

/** 面包屑回退 —— 选回那一层目录。 */
function goLocal(index: number): void {
  localStack.value = localStack.value.slice(0, index + 1);
  const picked = localStack.value[index];
  form.watch_root = picked?.id ?? '';
  void loadLocalDirs(picked?.id ?? '/');
}

/**
 * 进入子目录 —— **同时把它设为选中的目标目录**。
 *
 * 目录浏览器的语义是「正在看哪个目录」=「要传到哪个目录」，
 * 所以点进子目录即选中它（面包屑回退则选回那一层）。
 */
function openTarget(entry: DirEntry): void {
  targetStack.value = [...targetStack.value, entry];
  form.target_file_id = entry.id;
  form.target_path = cloudTargetPathOf(targetStack.value);
  void loadTargetDirs(entry.id);
}

/** 面包屑回退 —— 选回那一层目录。 */
function goTarget(index: number): void {
  targetStack.value = targetStack.value.slice(0, index + 1);
  const picked = targetStack.value[index];
  form.target_file_id = picked?.id ?? '';
  form.target_path = cloudTargetPathOf(targetStack.value);
  void loadTargetDirs(picked?.id ?? '');
}

/**
 * 在**当前浏览的目标目录**下新建一层子目录，成功后进入并选中它。
 *
 * 同名已存在时后端复用已有目录（`created=false`）——不生成 `(1)` 副本，
 * 也照样进入（用户要用的就是那个目录）。
 */
async function createTargetDir(name: string): Promise<void> {
  const driverId = form.driver_id;
  if (!driverId) return;
  const current = targetStack.value[targetStack.value.length - 1];
  creatingTarget.value = true;
  try {
    const resp = await api.post<CreateTargetDirResult>('/upload-tasks/targets', {
      driver_id: driverId,
      parent_id: current ? current.id : '',
      name,
    });
    if (resp.created) message.success(`已创建目录「${resp.dir.name}」`);
    else message.info(`目录「${resp.dir.name}」已存在，直接选中`);
    openTarget(resp.dir);
  } catch (e) {
    message.error(errMsg(e, '新建目录失败'));
  } finally {
    creatingTarget.value = false;
  }
}

/** 日志行的时间戳（后端格式 ``[HH:MM:SS] 内容``）。 */
function logTime(line: string): string {
  const m = /^\[(\d{2}:\d{2}:\d{2})\]/.exec(line);
  return m?.[1] ?? '';
}

/** 去掉时间戳后的内容。 */
function logText(line: string): string {
  return line.replace(/^\[\d{2}:\d{2}:\d{2}\]\s*/, '');
}
</script>

<style scoped>
.uploads-page {
  min-height: 100%;
}

.uploads-grid {
  padding: 0 var(--sp-8) var(--sp-8);
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
  gap: var(--sp-5);
  align-items: start;
}

.uploads-list-col {
  min-width: 0;
}

.uploads-empty {
  padding: var(--sp-8) 0;
}

.upload-cards {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.upload-card {
  position: relative;
  background: var(--bg-surface);
  border: 1px solid var(--border-hairline);
  border-radius: var(--r-md);
  box-shadow: var(--shadow-sm);
  overflow: hidden;
  transition:
    border-color var(--t-fast) var(--ease),
    box-shadow var(--t-fast) var(--ease);
}

.upload-card:hover {
  border-color: var(--border-strong);
}

.upload-card--active {
  border-color: var(--accent-red);
  box-shadow: inset 3px 0 0 var(--accent-red);
}

.upload-card--disabled {
  opacity: 0.72;
}

.upload-card__head {
  padding: var(--sp-3) var(--sp-4) 0;
}

.upload-card--active .upload-card__head {
  background: var(--bg-active);
  padding-bottom: var(--sp-2);
  border-bottom: 1px solid var(--border-hairline);
}

.upload-card__select {
  width: 100%;
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-wrap: wrap;
  border: none;
  background: transparent;
  padding: 0;
  text-align: left;
  cursor: pointer;
}

.upload-card__name {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
}

.upload-card__body {
  width: 100%;
  border: none;
  background: transparent;
  padding: var(--sp-3) var(--sp-4);
  text-align: left;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.upload-path {
  padding: var(--sp-2) var(--sp-3);
  border-radius: var(--r-sm);
  background: var(--bg-inset);
  color: var(--text-primary);
  font-size: 12.5px;
}

.channel-box {
  padding: var(--sp-2) var(--sp-3);
  border-radius: var(--r-sm);
  background: var(--bg-hover);
  border: 1px solid var(--border-hairline);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.channel-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-3);
  flex-wrap: wrap;
}

.channel-row__label {
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--text-secondary);
}

.channel-row__val {
  font-size: var(--text-xs);
  color: var(--text-primary);
}

.upload-card__foot {
  padding: var(--sp-2) var(--sp-4) var(--sp-3);
  border-top: 1px solid var(--border-hairline);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
  flex-wrap: wrap;
}

.upload-card__actions {
  display: flex;
  align-items: center;
}

.inspector-card {
  position: sticky;
  top: var(--sp-4);
  background: var(--bg-surface);
  border: 1px solid var(--border-hairline);
  border-radius: var(--r-md);
  box-shadow: var(--shadow-sm);
  padding: var(--sp-4) var(--sp-5);
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.inspector-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
  padding-bottom: var(--sp-3);
  border-bottom: 1px solid var(--border-hairline);
}

.inspector-card__title-wrap {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  min-width: 0;
}

.inspector-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--text-tertiary);
  flex-shrink: 0;
}

.inspector-dot--active {
  background: var(--accent-red);
}

.inspector-card__title {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.inspector-card__eyebrow {
  font-size: var(--text-2xs);
  color: var(--text-tertiary);
  letter-spacing: 0.08em;
}

.inspector-actions {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-wrap: wrap;
}

.telemetry-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-3);
}

.telemetry-tile {
  background: var(--bg-inset);
  border: 1px solid var(--border-hairline);
  border-radius: var(--r-sm);
  padding: var(--sp-3);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.telemetry-tile__label {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.telemetry-tile__val {
  font-size: 16px;
  font-weight: 700;
  color: var(--text-primary);
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.inspector-meta {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  font-size: var(--text-xs);
}

.inspector-meta__row {
  display: flex;
  justify-content: space-between;
  gap: var(--sp-3);
  align-items: flex-start;
  padding: 4px 0;
  border-bottom: 1px solid var(--border-hairline);
}

.inspector-meta__row:last-child {
  border-bottom: none;
}

.sync-tag {
  margin-left: 6px;
}

.terminal-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--status-green);
}

.terminal-empty {
  color: var(--text-terminal-muted);
  text-align: center;
  padding: var(--sp-4) 0;
}

/* 长 ASCII 串（路径 / 文件名）无自然断点——anywhere 允许任意字符间断行 */
.break-any {
  overflow-wrap: anywhere;
}

.hint {
  margin-top: 4px;
}

.error-text {
  color: var(--status-red);
}

.target-picker {
  width: 100%;
}

.candidate-box {
  margin-top: 8px;
  width: 100%;
}

@media (max-width: 1080px) {
  .uploads-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .inspector-card {
    position: static;
  }
}

@media (max-width: 991px) {
  .uploads-grid {
    padding: 0 var(--sp-5) var(--sp-6);
  }
}

@media (max-width: 767px) {
  .uploads-grid {
    padding: 0 var(--sp-3) var(--sp-5);
  }
}
</style>
