<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { message } from 'ant-design-vue';
import { useAuthStore } from '../stores/auth';
import EnvTab from './settings/EnvTab.vue';
import PageHeader from '../components/PageHeader.vue';
import { errMsg, mediaApi } from '../api';
import type { ScrapeConfig } from '../types';

/**
 * 设置页（环境变量与全局凭据配置）。
 *
 * - 环境变量配置（`<EnvTab />`）：部署级字符串设置（重启后保持）。
 * - TMDB 凭据：全局共享的 TMDB API Key（永不回显明文，供所有整理/刮削任务共用）。
 * - 媒体库域的「签名密钥」是域内配置，仍在 `/media-settings`。
 */
const auth = useAuthStore();

const tmdbHasKey = ref(false);
const tmdbKeyInput = ref('');
const savingKey = ref(false);

async function loadTmdbStatus(): Promise<void> {
  try {
    const cfg = await mediaApi.get<ScrapeConfig>('/scrape/config');
    tmdbHasKey.value = cfg.has_key;
  } catch {
    // 忽略加载失败，不影响其它设置项
  }
}

async function saveTmdbKey(): Promise<void> {
  const key = tmdbKeyInput.value.trim();
  if (!key) return;
  savingKey.value = true;
  try {
    const cfg = await mediaApi.put<ScrapeConfig>('/scrape/config', {
      tmdb_api_key: key,
    });
    tmdbHasKey.value = cfg.has_key;
    tmdbKeyInput.value = '';
    message.success('TMDB API Key 已保存');
  } catch (e) {
    message.error(errMsg(e, '保存失败'));
  } finally {
    savingKey.value = false;
  }
}

onMounted(() => {
  void loadTmdbStatus();
});
</script>

<template>
  <div>
    <PageHeader eyebrow="系统 · SETTINGS" title="设置" sub="环境变量与全局凭据配置（重启后保持）">
      <template #sub>
        当前会话 · <span class="mono">{{ auth.username }}</span>
      </template>
    </PageHeader>

    <hr class="divider-hairline" style="margin: 0" />

    <section class="section">
      <a-card size="small" class="tmdb-card">
        <template #title>
          TMDB 凭据
          <a-tag :color="tmdbHasKey ? 'green' : 'orange'" class="tmdb-tag">
            {{ tmdbHasKey ? '已配置' : '未配置' }}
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
                tmdbHasKey ? '已配置（留空 = 不修改）' : '请输入 TMDB API Key（免费申请）'
              "
            />
          </a-col>
          <a-col :xs="24" :md="12">
            <span class="tmdb-note">
              所有整理与刮削定时任务共用此密钥；保存后永不回显明文，修改即刻生效。
            </span>
          </a-col>
        </a-row>
      </a-card>
    </section>

    <section class="section">
      <EnvTab />
    </section>
  </div>
</template>

<style scoped>
.tmdb-card {
  max-width: 720px;
}
.tmdb-tag {
  margin-left: 8px;
}
.tmdb-note {
  color: var(--text-tertiary, #999);
  font-size: var(--text-xs, 12px);
}
</style>
