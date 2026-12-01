<template>
  <a-card size="small" :title="title">
    <template #extra>
      <a-space :size="6">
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
import { computed } from 'vue';
import { ArrowLeftOutlined, FolderOutlined, RollbackOutlined } from '@ant-design/icons-vue';
import type { DirEntry } from '../types';

const props = defineProps<{
  title: string;
  stack: DirEntry[];
  dirs: DirEntry[];
  loading?: boolean;
}>();

const emit = defineEmits<{
  (e: 'open', dir: DirEntry): void;
  (e: 'go', index: number): void;
}>();

const canGoUp = computed(() => props.stack.length > 1);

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
