<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import type { UploadFile } from 'element-plus'
import {
  cancelJob,
  errorMessage,
  formatTime,
  getConfig,
  jobDualUrl,
  jobMonoUrl,
  jobSnapshotUrl,
  listJobs,
  retryJob,
  uploadJob,
} from '../api'
import type { Job, TranslationDirection } from '../api'

const maxUploadMb = ref(500)
const file = ref<File | null>(null)
const direction = ref<TranslationDirection | ''>('')
const translateTableText = ref(true)
const autoExtractTerms = ref(false)
const uploading = ref(false)
const uploadPercent = ref(0)

const jobs = ref<Job[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const q = ref('')
const loading = ref(false)
let timer: ReturnType<typeof setInterval> | undefined

function onFileChange(uploadFile: UploadFile) {
  const raw = uploadFile.raw ?? null
  if (!raw) return
  if (!raw.name.toLowerCase().endsWith('.pdf')) {
    ElMessage.error('只接受 PDF 文件')
    file.value = null
    return
  }
  if (raw.size > maxUploadMb.value * 1024 * 1024) {
    ElMessage.error(`文件超过 ${maxUploadMb.value} MB 上限`)
    file.value = null
    return
  }
  file.value = raw
}

async function submit() {
  if (!file.value) {
    ElMessage.warning('请选择 PDF 文件')
    return
  }
  if (!direction.value) {
    ElMessage.warning('请选择翻译方向')
    return
  }
  const form = new FormData()
  form.append('file', file.value)
  form.append('direction', direction.value)
  form.append('translate_table_text', String(translateTableText.value))
  form.append('auto_extract_terms', String(autoExtractTerms.value))
  uploading.value = true
  uploadPercent.value = 0
  try {
    await uploadJob(form, (p) => (uploadPercent.value = p))
    ElMessage.success('已创建翻译任务')
    file.value = null
    await load()
  } catch (err) {
    ElMessage.error(errorMessage(err))
  } finally {
    uploading.value = false
  }
}

async function load() {
  loading.value = true
  try {
    const data = await listJobs({ q: q.value || undefined, page: page.value, page_size: pageSize.value })
    jobs.value = data.items
    total.value = data.total
  } catch (err) {
    ElMessage.error(errorMessage(err))
  } finally {
    loading.value = false
  }
}

async function refresh() {
  try {
    const data = await listJobs({ q: q.value || undefined, page: page.value, page_size: pageSize.value })
    jobs.value = data.items
    total.value = data.total
  } catch {
    // 定时刷新失败时静默，下次再试
  }
}

function search() {
  page.value = 1
  load()
}

async function onCancel(job: Job) {
  try {
    await cancelJob(job.id)
    ElMessage.success('已取消翻译任务')
    await load()
  } catch (err) {
    ElMessage.error(errorMessage(err))
  }
}

async function onRetry(job: Job) {
  try {
    await retryJob(job.id)
    ElMessage.success('已重新创建翻译任务')
    await load()
  } catch (err) {
    ElMessage.error(errorMessage(err))
  }
}

const isActive = (job: Job) => job.status === 'queued' || job.status === 'running'
const canRetry = (job: Job) => !isActive(job) && !job.files_purged

onMounted(async () => {
  try {
    maxUploadMb.value = (await getConfig()).max_upload_mb
  } catch (err) {
    ElMessage.error(errorMessage(err))
  }
  await load()
  timer = setInterval(refresh, 3000)
})

onUnmounted(() => {
  if (timer) clearInterval(timer)
})
</script>

<template>
  <el-card header="上传 PDF 文件">
    <el-form label-width="120px">
      <el-form-item label="PDF 文件">
        <el-upload
          :auto-upload="false"
          :show-file-list="false"
          accept=".pdf,application/pdf"
          :on-change="onFileChange"
        >
          <el-button>选择文件</el-button>
        </el-upload>
        <span style="margin-left: 12px">{{ file ? file.name : `未选择文件（最大 ${maxUploadMb} MB）` }}</span>
      </el-form-item>
      <el-form-item label="翻译方向" required>
        <el-radio-group v-model="direction">
          <el-radio value="en2zh">英译中</el-radio>
          <el-radio value="zh2en">中译英</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="表格文字翻译">
        <el-switch v-model="translateTableText" />
      </el-form-item>
      <el-form-item label="自动术语抽取">
        <el-switch v-model="autoExtractTerms" />
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="uploading" @click="submit">上传并翻译</el-button>
      </el-form-item>
      <el-form-item v-if="uploading" label="上传进度">
        <el-progress :percentage="uploadPercent" style="width: 400px" />
      </el-form-item>
    </el-form>
  </el-card>

  <el-card header="翻译任务" style="margin-top: 16px">
    <div class="toolbar">
      <el-input v-model="q" placeholder="按文件名搜索" clearable style="width: 260px" @keyup.enter="search" @clear="search" />
      <el-button @click="search">搜索</el-button>
    </div>
    <el-table v-loading="loading" :data="jobs" border>
      <el-table-column prop="filename" label="文件名" min-width="220" />
      <el-table-column prop="direction_label" label="翻译方向" width="100" />
      <el-table-column label="状态" min-width="220">
        <template #default="{ row }">
          <span v-if="row.status === 'queued'">排队中（第 {{ row.queue_position }} 位）</span>
          <div v-else-if="row.status === 'running'">
            <span>运行中</span>
            <el-progress :percentage="Math.round(row.progress)" />
            <span v-if="row.stage_label" style="color: #909399">{{ row.stage_label }}</span>
          </div>
          <span v-else-if="row.status === 'failed'" style="color: #f56c6c">失败（{{ row.error_message }}）</span>
          <span v-else>{{ row.status_label }}</span>
        </template>
      </el-table-column>
      <el-table-column label="创建时间" width="180">
        <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" min-width="300">
        <template #default="{ row }">
          <el-button v-if="isActive(row)" link type="danger" @click="onCancel(row)">取消</el-button>
          <el-link v-if="row.has_dual_pdf" type="primary" :href="jobDualUrl(row.id)" style="margin-right: 12px">下载双语对照 PDF</el-link>
          <el-link v-if="row.has_mono_pdf" type="primary" :href="jobMonoUrl(row.id)" style="margin-right: 12px">下载纯译文 PDF</el-link>
          <el-link v-if="row.has_snapshot" type="primary" :href="jobSnapshotUrl(row.id)" style="margin-right: 12px">下载术语快照</el-link>
          <el-button v-if="canRetry(row)" link type="primary" @click="onRetry(row)">重试</el-button>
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
