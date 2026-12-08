<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  APPLICABLE_DIRECTION_OPTIONS,
  approveCandidates,
  describeConflict,
  errorMessage,
  listCandidates,
  rejectCandidates,
} from '../api'
import type { ApplicableDirection, Candidate } from '../api'

interface Row extends Candidate {
  applicable_direction: ApplicableDirection
  note: string
  conflicts: string[]
}

const rows = ref<Row[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const q = ref('')
const loading = ref(false)
const selected = ref<Row[]>([])
const expandedKeys = computed(() => rows.value.filter((r) => r.conflicts.length).map((r) => r.id))

async function load() {
  loading.value = true
  try {
    const data = await listCandidates({ q: q.value || undefined, page: page.value, page_size: pageSize.value })
    rows.value = data.items.map((c) => ({ ...c, applicable_direction: 'both', note: '', conflicts: [] }))
    total.value = data.total
  } catch (err) {
    ElMessage.error(errorMessage(err))
  } finally {
    loading.value = false
  }
}

function search() {
  page.value = 1
  load()
}

async function approve(targets: Row[]) {
  if (!targets.length) {
    ElMessage.warning('请先选择候选术语')
    return
  }
  for (const r of targets) {
    if (!r.zh.trim() || !r.en.trim()) {
      ElMessage.warning('中文和英文不能为空')
      return
    }
  }
  try {
    const result = await approveCandidates(
      targets.map((r) => ({
        id: r.id,
        zh: r.zh.trim(),
        en: r.en.trim(),
        applicable_direction: r.applicable_direction,
        note: r.note.trim() ? r.note.trim() : null,
      })),
    )
    const conflictMap = new Map(result.conflicts.map((c) => [c.id, c.conflicts.map(describeConflict)]))
    const removed = new Set([...result.approved, ...result.missing])
    for (const r of targets) r.conflicts = conflictMap.get(r.id) ?? []
    rows.value = rows.value.filter((r) => !removed.has(r.id))
    total.value = Math.max(total.value - removed.size, 0)
    if (result.approved.length) ElMessage.success(`已通过 ${result.approved.length} 条`)
    if (result.conflicts.length) ElMessage.error(`${result.conflicts.length} 条与术语库中已有术语冲突，未通过`)
  } catch (err) {
    ElMessage.error(errorMessage(err))
  }
}

async function reject(targets: Row[]) {
  if (!targets.length) {
    ElMessage.warning('请先选择候选术语')
    return
  }
  try {
    await ElMessageBox.confirm(`确定驳回选中的 ${targets.length} 条候选术语吗？`, '驳回候选术语', {
      type: 'warning',
      confirmButtonText: '驳回',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  try {
    const result = await rejectCandidates(targets.map((r) => r.id))
    const ids = new Set(targets.map((r) => r.id))
    rows.value = rows.value.filter((r) => !ids.has(r.id))
    total.value = Math.max(total.value - result.rejected, 0)
    ElMessage.success(`已驳回 ${result.rejected} 条`)
  } catch (err) {
    ElMessage.error(errorMessage(err))
  }
}

onMounted(load)
</script>

<template>
  <el-card header="候选术语">
    <div class="toolbar">
      <el-input v-model="q" placeholder="搜索中文或英文" clearable style="width: 240px" @keyup.enter="search" @clear="search" />
      <el-button @click="search">搜索</el-button>
      <span style="flex: 1" />
      <el-button type="primary" @click="approve(selected)">通过所选</el-button>
      <el-button type="danger" @click="reject(selected)">驳回所选</el-button>
    </div>
    <el-table
      v-loading="loading"
      :data="rows"
      row-key="id"
      :expand-row-keys="expandedKeys"
      border
      @selection-change="(v: Row[]) => (selected = v)"
    >
      <el-table-column type="selection" width="45" />
      <el-table-column type="expand" width="1">
        <template #default="{ row }">
          <div v-for="(text, i) in row.conflicts" :key="i" style="color: #f56c6c; padding: 0 16px">{{ text }}</div>
        </template>
      </el-table-column>
      <el-table-column label="中文" min-width="180">
        <template #default="{ row }"><el-input v-model="row.zh" maxlength="500" /></template>
      </el-table-column>
      <el-table-column label="英文" min-width="180">
        <template #default="{ row }"><el-input v-model="row.en" maxlength="500" /></template>
      </el-table-column>
      <el-table-column label="适用方向" width="130">
        <template #default="{ row }">
          <el-select v-model="row.applicable_direction">
            <el-option v-for="o in APPLICABLE_DIRECTION_OPTIONS" :key="o.value" :label="o.label" :value="o.value" />
          </el-select>
        </template>
      </el-table-column>
      <el-table-column label="备注" min-width="160">
        <template #default="{ row }"><el-input v-model="row.note" maxlength="1000" /></template>
      </el-table-column>
      <el-table-column prop="source_filename" label="来源翻译任务" min-width="180" />
      <el-table-column label="操作" width="130">
        <template #default="{ row }">
          <el-button link type="primary" @click="approve([row])">通过</el-button>
          <el-button link type="danger" @click="reject([row])">驳回</el-button>
        </template>
      </el-table-column>
    </el-table>
    <el-pagination
      class="pager"
      v-model:current-page="page"
      v-model:page-size="pageSize"
      :total="total"
      :page-sizes="[10, 20, 50, 100]"
      layout="total, sizes, prev, pager, next"
      @current-change="load"
      @size-change="search"
    />
  </el-card>
</template>
