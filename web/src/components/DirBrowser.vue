<template>
  <a-card size="small" :title="title">
    <template #extra>
      <a-space :size="6" wrap>
        <a-button v-if="creatable" size="small" type="link" class="create-btn" @click="startCreate">
          <template #icon><PlusOutlined /></template>
          新建目录
        </a-button>
        <a-button v-if="canGoUp" size="small" type="link" class="up-btn" @click="goUp">
          <template #icon><ArrowLeftOutlined /></template>
          返回上一级
        </a-button>
        <a-tag color="blue">{{ currentName }}</a-tag>
      </a-space>
    </template>

    <a-breadcrumb class="crumb">
      <a-breadcrumb-item v-for="(c, i) in stack" :key="`${i}-${c.id}`">
        <button v-if="i < stack.length - 1" type="button" class="crumb-link" @click="emit('go', i)">
          {{ crumbName(c) }}
        </button>
        <span v-else>{{ crumbName(c) }}</span>
      </a-breadcrumb-item>
    </a-breadcrumb>

    <div v-if="showCreate" class="create-row">
      <a-input
        v-model:value="newName"
        class="create-name"
        size="small"
        :maxlength="MAX_DIR_NAME_LEN"
        placeholder="新目录名（只允许一层）"
        :disabled="creating"
        @press-enter="submitCreate"
      />
      <a-button
        size="small"
        type="primary"
        :loading="creating"
        :disabled="!canSubmit"
        @click="submitCreate"
      >
        创建
      </a-button>
      <a-button size="small" :disabled="creating" @click="cancelCreate"> 取消 </a-button>
    </div>
    <div v-if="showCreate && nameError" class="name-error">{{ nameError }}</div>

    <a-spin :spinning="loading">
      <div class="dir-list">
        <button v-if="canGoUp" type="button" class="dir-item dir-up" @click="goUp">
          <RollbackOutlined />
          <span class="dir-name">..（返回上一级）</span>
        </button>
        <div v-for="d in dirs" :key="d.id" class="dir-item" @click="emit('open', d)">
          <FolderOutlined />
          <span class="dir-name">{{ d.name }}</span>
        </div>
        <span v-if="!dirs.length && !loading" class="muted">（没有可进入的子目录）</span>
      </div>
    </a-spin>
  </a-card>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import {
  ArrowLeftOutlined,
  FolderOutlined,
  PlusOutlined,
  RollbackOutlined,
} from '@ant-design/icons-vue';
import type { DirEntry } from '../types';
import { MAX_DIR_NAME_LEN, dirNameError, isValidDirName, normalizeDirName } from '../utils/dirName';

const props = defineProps<{
  title: string;
  stack: DirEntry[];
  dirs: DirEntry[];
  loading?: boolean;
  /** 是否显示「新建目录」入口（默认关——其它使用点零影响） */
  creatable?: boolean;
  /** 新建请求进行中（输入框与按钮禁用） */
  creating?: boolean;
}>();

const emit = defineEmits<{
  (e: 'open', dir: DirEntry): void;
  (e: 'go', index: number): void;
  /** 用户提交了新目录名（**已 trim**；父组件负责调接口） */
  (e: 'create', name: string): void;
}>();

const canGoUp = computed(() => props.stack.length > 1);

/** 内联新建行是否展开 */
const showCreate = ref(false);
/** 输入框里的原始名字 */
const newName = ref('');

/** 名字不合法的原因（空串 = 合法 / 暂无输入） */
const nameError = computed(() => (newName.value ? dirNameError(newName.value) : ''));

/** 「创建」按钮是否可点（名字合法且没有请求在途） */
const canSubmit = computed(() => isValidDirName(newName.value) && !props.creating);

/** 当前目录 id（进入任何目录都会变） */
const currentId = computed(() => {
  const last = props.stack[props.stack.length - 1];
  return last ? last.id : '';
});

/**
 * 进入新目录即收起新建行并清空输入。
 *
 * 新建成功后父组件会**进入新目录**（同步或异步，取决于模式）→ 面包屑
 * 变化 → 行自动收起。请求失败时面包屑不变 → 用户输入保留，可直接重试。
 */
watch(currentId, () => {
  if (showCreate.value) cancelCreate();
});

function startCreate(): void {
  newName.value = '';
  showCreate.value = true;
}

function cancelCreate(): void {
  showCreate.value = false;
  newName.value = '';
}

/** 提交新建（名字非法或请求在途时忽略）。 */
function submitCreate(): void {
  if (!canSubmit.value) return;
  emit('create', normalizeDirName(newName.value));
}

const currentName = computed(() => {
  const last = props.stack[props.stack.length - 1];
  return last ? crumbName(last) : '—';
});

function goUp(): void {
  if (props.stack.length > 1) {
    emit('go', props.stack.length - 2);
  }
}

/**
 * 面包屑上显示的**目录名**（不是完整路径）。
 *
 * 本地目录浏览器的 ``id`` 是**完整路径**（如 ``/mnt/remotes/.../home``），
 * 直接显示会占满整行。取最后一段即可。
 */
function crumbName(entry: DirEntry): string {
  const name = entry.name;
  if (name) return name;
  const parts = entry.id.split('/').filter(Boolean);
  return parts.length ? (parts[parts.length - 1] ?? '/') : '/';
}
</script>

<style scoped>
.up-btn {
  padding: 0 4px;
  height: auto;
  line-height: 1.4;
}

.create-btn {
  padding: 0 4px;
  height: auto;
  line-height: 1.4;
}

.create-row {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
}

.create-name {
  flex: 1;
  min-width: 0;
}

.name-error {
  margin: -4px 0 8px;
  color: #ff4d4f;
  font-size: 12px;
}

.crumb {
  margin-bottom: 8px;
  font-size: 12px;
}

.crumb-link {
  padding: 0;
  border: 0;
  background: transparent;
  color: #1677ff;
  font: inherit;
  cursor: pointer;
}

.crumb-link:hover {
  color: #4096ff;
  text-decoration: underline;
}

.dir-list {
  max-height: 240px;
  overflow-y: auto;
  border: 1px solid #f0f0f0;
  border-radius: 4px;
  padding: 4px;
}

.dir-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 8px;
  border-radius: 4px;
  cursor: pointer;
  font-size: 13px;
}

.dir-item:hover {
  background: #f5f8ff;
}

.dir-up {
  width: 100%;
  border: 0;
  background: transparent;
  color: #1677ff;
  text-align: left;
  font-family: inherit;
}

.dir-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.muted {
  color: #999;
  font-size: 12px;
}
</style>
