<script setup lang="ts">
/**
 * 个人文件引用保护与安全删除弹窗（P-17）：
 * - 调用 `GET /api/v1/my/file-versions/{id}/references` 展示所有仍在读取该文件的看板、草稿与不可变版本（含已归档）；
 * - 存在引用时逐行提供「解除数据绑定」入口（`POST /api/v1/boards/{board_id}/release-data`），不修改不可变历史版本本身；
 * - 仅在无任何引用且非当前版本（或删除整个个人来源且全部版本无引用）时允许主动删除，遇 409 `FILE_IN_USE` 展示引用清单。
 */
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@agent-studio/ui'
import { LoaderCircle, ShieldAlert, Trash2, Unlink } from '@lucide/vue'
import { computed, ref, watch } from 'vue'
import { api, call } from '@/api/client'
import { isProblem } from '@/api/problem'
import type { components } from '@/api/schema'
import ErrorState from '@/components/ErrorState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'

type Schemas = components['schemas']

/** 删除保护弹窗的目标：单个文件版本或整个个人来源。 */
export type DeleteFileTarget =
  | {
      kind: 'version'
      sourceId: string
      sourceName: string
      fileVersion: Schemas['FileVersionItem']
    }
  | {
      kind: 'source'
      source: Schemas['MySourceItem']
    }

/** FileReferencesDialog 组件属性。 */
interface Props {
  /** 待检查引用与删除的目标对象。 */
  target: DeleteFileTarget | null
}

const props = defineProps<Props>()

/** 控制弹窗显示。 */
const open = defineModel<boolean>('open', { required: true })

const emit = defineEmits<{
  /** 解除任意看板绑定后通知父级刷新计数。 */
  released: []
  /** 文件版本或来源删除成功后通知父级刷新列表。 */
  deleted: [payload: { kind: 'version' | 'source'; id: string }]
}>()

/** 带所属文件版本号的引用展示行。 */
type DisplayReference = Schemas['FileReference'] & {
  fileVersionId: string
  fileVersionNo: number
}

const loading = ref(false)
const loadError = ref<unknown>(null)
const isCurrentVersion = ref(false)
const references = ref<DisplayReference[]>([])
const releasingKey = ref<string | null>(null)
const deleting = ref(false)
const actionError = ref('')

const dialogTitle = computed(() => {
  if (!props.target) return '文件引用检查与删除'
  if (props.target.kind === 'source') {
    return `删除个人文件「${props.target.source.name}」`
  }
  return `删除文件版本 F${props.target.fileVersion.file_version_no}（${props.target.sourceName}）`
})

const canDelete = computed(() => {
  if (!props.target || loading.value || loadError.value) return false
  if (references.value.length > 0) return false
  if (props.target.kind === 'version' && isCurrentVersion.value) return false
  return true
})

async function loadReferences() {
  if (!props.target) return
  loading.value = true
  loadError.value = null
  actionError.value = ''
  references.value = []
  isCurrentVersion.value = false

  try {
    if (props.target.kind === 'version') {
      const fv = props.target.fileVersion
      const data = await call(
        api.GET('/api/v1/my/file-versions/{id}/references', {
          params: { path: { id: fv.id } },
        }),
      )
      isCurrentVersion.value = data.is_current
      references.value = data.references.map((item) => ({
        ...item,
        fileVersionId: fv.id,
        fileVersionNo: data.file_version_no,
      }))
    } else {
      // 删除整个来源时，汇总所有尚未删除内容的文件版本引用
      const versionsPage = await call(
        api.GET('/api/v1/my/sources/{id}/file-versions', {
          params: { path: { id: props.target.source.id } },
        }),
      )
      const activeVersions = versionsPage.items.filter((v) => v.status !== 'deleted')
      const results = await Promise.all(
        activeVersions.map(async (v) => {
          const data = await call(
            api.GET('/api/v1/my/file-versions/{id}/references', {
              params: { path: { id: v.id } },
            }),
          )
          return data.references.map<DisplayReference>((item) => ({
            ...item,
            fileVersionId: v.id,
            fileVersionNo: data.file_version_no,
          }))
        }),
      )
      references.value = results.flat()
    }
  } catch (error) {
    loadError.value = error
  } finally {
    loading.value = false
  }
}

watch(
  () => [open.value, props.target] as const,
  ([visible, target]) => {
    if (visible && target) {
      void loadReferences()
    }
    if (!visible) {
      actionError.value = ''
    }
  },
  { immediate: true },
)

/** 为指定看板解除草稿及对应版本的数据绑定。 */
async function releaseBoardData(refItem: DisplayReference) {
  const key = `${refItem.fileVersionId}:${refItem.board_id}`
  if (releasingKey.value) return
  releasingKey.value = key
  actionError.value = ''

  try {
    let versionIds: string[] = []
    if (refItem.version_nos.length > 0) {
      const versionsPage = await call(
        api.GET('/api/v1/boards/{board_id}/versions', {
          params: { path: { board_id: refItem.board_id }, query: { limit: 200 } },
        }),
      )
      const targetNos = new Set(refItem.version_nos)
      versionIds = versionsPage.items
        .filter((v) => targetNos.has(v.version_no))
        .map((v) => v.id)
    }

    await call(
      api.POST('/api/v1/boards/{board_id}/release-data', {
        params: { path: { board_id: refItem.board_id } },
        body: {
          version_ids: versionIds,
          include_draft: refItem.draft,
        },
      }),
    )
    showToast(`已解除「${refItem.title}」的数据绑定`)
    emit('released')
    await loadReferences()
  } catch (error) {
    actionError.value = isProblem(error) ? error.detail : '解除数据绑定失败，请稍后重试'
  } finally {
    releasingKey.value = null
  }
}

/** 主动删除文件内容或整个个人来源，若服务端仍返回 `FILE_IN_USE` 则展示最新引用清单。 */
async function confirmDelete() {
  if (!props.target || deleting.value || !canDelete.value) return
  deleting.value = true
  actionError.value = ''

  try {
    if (props.target.kind === 'version') {
      const id = props.target.fileVersion.id
      await call(
        api.DELETE('/api/v1/my/file-versions/{id}', {
          params: { path: { id } },
        }),
      )
      showToast(`已删除文件版本 F${props.target.fileVersion.file_version_no} 的内容`)
      open.value = false
      emit('deleted', { kind: 'version', id })
    } else {
      const id = props.target.source.id
      await call(
        api.DELETE('/api/v1/my/sources/{id}', {
          params: { path: { id } },
        }),
      )
      showToast(`已删除个人文件「${props.target.source.name}」`)
      open.value = false
      emit('deleted', { kind: 'source', id })
    }
  } catch (error) {
    if (isProblem(error, 'FILE_IN_USE')) {
      actionError.value = error.detail
      const rawRefs = error.details.references
      if (Array.isArray(rawRefs) && rawRefs.length > 0) {
        const fallbackVersionId =
          props.target.kind === 'version'
            ? props.target.fileVersion.id
            : props.target.source.latest_file.id
        const fallbackVersionNo =
          props.target.kind === 'version'
            ? props.target.fileVersion.file_version_no
            : props.target.source.latest_file.file_version_no
        references.value = (rawRefs as Schemas['FileReference'][]).map((item) => ({
          ...item,
          fileVersionId: fallbackVersionId,
          fileVersionNo: fallbackVersionNo,
        }))
      } else {
        await loadReferences()
      }
      return
    }
    actionError.value = isProblem(error) ? error.detail : '删除失败，请稍后重试'
  } finally {
    deleting.value = false
  }
}
</script>

<template>
  <Dialog v-model:open="open">
    <DialogContent class="max-h-[88dvh] overflow-y-auto sm:max-w-[620px]">
      <div class="flex flex-col gap-3.5" data-file-references-dialog>
        <DialogHeader>
          <DialogTitle>{{ dialogTitle }}</DialogTitle>
          <DialogDescription>
            删除前系统会先自动切换兼容看板并列出全部剩余引用（含已归档看板与历史版本）。仅在引用清零后才允许主动删除。
          </DialogDescription>
        </DialogHeader>

        <SkeletonBlock v-if="loading" :lines="4" :line-height="28" label="正在检查文件引用清单" />

        <ErrorState v-else-if="loadError" :error="loadError" @retry="loadReferences" />

        <div v-else class="flex flex-col gap-3.5">
          <NoticeBar
            v-if="target?.kind === 'version' && isCurrentVersion"
            tone="warn"
            title="当前正在使用的版本不能单独删除"
            data-current-version-blocked
          >
            请先在版本列表启用其他版本后再删旧版，或改为删除整个个人文件来源。
          </NoticeBar>

          <NoticeBar
            v-if="references.length > 0"
            tone="danger"
            :title="`仍有 ${references.length} 处看板引用，无法删除（FILE_IN_USE）`"
            data-references-blocked
          >
            请先逐项点击「解除数据绑定」。解绑只清空数据绑定，不可变历史版本的定义仍保留，已归档看板也可直接解绑。
          </NoticeBar>

          <NoticeBar
            v-else-if="!(target?.kind === 'version' && isCurrentVersion)"
            tone="ok"
            title="当前无任何看板引用，可以安全删除"
            data-references-clear
          >
            删除将移除磁盘中的文件内容（版本号、上传时间与结构记录仍会保留作追溯），此操作不可恢复。
          </NoticeBar>

          <!-- 引用清单 -->
          <ul
            v-if="references.length > 0"
            class="m-0 flex list-none flex-col gap-2 p-0"
            data-references-list
          >
            <li
              v-for="item in references"
              :key="`${item.fileVersionId}:${item.board_id}`"
              :data-reference-board="item.board_id"
              class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-card px-3.5 py-2.5"
            >
              <div class="flex min-w-0 flex-1 flex-col gap-1">
                <div class="flex flex-wrap items-center gap-1.5">
                  <span class="truncate text-[13.5px] font-[650] text-foreground">
                    {{ item.title }}
                  </span>
                  <StatusBadge tone="neutral">F{{ item.fileVersionNo }}</StatusBadge>
                  <StatusBadge v-if="item.archived" tone="warn">已归档</StatusBadge>
                  <StatusBadge v-if="item.draft" tone="primary">草稿引用</StatusBadge>
                  <StatusBadge v-for="vNo in item.version_nos" :key="vNo" tone="info">
                    V{{ vNo }}
                  </StatusBadge>
                </div>
                <span class="text-[12px] text-muted-foreground">
                  所有者：{{ item.owner }}
                  <template v-if="!item.owner_active">（账号已停用）</template>
                </span>
              </div>

              <Button
                type="button"
                size="sm"
                variant="outline"
                :data-release-board="item.board_id"
                :disabled="releasingKey !== null || deleting"
                @click="releaseBoardData(item)"
              >
                <LoaderCircle
                  v-if="releasingKey === `${item.fileVersionId}:${item.board_id}`"
                  :size="13"
                  class="animate-spin"
                  aria-hidden="true"
                />
                <Unlink v-else :size="13" aria-hidden="true" />
                解除数据绑定
              </Button>
            </li>
          </ul>

          <NoticeBar v-if="actionError" tone="danger" data-delete-file-error>
            <span class="inline-flex items-center gap-1.5">
              <ShieldAlert :size="14" aria-hidden="true" />
              {{ actionError }}
            </span>
          </NoticeBar>
        </div>

        <DialogFooter>
          <Button type="button" variant="outline" :disabled="deleting" @click="open = false">
            取消
          </Button>
          <Button
            type="button"
            variant="destructive"
            data-confirm-delete-file
            :disabled="!canDelete || deleting"
            @click="confirmDelete"
          >
            <LoaderCircle v-if="deleting" :size="14" class="animate-spin" aria-hidden="true" />
            <Trash2 v-else :size="14" aria-hidden="true" />
            {{ target?.kind === 'source' ? '确认删除整个来源' : '确认删除此版本内容' }}
          </Button>
        </DialogFooter>
      </div>
    </DialogContent>
  </Dialog>
</template>
