<script setup lang="ts">
import zhCN from 'ant-design-vue/es/locale/zh_CN';

const theme = {
  token: {
    colorPrimary: '#E85046',
    colorText: '#1A1815',
    colorBgBase: '#F8F6F1',
    colorBgContainer: '#FFFFFF',
    colorBorder: '#E6E0D6',
    colorBorderSecondary: '#E6E0D6',
    colorTextSecondary: '#666055',
    colorTextTertiary: '#91897B',
    colorSuccess: '#15803D',
    colorWarning: '#B45309',
    colorError: '#B91C1C',
    colorInfo: '#2563EB',
    borderRadius: 8,
    fontFamily:
      '"Inter", "PingFang SC", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", sans-serif',
  },
};
</script>

<template>
  <a-config-provider :locale="zhCN" :theme="theme">
    <RouterView />
  </a-config-provider>
</template>
