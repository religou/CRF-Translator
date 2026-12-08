<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import axios from 'axios'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { FormInstance, FormRules, UploadFile } from 'element-plus'
import {
  APPLICABLE_DIRECTION_OPTIONS,
  createTerm,
  deleteTerm,
  describeConflict,
  errorMessage,
  formatTime,
  importTerms,
  listTerms,
  termsExportUrl,
  termsTemplateUrl,
  updateTerm,
} from '../api'
import type { ApplicableDirection, Conflict, Term, TermInput } from '../api'

const terms = ref<Term[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const q = ref('')
const directionFilter = ref<ApplicableDirection | ''>('')
const loading = ref(false)

async function load() {
  loading.value = true
  try {
    const data = await listTerms({
      q: q.value || undefined,
      applicable_direction: directionFilter.value || undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    terms.value = data.items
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

// 新增 / 编辑
const dialogVisible = ref(false)
const editingId = ref<number | null>(null)
const saving = ref(false)
const formRef = ref<FormInstance>()
const form = reactive<TermInput>({ zh: '', en: '', applicable_direction: 'both', note: '' })
const formConflicts = ref<Conflict[]>([])
const rules: FormRules = {
  zh: [{ required: true, whitespace: true, message: '请输入中文', trigger: 'blur' }],
  en: [{ required: true, whitespace: true, message: '请输入英文', trigger: 'blur' }],
}

function openCreate() {
  editingId.value = null
  Object.assign(form, { zh: '', en: '', applicable_direction: 'both', note: '' })
  formConflicts.value = []
  dialogVisible.value = true
}

function openEdit(term: Term) {
  editingId.value = term.id
  Object.assign(form, {
    zh: term.zh,
    en: term.en,
    applicable_direction: term.applicable_direction,
    note: term.note ?? '',
  })
  formConflicts.value = []
  dialogVisible.value = true
}

async function save() {
  if (!(await formRef.value?.validate().catch(() => false))) return
  const body: TermInput = { ...form, note: form.note?.trim() ? form.note.trim() : null }
  saving.value = true
  formConflicts.value = []
  try {
    if (editingId.value == null) {
      await createTerm(body)
      ElMessage.success('已新增术语')
    } else {
      await updateTerm(editingId.value, body)
      ElMessage.success('已保存术语')
    }
    dialogVisible.value = false
    await load()
  } catch (err) {
    if (axios.isAxiosError(err) && err.response?.status === 409) {
      formConflicts.value = err.response.data?.detail?.conflicts ?? []
    }
    ElMessage.error(errorMessage(err))
  } finally {
    saving.value = false
  }
}

async function onDelete(term: Term) {
  try {
    await ElMessageBox.confirm(`确定删除术语“${term.zh} / ${term.en}”吗？`, '删除术语', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  try {
    await deleteTerm(term.id)
    ElMessage.success('已删除术语')
    await load()
  } catch (err) {
    ElMessage.error(errorMessage(err))
  }
}

// 导入
const importing = ref(false)
const importErrorVisible = ref(false)
const importErrorTitle = ref('')
const importErrors = ref<string[]>([])

async function onImportChange(uploadFile: UploadFile) {
  const raw = uploadFile.raw
  if (!raw) return
  if (!raw.name.toLowerCase().endsWith('.xlsx')) {
    ElMessage.error('只接受 .xlsx 文件')
    return
  }
  importing.value = true
  try {
    const result = await importTerms(raw)
    ElMessage.success(`已导入 ${result.imported} 条术语`)
    search()
  } catch (err) {
    const status = axios.isAxiosError(err) ? err.response?.status : undefined
    const detail = axios.isAxiosError(err) ? err.response?.data?.detail : undefined
    if (status === 409 && detail?.conflicts) {
      importErrorTitle.value = detail.message
      importErrors.value = (detail.conflicts as Conflict[]).map(describeConflict)
      importErrorVisible.value = true
    } else if (status === 422 && detail?.invalid_rows) {
      importErrorTitle.value = detail.message
      importErrors.value = (detail.invalid_rows as { row: number; reason: string }[]).map(
        (r) => `第 ${r.row} 行：${r.reason}`,
      )
      importErrorVisible.value = true
    } else {
      ElMessage.error(errorMessage(err))
    }
  } finally {
    importing.value = false
  }
}

onMounted(load)
</script>

<template>
  <el-card header="术语库">
    <div class="toolbar">
      <el-input v-model="q" placeholder="搜索中文或英文" clearable style="width: 240px" @keyup.enter="search" @clear="search" />
      <el-select v-model="directionFilter" placeholder="适用方向" clearable style="width: 140px" @change="search">
        <el-option v-for="o in APPLICABLE_DIRECTION_OPTIONS" :key="o.value" :label="o.label" :value="o.value" />
      </el-select>
      <el-button @click="search">搜索</el-button>
      <span style="flex: 1" />
      <el-button type="primary" @click="openCreate">新增术语</el-button>
      <el-button tag="a" :href="termsTemplateUrl()">下载模板</el-button>
      <el-upload :auto-upload="false" :show-file-list="false" accept=".xlsx" :on-change="onImportChange">
        <el-button :loading="importing">导入</el-button>
      </el-upload>
      <el-button tag="a" :href="termsExportUrl()">导出</el-button>
    </div>
    <el-table v-loading="loading" :data="terms" border>
      <el-table-column prop="zh" label="中文" min-width="160" />
      <el-table-column prop="en" label="英文" min-width="160" />
      <el-table-column prop="applicable_direction_label" label="适用方向" width="110" />
      <el-table-column prop="note" label="备注" min-width="160" />
      <el-table-column label="最后修改时间" width="180">
        <template #default="{ row }">{{ formatTime(row.updated_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="140">
        <template #default="{ row }">
          <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
          <el-button link type="danger" @click="onDelete(row)">删除</el-button>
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

  <el-dialog v-model="dialogVisible" :title="editingId == null ? '新增术语' : '编辑术语'" width="520px">
    <el-form ref="formRef" :model="form" :rules="rules" label-width="90px">
      <el-form-item label="中文" prop="zh">
        <el-input v-model="form.zh" maxlength="500" />
      </el-form-item>
      <el-form-item label="英文" prop="en">
        <el-input v-model="form.en" maxlength="500" />
      </el-form-item>
      <el-form-item label="适用方向">
        <el-select v-model="form.applicable_direction">
          <el-option v-for="o in APPLICABLE_DIRECTION_OPTIONS" :key="o.value" :label="o.label" :value="o.value" />
        </el-select>
      </el-form-item>
      <el-form-item label="备注">
        <el-input v-model="form.note" type="textarea" maxlength="1000" />
      </el-form-item>
    </el-form>
    <el-alert v-if="formConflicts.length" type="error" :closable="false" title="与术语库中已有术语冲突">
      <div v-for="(c, i) in formConflicts" :key="i">{{ describeConflict(c) }}</div>
    </el-alert>
    <template #footer>
      <el-button @click="dialogVisible = false">取消</el-button>
      <el-button type="primary" :loading="saving" @click="save">保存</el-button>
    </template>
  </el-dialog>

  <el-dialog v-model="importErrorVisible" title="导入失败" width="640px">
    <p>{{ importErrorTitle }}</p>
    <ul style="max-height: 400px; overflow: auto">
      <li v-for="(e, i) in importErrors" :key="i">{{ e }}</li>
    </ul>
    <template #footer>
      <el-button type="primary" @click="importErrorVisible = false">知道了</el-button>
    </template>
  </el-dialog>
</template>
