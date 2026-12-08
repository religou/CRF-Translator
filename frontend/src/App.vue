<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const active = computed(() => route.path)
</script>

<template>
  <el-menu mode="horizontal" :default-active="active" router>
    <el-menu-item index="/jobs">翻译任务</el-menu-item>
    <el-menu-item index="/terms">术语库</el-menu-item>
    <el-menu-item index="/candidates">候选术语</el-menu-item>
  </el-menu>
  <main class="page">
    <router-view />
  </main>
</template>

<style>
body {
  margin: 0;
  font-family: 'PingFang SC', 'Microsoft YaHei', sans-serif;
}
.page {
  padding: 16px 24px;
}
.toolbar {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 12px;
  flex-wrap: wrap;
}
.pager {
  margin-top: 12px;
  justify-content: flex-end;
}
</style>
