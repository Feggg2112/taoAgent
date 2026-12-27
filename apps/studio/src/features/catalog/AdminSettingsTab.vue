<script setup lang="ts">
/**
 * 配置台页签四「连接与设置」：
 * - 修改来源名称、业务时区、并发上限、查询超时（上限 30000ms）与汇总外发开关（`PATCH /admin/sources/{id}` 带 `If-Match`）；
 * - 数据库来源支持整份替换连接参数（不改主机/端口/账号时可留空密码沿用原密码，`PUT /admin/sources/{id}/connection` 带 `If-Match`）、
 *   同步测试连接（`POST /connection-tests`）与触发重新读取结构（`POST /introspections`）；
 * - 支持启用 / 结束维护与进入维护（先查 `GET /impact` 确认影响数）。
 */
import { Button, FormField, Input } from '@agent-studio/ui'
import {
  Eye,
  EyeOff,
  LoaderCircle,
  PauseCircle,
  PlayCircle,
  PlugZap,
  RefreshCw,
  Save,
} from '@lucide/vue'
import { computed, reactive, ref, watch } from 'vue'
import { api, call, ifMatch } from '@/api/client'
import { isProblem } from '@/api/problem'
import type { components } from '@/api/schema'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import {
  connectionCodeLabel,
  consistencyMeta,
  databaseKindMeta,
  formatDateTime,
  isDatabaseKind,
  sourceStatusMeta,
} from '@/features/sources/format'

type Schemas = components['schemas']

/** AdminSettingsTab 组件属性。 */
interface Props {
  /** 当前数据源详情。 */
  source: Schemas['AdminSourceDetail']
  /** 当前乐观锁修订号（来自 ETag）。 */
  revision: string
}

const props = defineProps<Props>()

const emit = defineEmits<{
  /** 保存设置、连接或状态变更后刷新来源详情与修订号。 */
  updated: []
  /** 遇到 412 修订号冲突时提示重新加载。 */
  conflict: []
}>()

const isDatabase = computed(() => isDatabaseKind(props.source.kind))
const dbMeta = computed(() =>
  isDatabaseKind(props.source.kind) ? databaseKindMeta(props.source.kind) : null,
)

/** 基本设置表单。 */
const basicForm = reactive({
  name: '',
  timezone: 'Asia/Shanghai',
  maxConcurrency: 4,
  timeoutMs: 15_000,
  modelDataLevel: 'none' as 'none' | 'aggregates',
})
const savingBasic = ref(false)
const basicError = ref('')

/** 数据库连接参数表单（密码永不回显）。 */
const connForm = reactive({
  host: '',
  port: 5432,
  databaseName: '',
  schemaText: '',
  username: '',
  password: '',
  tlsMode: 'verify_full' as Schemas['ConnectionUpdate']['tls_mode'],
})
const showPassword = ref(false)
const savingConn = ref(false)
const connError = ref('')

/** 测试连接与结构读取状态。 */
const testing = ref(false)
const testResult = ref<Schemas['ConnectionTestResult'] | null>(null)
const testError = ref('')
const introspecting = ref(false)
const introspectTaskId = ref<string | null>(null)
const introspectError = ref('')

/** 启用与进入维护状态。 */
const lifecycleBusy = ref(false)
const lifecycleError = ref('')
const maintenanceOpen = ref(false)
const maintenanceImpact = ref<Schemas['SourceImpact'] | null>(null)
const maintenanceLoadingImpact = ref(false)

function syncFromSource() {
  basicForm.name = props.source.name
  basicForm.timezone = props.source.timezone
  basicForm.maxConcurrency = props.source.max_concurrency
  basicForm.timeoutMs = props.source.timeout_ms
  basicForm.modelDataLevel = props.source.model_data_level
  basicError.value = ''

  if (props.source.connection) {
    connForm.host = props.source.connection.host
    connForm.port = props.source.connection.port
    connForm.databaseName = props.source.connection.database_name
    connForm.schemaText = props.source.connection.schema_names.join(', ')
    connForm.username = props.source.connection.username
    connForm.tlsMode = props.source.connection.tls_mode
    connForm.password = ''
  }
  connError.value = ''
}

watch(
  () => [props.source.id, props.revision],
  () => {
    syncFromSource()
  },
  { immediate: true },
)

/** 判断主机、端口或账号是否被修改；修改任一项时后端要求重填密码。 */
const endpointChanged = computed(() => {
  const saved = props.source.connection
  if (!saved) return true
  return (
    connForm.host.trim() !== saved.host ||
    Number(connForm.port) !== saved.port ||
    connForm.username.trim() !== saved.username
  )
})

async function saveBasicSettings() {
  if (savingBasic.value) return
  basicError.value = ''
  const timeoutMs = Number(basicForm.timeoutMs)
  const maxConc = Number(basicForm.maxConcurrency)
  if (!basicForm.name.trim()) {
    basicError.value = '请填写数据源名称'
    return
  }
  if (!Number.isInteger(maxConc) || maxConc < 1 || maxConc > 64) {
    basicError.value = '并发上限需为 1 至 64 的整数'
    return
  }
  if (!Number.isInteger(timeoutMs) || timeoutMs < 1000 || timeoutMs > 30_000) {
    basicError.value = '查询超时需在 1000 至 30000 毫秒之间（上限 30 秒）'
    return
  }

  savingBasic.value = true
  try {
    await call(
      api.PATCH('/api/v1/admin/sources/{id}', {
        params: {
          path: { id: props.source.id },
          header: ifMatch(props.revision),
        },
        body: {
          name: basicForm.name.trim(),
          timezone: basicForm.timezone.trim() || 'Asia/Shanghai',
          max_concurrency: maxConc,
          timeout_ms: timeoutMs,
          model_data_level: basicForm.modelDataLevel,
        },
      }),
    )
    showToast('基本设置已保存')
    emit('updated')
  } catch (error) {
    if (isProblem(error, 'REVISION_CONFLICT')) {
      basicError.value = error.detail
      emit('conflict')
    } else {
      basicError.value = isProblem(error) ? error.detail : '保存基本设置失败，请重试'
    }
  } finally {
    savingBasic.value = false
  }
}

async function saveConnection() {
  if (!isDatabase.value || savingConn.value) return
  connError.value = ''
  if (!connForm.host.trim() || !connForm.databaseName.trim() || !connForm.username.trim()) {
    connError.value = '请完整填写主机地址、数据库名与只读账号'
    return
  }
  if (endpointChanged.value && !connForm.password) {
    connError.value = '修改了主机、端口或账号，必须重新填写连接密码'
    return
  }

  savingConn.value = true
  try {
    const schemaNames = connForm.schemaText
      .split(/[,，\s]+/)
      .map((item) => item.trim())
      .filter(Boolean)
    await call(
      api.PUT('/api/v1/admin/sources/{id}/connection', {
        params: {
          path: { id: props.source.id },
          header: ifMatch(props.revision),
        },
        body: {
          host: connForm.host.trim(),
          port: Number(connForm.port),
          database_name: connForm.databaseName.trim(),
          schema_names: schemaNames,
          username: connForm.username.trim(),
          password: connForm.password ? connForm.password : null,
          tls_mode: connForm.tlsMode,
        },
      }),
    )
    connForm.password = ''
    showToast('连接参数已更新，请重新测试连接')
    emit('updated')
  } catch (error) {
    if (isProblem(error, 'REVISION_CONFLICT')) {
      connError.value = error.detail
      emit('conflict')
    } else {
      connError.value = isProblem(error) ? error.detail : '更新连接参数失败，请重试'
    }
  } finally {
    savingConn.value = false
  }
}

async function runConnectionTest() {
  if (testing.value) return
  testing.value = true
  testError.value = ''
  try {
    testResult.value = await call(
      api.POST('/api/v1/admin/sources/{id}/connection-tests', {
        params: { path: { id: props.source.id } },
      }),
    )
    emit('updated')
  } catch (error) {
    testError.value = isProblem(error) ? error.detail : '连接测试失败，请重试'
  } finally {
    testing.value = false
  }
}

async function triggerIntrospection() {
  if (introspecting.value) return
  introspecting.value = true
  introspectError.value = ''
  introspectTaskId.value = null
  try {
    const task = await call(
      api.POST('/api/v1/admin/sources/{id}/introspections', {
        params: { path: { id: props.source.id } },
      }),
    )
    introspectTaskId.value = task.task_id
    showToast('已提交重新读取结构任务')
  } catch (error) {
    introspectError.value = isProblem(error) ? error.detail : '触发读取结构失败，请重试'
  } finally {
    introspecting.value = false
  }
}

async function handleActivate() {
  if (lifecycleBusy.value) return
  lifecycleBusy.value = true
  lifecycleError.value = ''
  try {
    await call(
      api.POST('/api/v1/admin/sources/{id}/activate', {
        params: { path: { id: props.source.id } },
      }),
    )
    showToast(props.source.status === 'maintenance' ? '已结束维护' : '数据源已启用')
    emit('updated')
  } catch (error) {
    lifecycleError.value = isProblem(error) ? error.detail : '状态切换失败，请重试'
  } finally {
    lifecycleBusy.value = false
  }
}

async function openMaintenance() {
  maintenanceImpact.value = null
  maintenanceLoadingImpact.value = true
  maintenanceOpen.value = true
  lifecycleError.value = ''
  try {
    maintenanceImpact.value = await call(
      api.GET('/api/v1/admin/sources/{id}/impact', {
        params: { path: { id: props.source.id } },
      }),
    )
  } catch {
    maintenanceImpact.value = null
  } finally {
    maintenanceLoadingImpact.value = false
  }
}

const maintenanceImpacts = computed(() => {
  if (!maintenanceImpact.value) return []
  return [
    `${maintenanceImpact.value.boards} 个看板将暂停取数与对话`,
    `${maintenanceImpact.value.versions} 个已保存版本将暂停实时查询`,
    `${maintenanceImpact.value.shares} 条只读分享将进入维护暂停页，维护结束后自动恢复`,
  ]
})

async function confirmMaintenance() {
  if (lifecycleBusy.value) return
  lifecycleBusy.value = true
  lifecycleError.value = ''
  try {
    await call(
      api.POST('/api/v1/admin/sources/{id}/maintenance', {
        params: { path: { id: props.source.id } },
      }),
    )
    maintenanceOpen.value = false
    showToast('数据源已进入维护模式')
    emit('updated')
  } catch (error) {
    lifecycleError.value = isProblem(error) ? error.detail : '进入维护失败，请重试'
  } finally {
    lifecycleBusy.value = false
  }
}
</script>

<template>
  <div class="scroll-area flex min-h-0 flex-1 flex-col gap-4" data-admin-settings-tab>
    <!-- 区块 1：来源生命周期 -->
    <section
      class="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-border bg-card p-4 shadow-[var(--as-shadow-card)]"
    >
      <div class="flex flex-col gap-1">
        <div class="flex items-center gap-2">
          <h3 class="m-0 text-[15px] font-[700]">运行状态与维护治理</h3>
          <StatusBadge :tone="sourceStatusMeta(source.status).tone">
            {{ sourceStatusMeta(source.status).label }}
          </StatusBadge>
        </div>
        <p class="m-0 text-[12.5px] text-muted-foreground">
          进入维护会暂停取数、对话与分享，但不修改授权和链接；结束维护后自动恢复。
        </p>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <Button
          v-if="source.status === 'active'"
          type="button"
          variant="outline"
          size="sm"
          :disabled="lifecycleBusy"
          data-settings-maintenance
          @click="openMaintenance"
        >
          <PauseCircle :size="14" aria-hidden="true" />
          进入维护
        </Button>
        <Button
          v-else
          type="button"
          size="sm"
          :disabled="lifecycleBusy"
          data-settings-activate
          @click="handleActivate"
        >
          <LoaderCircle v-if="lifecycleBusy" :size="14" class="animate-spin" aria-hidden="true" />
          <PlayCircle v-else :size="14" aria-hidden="true" />
          {{ source.status === 'maintenance' ? '结束维护' : '启用数据源' }}
        </Button>
      </div>
    </section>

    <NoticeBar v-if="lifecycleError" tone="danger">
      <p class="m-0">{{ lifecycleError }}</p>
    </NoticeBar>

    <!-- 区块 2：基本设置与汇总外发 -->
    <section
      class="flex flex-col gap-3 rounded-2xl border border-border bg-card p-4 shadow-[var(--as-shadow-card)]"
    >
      <h3 class="m-0 text-[15px] font-[700]">基本设置与外发边界</h3>

      <NoticeBar v-if="basicError" tone="danger">
        <p class="m-0">{{ basicError }}</p>
      </NoticeBar>

      <form class="flex flex-col gap-3" @submit.prevent="saveBasicSettings">
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <FormField label="数据源名称" for-id="cfg-name">
            <Input id="cfg-name" v-model="basicForm.name" />
          </FormField>
          <FormField label="业务时区" for-id="cfg-tz">
            <Input id="cfg-tz" v-model="basicForm.timezone" placeholder="Asia/Shanghai" />
          </FormField>
          <FormField label="并发查询上限" for-id="cfg-conc">
            <Input
              id="cfg-conc"
              :model-value="basicForm.maxConcurrency"
              type="number"
              min="1"
              max="64"
              @update:model-value="basicForm.maxConcurrency = Number($event)"
            />
          </FormField>
          <FormField label="单次查询超时（ms）" for-id="cfg-timeout" hint="上限 30000 毫秒">
            <Input
              id="cfg-timeout"
              :model-value="basicForm.timeoutMs"
              type="number"
              min="1000"
              max="30000"
              @update:model-value="basicForm.timeoutMs = Number($event)"
            />
          </FormField>
        </div>

        <FormField
          label="向 AI 模型发送查询汇总结果"
          for-id="cfg-model-data"
          hint="原始记录与明细在任何情况下都不发给模型；收回汇总外发时会立即中断进行中的模型请求"
        >
          <select
            id="cfg-model-data"
            v-model="basicForm.modelDataLevel"
            class="h-9 max-w-[420px] rounded-md border border-input bg-card px-2.5 text-[13px] text-foreground outline-none focus-visible:border-primary"
          >
            <option value="none">不允许（默认，仅发白名单结构元数据）</option>
            <option value="aggregates">允许发送聚合汇总结果（严禁明细外发）</option>
          </select>
        </FormField>

        <div class="flex justify-end">
          <Button type="submit" size="sm" :disabled="savingBasic" data-save-basic-settings>
            <LoaderCircle v-if="savingBasic" :size="13" class="animate-spin" aria-hidden="true" />
            <Save v-else :size="13" aria-hidden="true" />
            保存基本设置
          </Button>
        </div>
      </form>
    </section>

    <!-- 区块 3：数据库连接参数与测试 -->
    <section
      v-if="isDatabase"
      class="flex flex-col gap-3 rounded-2xl border border-border bg-card p-4 shadow-[var(--as-shadow-card)]"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 class="m-0 text-[15px] font-[700]">只读连接参数</h3>
          <p v-if="source.connection?.checked_at" class="m-0 mt-0.5 text-[12px] text-muted-foreground">
            上次测试：{{ formatDateTime(source.connection.checked_at) }} · 版本
            {{ source.connection.server_version ?? '—' }} ·
            {{ consistencyMeta(source.connection.consistency).label }}
          </p>
        </div>
        <div class="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            :disabled="testing"
            data-settings-test-connection
            @click="runConnectionTest"
          >
            <LoaderCircle v-if="testing" :size="13" class="animate-spin" aria-hidden="true" />
            <PlugZap v-else :size="13" aria-hidden="true" />
            测试连接
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            :disabled="introspecting"
            data-settings-introspect
            @click="triggerIntrospection"
          >
            <LoaderCircle v-if="introspecting" :size="13" class="animate-spin" aria-hidden="true" />
            <RefreshCw v-else :size="13" aria-hidden="true" />
            重新读取结构
          </Button>
        </div>
      </div>

      <NoticeBar v-if="connError" tone="danger">
        <p class="m-0">{{ connError }}</p>
      </NoticeBar>

      <form class="flex flex-col gap-3" @submit.prevent="saveConnection">
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_116px_1fr]">
          <FormField label="主机地址" for-id="conn-host">
            <Input id="conn-host" v-model="connForm.host" />
          </FormField>
          <FormField label="端口" for-id="conn-port">
            <Input
              id="conn-port"
              :model-value="connForm.port"
              type="number"
              min="1"
              max="65535"
              @update:model-value="connForm.port = Number($event)"
            />
          </FormField>
          <FormField label="数据库名" for-id="conn-db">
            <Input id="conn-db" v-model="connForm.databaseName" />
          </FormField>
        </div>

        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <FormField label="只读账号" for-id="conn-user">
            <Input id="conn-user" v-model="connForm.username" />
          </FormField>
          <FormField
            label="连接密码（只写不读）"
            for-id="conn-pass"
            :hint="
              endpointChanged
                ? '主机、端口或账号已变更，须重新输入密码'
                : '未改主机、端口与账号时可留空沿用原密码'
            "
          >
            <div class="relative">
              <Input
                id="conn-pass"
                v-model="connForm.password"
                :type="showPassword ? 'text' : 'password'"
                :placeholder="endpointChanged ? '请输入新连接密码' : '留空则沿用已保存密码'"
                autocomplete="new-password"
                class="pr-9"
              />
              <button
                type="button"
                :aria-label="showPassword ? '隐藏密码' : '显示密码'"
                class="absolute top-1/2 right-2 -translate-y-1/2 rounded p-1 text-muted-foreground hover:text-foreground"
                @click="showPassword = !showPassword"
              >
                <EyeOff v-if="showPassword" :size="14" aria-hidden="true" />
                <Eye v-else :size="14" aria-hidden="true" />
              </button>
            </div>
          </FormField>
          <FormField label="TLS 模式" for-id="conn-tls">
            <select
              id="conn-tls"
              v-model="connForm.tlsMode"
              class="h-9 w-full rounded-md border border-input bg-card px-2.5 text-[13px]"
            >
              <option value="verify_full">加密并校验完整证书（verify_full）</option>
              <option value="require">强制加密连接（require）</option>
              <option value="disable">不启用加密（disable）</option>
            </select>
          </FormField>
        </div>

        <FormField
          v-if="dbMeta?.supportsSchemas"
          label="模式列表（逗号分隔）"
          for-id="conn-schemas"
        >
          <Input id="conn-schemas" v-model="connForm.schemaText" placeholder="public" />
        </FormField>

        <div class="flex justify-end">
          <Button type="submit" size="sm" :disabled="savingConn" data-save-connection>
            <LoaderCircle v-if="savingConn" :size="13" class="animate-spin" aria-hidden="true" />
            <Save v-else :size="13" aria-hidden="true" />
            更新连接参数
          </Button>
        </div>
      </form>

      <NoticeBar v-if="testError" tone="danger">
        <p class="m-0">{{ testError }}</p>
      </NoticeBar>

      <div
        v-if="testResult"
        class="flex flex-col gap-2 rounded-xl border border-border bg-secondary/45 p-3 text-[12.5px]"
        data-settings-test-result
      >
        <div class="flex items-center justify-between">
          <strong>最新连接测试结果</strong>
          <StatusBadge :tone="testResult.ok ? 'ok' : 'danger'">
            {{ testResult.ok ? '测试通过' : '测试未通过' }}
          </StatusBadge>
        </div>
        <div class="flex flex-wrap gap-4">
          <span>版本：<code class="font-mono">{{ testResult.server_version ?? '—' }}</code></span>
          <span>
            权限：
            <strong>
              {{
                testResult.read_only === true
                  ? '只读账号'
                  : testResult.read_only === false
                    ? '可写账号（阻止启用）'
                    : '未能确认'
              }}
            </strong>
          </span>
          <span>一致读取：{{ consistencyMeta(testResult.consistency).label }}</span>
        </div>
        <NoticeBar
          v-if="testResult.read_only === false || testResult.code === 'NOT_READ_ONLY'"
          tone="danger"
          title="可写账号阻止启用"
        >
          <p class="m-0">请更换只读数据库账号并重新测试，确认只读后方可启用。</p>
        </NoticeBar>
        <NoticeBar
          v-else-if="!testResult.ok && testResult.code"
          tone="danger"
          :title="connectionCodeLabel(testResult.code)"
        >
          <p class="m-0">{{ testResult.detail ?? '连接测试未通过' }}</p>
        </NoticeBar>
        <ul
          v-if="testResult.warnings.length"
          class="m-0 list-disc pl-5 text-warn-ink"
        >
          <li v-for="w in testResult.warnings" :key="w">{{ w }}</li>
        </ul>
      </div>

      <NoticeBar v-if="introspectError" tone="danger">
        <p class="m-0">{{ introspectError }}</p>
      </NoticeBar>

      <NoticeBar v-if="introspectTaskId" tone="ok">
        <p class="m-0">
          已提交重新读取结构任务（<code class="font-mono">{{ introspectTaskId }}</code>）。
        </p>
      </NoticeBar>
    </section>

    <ConfirmDialog
      v-model:open="maintenanceOpen"
      :title="`将「${source.name}」切入维护模式？`"
      description="进入维护期间暂停取数、对话与分享，维护结束后自动恢复。"
      :impacts="maintenanceImpacts"
      confirm-text="确认进入维护"
      :pending="lifecycleBusy"
      :disabled="maintenanceLoadingImpact"
      @confirm="confirmMaintenance"
    >
      <p v-if="maintenanceLoadingImpact" class="m-0 text-[12.5px] text-muted-foreground">
        正在统计受影响的看板、版本与分享数…
      </p>
    </ConfirmDialog>
  </div>
</template>
