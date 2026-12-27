<script setup lang="ts">
/**
 * 添加平台数据源弹窗（P-22）：支持接入四种只读数据库（MySQL / PostgreSQL / SQL Server / Doris）
 * 或登记平台文件来源（Excel / CSV）。提交携带幂等键；创建完成后可在同弹窗内执行连接测试与读取结构。
 */
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  FormField,
  Input,
} from '@agent-studio/ui'
import {
  ArrowRight,
  Database,
  Eye,
  EyeOff,
  FileSpreadsheet,
  LoaderCircle,
  PlugZap,
  RefreshCw,
} from '@lucide/vue'
import { computed, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, call } from '@/api/client'
import { IdempotentSubmission } from '@/api/idempotency'
import { isProblem } from '@/api/problem'
import type { components } from '@/api/schema'
import NoticeBar from '@/components/NoticeBar.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import {
  connectionCodeLabel,
  consistencyMeta,
  DATABASE_KINDS,
  databaseKindMeta,
  FILE_SOURCE_KINDS,
  isDatabaseKind,
  sourceKindLabel,
  type DatabaseKind,
  type FileSourceKind,
} from './format'

type Schemas = components['schemas']

/** 控制弹窗显示与关闭。 */
const open = defineModel<boolean>('open', { required: true })

const emit = defineEmits<{
  /** 数据源创建成功后通知列表刷新。 */
  created: [source: Schemas['AdminSourceDetail']]
}>()

const router = useRouter()
const submission = new IdempotentSubmission()

/** 接入分类：数据库或平台文件。 */
const category = ref<'database' | 'file'>('database')
const showPassword = ref(false)
const submitting = ref(false)
const formError = ref('')

const form = reactive({
  name: '',
  dbKind: 'postgresql' as DatabaseKind,
  fileKind: 'excel' as FileSourceKind,
  host: '',
  port: 5432,
  databaseName: '',
  schemaText: 'public',
  username: '',
  password: '',
  tlsMode: 'verify_full' as Schemas['ConnectionCreate']['tls_mode'],
  timezone: 'Asia/Shanghai',
  maxConcurrency: 4,
})

const fieldErrors = reactive({
  name: '',
  host: '',
  port: '',
  databaseName: '',
  username: '',
  password: '',
  maxConcurrency: '',
})

/** 创建完成后的结果态，留在弹窗内引导测试连接与触发读取结构。 */
const createdSource = ref<Schemas['AdminSourceDetail'] | null>(null)
const testing = ref(false)
const testResult = ref<Schemas['ConnectionTestResult'] | null>(null)
const testError = ref('')
const introspecting = ref(false)
const introspectTaskId = ref<string | null>(null)
const introspectError = ref('')

const activeDbMeta = computed(() => databaseKindMeta(form.dbKind))
const createdIsDatabase = computed(
  () => createdSource.value !== null && isDatabaseKind(createdSource.value.kind),
)

/** 密码一旦成功提交即清空内存，避免后续二次打开残留。 */
function resetState() {
  category.value = 'database'
  showPassword.value = false
  submitting.value = false
  formError.value = ''
  form.name = ''
  form.dbKind = 'postgresql'
  form.fileKind = 'excel'
  form.host = ''
  form.port = 5432
  form.databaseName = ''
  form.schemaText = 'public'
  form.username = ''
  form.password = ''
  form.tlsMode = 'verify_full'
  form.timezone = 'Asia/Shanghai'
  form.maxConcurrency = 4
  clearFieldErrors()
  createdSource.value = null
  testing.value = false
  testResult.value = null
  testError.value = ''
  introspecting.value = false
  introspectTaskId.value = null
  introspectError.value = ''
  submission.done()
}

function clearFieldErrors() {
  fieldErrors.name = ''
  fieldErrors.host = ''
  fieldErrors.port = ''
  fieldErrors.databaseName = ''
  fieldErrors.username = ''
  fieldErrors.password = ''
  fieldErrors.maxConcurrency = ''
}

watch(open, (visible) => {
  if (!visible) resetState()
})

/** 切换数据库类型时同步默认端口与默认模式名。 */
function selectDbKind(nextKind: DatabaseKind) {
  const prevMeta = databaseKindMeta(form.dbKind)
  const nextMeta = databaseKindMeta(nextKind)
  form.dbKind = nextKind
  if (form.port === prevMeta.defaultPort || !form.port) {
    form.port = nextMeta.defaultPort
  }
  if (form.schemaText === prevMeta.defaultSchema || !form.schemaText.trim()) {
    form.schemaText = nextMeta.defaultSchema
  }
}

function parseSchemaNames(raw: string): string[] {
  return raw
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)
}

function validateForm(): boolean {
  clearFieldErrors()
  formError.value = ''
  let ok = true

  if (!form.name.trim()) {
    fieldErrors.name = '请填写数据源名称'
    ok = false
  }
  const maxConc = Number(form.maxConcurrency)
  if (!Number.isInteger(maxConc) || maxConc < 1 || maxConc > 64) {
    fieldErrors.maxConcurrency = '并发上限需为 1 至 64 的整数'
    ok = false
  }

  if (category.value === 'database') {
    if (!form.host.trim()) {
      fieldErrors.host = '请填写数据库主机地址'
      ok = false
    }
    const portNum = Number(form.port)
    if (!Number.isInteger(portNum) || portNum < 1 || portNum > 65535) {
      fieldErrors.port = '端口需在 1 至 65535 之间'
      ok = false
    }
    if (!form.databaseName.trim()) {
      fieldErrors.databaseName = '请填写数据库名'
      ok = false
    }
    if (!form.username.trim()) {
      fieldErrors.username = '请填写只读数据库账号'
      ok = false
    }
    if (!form.password) {
      fieldErrors.password = '请填写连接密码'
      ok = false
    }
  }
  return ok
}

async function handleCreate() {
  if (submitting.value || !validateForm()) return
  submitting.value = true
  formError.value = ''

  const body: Schemas['DatabaseSourceCreate'] | Schemas['FileSourceCreate'] =
    category.value === 'database'
      ? {
          kind: form.dbKind,
          name: form.name.trim(),
          timezone: form.timezone.trim() || 'Asia/Shanghai',
          max_concurrency: Number(form.maxConcurrency),
          connection: {
            host: form.host.trim(),
            port: Number(form.port),
            database_name: form.databaseName.trim(),
            schema_names: activeDbMeta.value.supportsSchemas
              ? parseSchemaNames(form.schemaText)
              : [],
            username: form.username.trim(),
            password: form.password,
            tls_mode: form.tlsMode,
          },
        }
      : {
          kind: form.fileKind,
          name: form.name.trim(),
          timezone: form.timezone.trim() || 'Asia/Shanghai',
          max_concurrency: Number(form.maxConcurrency),
        }

  // 密码不进入幂等指纹日志但包含在提交内容指纹中，保证改密后使用新幂等键
  const headers = submission.headers(body)
  try {
    const created = await call(
      api.POST('/api/v1/admin/sources', {
        body,
        params: { header: headers },
      }),
    )
    submission.done()
    // 密码只写不读，创建成功后立刻从内存清除
    form.password = ''
    createdSource.value = created
    emit('created', created)
    showToast(`已创建数据源「${created.name}」`)
  } catch (error) {
    formError.value = isProblem(error) ? error.detail : '创建数据源失败，请稍后重试'
  } finally {
    submitting.value = false
  }
}

async function runConnectionTest() {
  if (!createdSource.value || testing.value) return
  testing.value = true
  testError.value = ''
  try {
    testResult.value = await call(
      api.POST('/api/v1/admin/sources/{id}/connection-tests', {
        params: { path: { id: createdSource.value.id } },
      }),
    )
  } catch (error) {
    testError.value = isProblem(error) ? error.detail : '连接测试请求失败，请重试'
  } finally {
    testing.value = false
  }
}

async function triggerIntrospection() {
  if (!createdSource.value || introspecting.value) return
  introspecting.value = true
  introspectError.value = ''
  try {
    const task = await call(
      api.POST('/api/v1/admin/sources/{id}/introspections', {
        params: { path: { id: createdSource.value.id } },
      }),
    )
    introspectTaskId.value = task.task_id
    showToast('已提交结构读取任务')
  } catch (error) {
    introspectError.value = isProblem(error) ? error.detail : '触发读取结构失败，请稍后重试'
  } finally {
    introspecting.value = false
  }
}

async function goToConsole() {
  const id = createdSource.value?.id
  if (!id) return
  open.value = false
  await router.push({ name: 'admin-source-config', params: { sourceId: id } })
}
</script>

<template>
  <Dialog v-model:open="open">
    <DialogContent class="w-[min(94vw,600px)] max-w-[600px]">
      <div class="flex flex-col gap-3.5" data-source-create-dialog>
        <DialogHeader>
          <DialogTitle>
            {{ createdSource ? '数据源已登记，下一步验证连接' : '添加平台数据源' }}
          </DialogTitle>
          <DialogDescription>
            {{
              createdSource
                ? '新建来源默认处于「配置中」，表与字段均未开放。建议先测试只读连接并读取结构。'
                : '支持接入四种只读数据库或登记平台共享文件，保存后所有表和字段默认关闭。'
            }}
          </DialogDescription>
        </DialogHeader>

        <!-- 第一阶段：表单填写 -->
        <form
          v-if="!createdSource"
          class="flex flex-col gap-3.5"
          novalidate
          data-source-create-form
          @submit.prevent="handleCreate"
        >
          <div
            role="tablist"
            aria-label="数据源类型分类"
            class="grid grid-cols-2 gap-1.5 rounded-xl border border-border bg-secondary p-1"
          >
            <button
              type="button"
              role="tab"
              data-source-category="database"
              :aria-selected="category === 'database'"
              class="inline-flex items-center justify-center gap-1.5 rounded-lg py-1.5 text-[13px] font-semibold transition-colors"
              :class="
                category === 'database'
                  ? 'bg-card text-primary shadow-xs'
                  : 'text-muted-foreground hover:text-foreground'
              "
              @click="category = 'database'"
            >
              <Database :size="14" aria-hidden="true" />
              只读数据库
            </button>
            <button
              type="button"
              role="tab"
              data-source-category="file"
              :aria-selected="category === 'file'"
              class="inline-flex items-center justify-center gap-1.5 rounded-lg py-1.5 text-[13px] font-semibold transition-colors"
              :class="
                category === 'file'
                  ? 'bg-card text-primary shadow-xs'
                  : 'text-muted-foreground hover:text-foreground'
              "
              @click="category = 'file'"
            >
              <FileSpreadsheet :size="14" aria-hidden="true" />
              平台文件来源
            </button>
          </div>

          <NoticeBar v-if="formError" tone="danger" title="创建失败" data-source-create-error>
            <p class="m-0">{{ formError }}</p>
          </NoticeBar>

          <FormField label="数据源名称" for-id="src-name" :error="fieldErrors.name">
            <Input
              id="src-name"
              v-model="form.name"
              name="name"
              placeholder="例如：销售中心主库"
              autocomplete="off"
            />
          </FormField>

          <!-- 数据库四宫格类型选择与连接参数 -->
          <template v-if="category === 'database'">
            <div class="flex flex-col gap-1.5">
              <span class="text-[13px] font-medium text-foreground">数据库类型</span>
              <div class="grid grid-cols-2 gap-2 sm:grid-cols-4">
                <button
                  v-for="item in DATABASE_KINDS"
                  :key="item.kind"
                  type="button"
                  :data-db-kind="item.kind"
                  class="flex flex-col items-start rounded-xl border px-3 py-2 text-left transition-colors"
                  :class="
                    form.dbKind === item.kind
                      ? 'border-primary bg-accent text-primary'
                      : 'border-border bg-card text-foreground hover:bg-secondary'
                  "
                  @click="selectDbKind(item.kind)"
                >
                  <span class="text-[13px] font-semibold">{{ item.label }}</span>
                  <span class="text-[11px] text-muted-foreground">默认端口 {{ item.defaultPort }}</span>
                </button>
              </div>
              <p class="m-0 text-[11.5px] text-muted-foreground">{{ activeDbMeta.hint }}</p>
            </div>

            <div class="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_112px]">
              <FormField label="主机地址" for-id="src-host" :error="fieldErrors.host">
                <Input
                  id="src-host"
                  v-model="form.host"
                  name="host"
                  placeholder="例如：pg-readonly.internal"
                  autocomplete="off"
                />
              </FormField>
              <FormField label="端口" for-id="src-port" :error="fieldErrors.port">
                <Input
                  id="src-port"
                  :model-value="form.port"
                  name="port"
                  type="number"
                  min="1"
                  max="65535"
                  @update:model-value="form.port = Number($event)"
                />
              </FormField>
            </div>

            <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <FormField label="数据库名" for-id="src-dbname" :error="fieldErrors.databaseName">
                <Input
                  id="src-dbname"
                  v-model="form.databaseName"
                  name="database_name"
                  placeholder="例如：sales_prod"
                  autocomplete="off"
                />
              </FormField>
              <FormField
                v-if="activeDbMeta.supportsSchemas"
                label="模式列表（逗号分隔）"
                for-id="src-schemas"
                hint="留空则读取数据库默认模式"
              >
                <Input
                  id="src-schemas"
                  v-model="form.schemaText"
                  name="schema_names"
                  :placeholder="`例如：${activeDbMeta.defaultSchema}`"
                  autocomplete="off"
                />
              </FormField>
              <FormField v-else label="TLS 传输加密" for-id="src-tls-inline">
                <select
                  id="src-tls-inline"
                  v-model="form.tlsMode"
                  name="tls_mode"
                  class="h-9 w-full rounded-md border border-input bg-card px-2.5 text-[13px] text-foreground outline-none focus-visible:border-primary focus-visible:ring-2 focus-visible:ring-ring/40"
                >
                  <option value="verify_full">加密并校验完整证书（verify_full）</option>
                  <option value="require">强制加密连接（require）</option>
                  <option value="disable">不启用加密（disable）</option>
                </select>
              </FormField>
            </div>

            <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <FormField
                label="只读账号"
                for-id="src-user"
                hint="仅接受只读账号，可写账号无法启用"
                :error="fieldErrors.username"
              >
                <Input
                  id="src-user"
                  v-model="form.username"
                  name="username"
                  placeholder="例如：tao_reader"
                  autocomplete="off"
                />
              </FormField>
              <FormField
                label="密码"
                for-id="src-pass"
                hint="加密保存，只写不读、绝不回显"
                :error="fieldErrors.password"
              >
                <div class="relative">
                  <Input
                    id="src-pass"
                    v-model="form.password"
                    name="password"
                    :type="showPassword ? 'text' : 'password'"
                    placeholder="输入连接密码"
                    autocomplete="new-password"
                    class="pr-9"
                  />
                  <button
                    type="button"
                    :aria-label="showPassword ? '隐藏密码' : '显示密码'"
                    :aria-pressed="showPassword"
                    class="absolute top-1/2 right-2 -translate-y-1/2 rounded p-1 text-muted-foreground hover:text-foreground"
                    @click="showPassword = !showPassword"
                  >
                    <EyeOff v-if="showPassword" :size="14" aria-hidden="true" />
                    <Eye v-else :size="14" aria-hidden="true" />
                  </button>
                </div>
              </FormField>
            </div>

            <FormField v-if="activeDbMeta.supportsSchemas" label="TLS 传输加密" for-id="src-tls">
              <select
                id="src-tls"
                v-model="form.tlsMode"
                name="tls_mode"
                class="h-9 w-full rounded-md border border-input bg-card px-2.5 text-[13px] text-foreground outline-none focus-visible:border-primary focus-visible:ring-2 focus-visible:ring-ring/40"
              >
                <option value="verify_full">加密并校验完整证书（verify_full）</option>
                <option value="require">强制加密连接（require）</option>
                <option value="disable">不启用加密（disable）</option>
              </select>
            </FormField>
          </template>

          <!-- 平台文件类型选择 -->
          <template v-else>
            <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <button
                v-for="item in FILE_SOURCE_KINDS"
                :key="item.kind"
                type="button"
                :data-file-kind="item.kind"
                class="flex flex-col items-start rounded-xl border px-3 py-2.5 text-left transition-colors"
                :class="
                  form.fileKind === item.kind
                    ? 'border-primary bg-accent text-primary'
                    : 'border-border bg-card text-foreground hover:bg-secondary'
                "
                @click="form.fileKind = item.kind"
              >
                <span class="text-[13px] font-semibold">{{ item.label }}</span>
                <span class="mt-0.5 text-[11.5px] text-muted-foreground">{{ item.hint }}</span>
              </button>
            </div>
            <NoticeBar tone="info">
              登记后可在数据源配置台上传文件版本。平台来源的「业务可见」与「允许 AI 使用」默认均关闭，需按账号和字段显式开放。
            </NoticeBar>
          </template>

          <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <FormField label="业务时区" for-id="src-tz" hint="用于“本月”等相对时间口径">
              <Input
                id="src-tz"
                v-model="form.timezone"
                name="timezone"
                placeholder="Asia/Shanghai"
              />
            </FormField>
            <FormField
              label="并发查询上限"
              for-id="src-conc"
              hint="避免同时过多查询压垮来源"
              :error="fieldErrors.maxConcurrency"
            >
              <Input
                id="src-conc"
                :model-value="form.maxConcurrency"
                name="max_concurrency"
                type="number"
                min="1"
                max="64"
                @update:model-value="form.maxConcurrency = Number($event)"
              />
            </FormField>
          </div>

          <DialogFooter class="mt-1">
            <Button type="button" variant="outline" :disabled="submitting" @click="open = false">
              取消
            </Button>
            <Button type="submit" :disabled="submitting" :aria-busy="submitting" data-source-submit>
              <LoaderCircle v-if="submitting" :size="14" class="animate-spin" aria-hidden="true" />
              {{ submitting ? '正在创建…' : '创建数据源' }}
            </Button>
          </DialogFooter>
        </form>

        <!-- 第二阶段：创建成功后的连接测试与读取结构 -->
        <div v-else class="flex flex-col gap-3.5" data-source-created-panel>
          <div
            class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-secondary px-3.5 py-2.5"
          >
            <div class="min-w-0">
              <p class="m-0 text-[14px] font-semibold text-foreground">{{ createdSource.name }}</p>
              <p class="m-0 text-[12px] text-muted-foreground">
                {{ sourceKindLabel(createdSource.kind) }} · 时区 {{ createdSource.timezone }} · 并发上限
                {{ createdSource.max_concurrency }}
              </p>
            </div>
            <StatusBadge tone="neutral">配置中</StatusBadge>
          </div>

          <template v-if="createdIsDatabase">
            <div class="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="outline"
                :disabled="testing"
                data-post-create-test
                @click="runConnectionTest"
              >
                <LoaderCircle v-if="testing" :size="14" class="animate-spin" aria-hidden="true" />
                <PlugZap v-else :size="14" aria-hidden="true" />
                {{ testing ? '正在测试连接…' : '测试连接' }}
              </Button>
              <Button
                type="button"
                variant="outline"
                :disabled="introspecting"
                data-post-create-introspect
                @click="triggerIntrospection"
              >
                <LoaderCircle
                  v-if="introspecting"
                  :size="14"
                  class="animate-spin"
                  aria-hidden="true"
                />
                <RefreshCw v-else :size="14" aria-hidden="true" />
                {{ introspecting ? '正在提交…' : '触发读取结构' }}
              </Button>
            </div>

            <NoticeBar v-if="testError" tone="danger" title="测试请求失败">
              <p class="m-0">{{ testError }}</p>
            </NoticeBar>

            <!-- 连接测试结果卡片 -->
            <div
              v-if="testResult"
              class="flex flex-col gap-2.5 rounded-xl border border-border bg-card p-3.5 text-[12.5px]"
              data-connection-test-result
            >
              <div class="flex flex-wrap items-center justify-between gap-2">
                <span class="font-semibold text-foreground">连接测试结果</span>
                <StatusBadge :tone="testResult.ok ? 'ok' : 'danger'">
                  {{ testResult.ok ? '测试通过' : '测试未通过' }}
                </StatusBadge>
              </div>

              <dl class="m-0 grid grid-cols-1 gap-x-4 gap-y-1.5 sm:grid-cols-2">
                <div class="flex items-center justify-between gap-2 sm:justify-start">
                  <dt class="text-muted-foreground">数据库版本：</dt>
                  <dd class="m-0 font-mono text-[12px]">{{ testResult.server_version ?? '—' }}</dd>
                </div>
                <div class="flex items-center justify-between gap-2 sm:justify-start">
                  <dt class="text-muted-foreground">账号权限：</dt>
                  <dd class="m-0">
                    <StatusBadge
                      :tone="
                        testResult.read_only === true
                          ? 'ok'
                          : testResult.read_only === false
                            ? 'danger'
                            : 'warn'
                      "
                    >
                      {{
                        testResult.read_only === true
                          ? '只读账号'
                          : testResult.read_only === false
                            ? '可写账号（阻止启用）'
                            : '未能确认'
                      }}
                    </StatusBadge>
                  </dd>
                </div>
                <div class="flex items-center justify-between gap-2 sm:col-span-2 sm:justify-start">
                  <dt class="text-muted-foreground">一致读取：</dt>
                  <dd class="m-0 flex flex-wrap items-center gap-1.5">
                    <StatusBadge :tone="consistencyMeta(testResult.consistency).tone">
                      {{ consistencyMeta(testResult.consistency).label }}
                    </StatusBadge>
                    <span class="text-muted-foreground">
                      {{ consistencyMeta(testResult.consistency).detail }}
                    </span>
                  </dd>
                </div>
              </dl>

              <NoticeBar
                v-if="testResult.read_only === false || testResult.code === 'NOT_READ_ONLY'"
                tone="danger"
                title="可写账号已被阻止启用"
                data-writable-blocked
              >
                <p class="m-0">
                  当前数据库账号具备写入权限，不符合只读接入安全策略，平台将阻止启用该数据源。请在配置台的「连接与设置」中更换只读账号后重新测试。
                </p>
              </NoticeBar>

              <NoticeBar
                v-if="!testResult.ok && testResult.code && testResult.code !== 'NOT_READ_ONLY'"
                tone="danger"
                :title="connectionCodeLabel(testResult.code)"
              >
                <p class="m-0">{{ testResult.detail ?? '请检查连接参数后重试' }}</p>
              </NoticeBar>

              <p
                v-else-if="testResult.detail && testResult.code !== 'NOT_READ_ONLY'"
                class="m-0 text-muted-foreground"
              >
                {{ testResult.detail }}
              </p>

              <ul
                v-if="testResult.warnings.length"
                class="m-0 list-disc rounded-lg border border-warn-line bg-warn py-2 pr-3 pl-6 text-warn-ink"
              >
                <li v-for="warning in testResult.warnings" :key="warning">{{ warning }}</li>
              </ul>
            </div>

            <NoticeBar v-if="introspectError" tone="danger" title="触发读取结构失败">
              <p class="m-0">{{ introspectError }}</p>
            </NoticeBar>

            <NoticeBar
              v-if="introspectTaskId"
              tone="ok"
              title="已提交结构读取任务"
              data-introspect-task
            >
              <p class="m-0">
                后台任务编号：<code class="font-mono">{{ introspectTaskId }}</code>
                。读取完成后可在配置台查看表结构、核实业务标识与表间关系。
              </p>
            </NoticeBar>
          </template>

          <DialogFooter class="mt-1">
            <Button type="button" variant="outline" @click="open = false">返回列表</Button>
            <Button type="button" data-goto-console @click="goToConsole">
              前往数据源配置台
              <ArrowRight :size="14" aria-hidden="true" />
            </Button>
          </DialogFooter>
        </div>
      </div>
    </DialogContent>
  </Dialog>
</template>
