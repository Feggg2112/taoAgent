/** 个人文件管理（P-15）、上传与 CSV 解析核对（P-16）以及引用保护删除（P-17）单元测试。 */
import { File as NodeFile } from 'node:buffer'
import { VueQueryPlugin } from '@tanstack/vue-query'
import { mount, type VueWrapper } from '@vue/test-utils'
import { http, HttpResponse } from 'msw'
import { createPinia, setActivePinia } from 'pinia'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { rememberTokens } from '@/api/client'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import { resetMockState, setMockUser } from '@/mocks/data'
import { problemResponse } from '@/mocks/lib/problem'
import { server } from '@/mocks/server'
import { createAppRouter } from '@/router'
import FileChangesDialog from '@/features/sources/FileChangesDialog.vue'
import FileReferencesDialog, { type DeleteFileTarget } from '@/features/sources/FileReferencesDialog.vue'
import FileUploadDialog from '@/features/sources/FileUploadDialog.vue'
import PersonalFilesView from '@/features/sources/PersonalFilesView.vue'

type Schemas = components['schemas']

let mounted: VueWrapper | null = null

beforeAll(() => {
  server.listen({ onUnhandledFrame: 'error' })
})

beforeEach(() => {
  resetMockState()
  rememberTokens(null)
  queryClient.clear()
  setActivePinia(createPinia())
})

afterEach(() => {
  vi.unstubAllGlobals()
  mounted?.unmount()
  mounted = null
  document.body.innerHTML = ''
  server.resetHandlers()
  resetMockState()
  rememberTokens(null)
  queryClient.clear()
})

afterAll(() => {
  server.close()
})

function buildSampleVersion(overrides: Partial<Schemas['FileVersionItem']> = {}): Schemas['FileVersionItem'] {
  return {
    id: 'fv_q4_csv_1',
    file_version_no: 1,
    is_current: true,
    original_name: '华东Q4销售明细.csv',
    format: 'csv',
    size_bytes: 184_320,
    status: 'ready',
    failure_code: null,
    row_count: 1420,
    csv: {
      encoding: 'utf-8',
      encoding_guessed: false,
      delimiter: ',',
      date_order: 'ymd',
    },
    uploaded_by: '林夏',
    uploaded_at: '2026-12-27T10:00:00+08:00',
    deleted_at: null,
    ...overrides,
  }
}

async function mountPersonalFilesRoute() {
  setMockUser('linxia')
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createAppRouter(createMemoryHistory())
  await router.push('/files')
  await router.isReady()

  const wrapper = mount(
    { template: '<RouterView />' },
    {
      attachTo: document.body,
      global: {
        plugins: [pinia, [VueQueryPlugin, { queryClient }], router],
      },
    },
  )
  mounted = wrapper
  await vi.waitFor(() => {
    expect(wrapper.findComponent(PersonalFilesView).exists()).toBe(true)
    expect(wrapper.find('[data-my-file-card="sr_my_q4_csv"]').exists()).toBe(true)
  })
  return { wrapper, router }
}

describe('PersonalFilesView 个人文件管理（P-15）', () => {
  it('展示个人文件列表、版本历史，支持业务标识/关系确认拒绝（无 defer）与 AI 范围预览提交', async () => {
    const v1 = buildSampleVersion()
    const v2 = buildSampleVersion({
      id: 'fv_q4_csv_2',
      file_version_no: 2,
      is_current: false,
      original_name: '华东Q4销售明细_12月.csv',
      status: 'needs_action',
    })
    let bkStatus: Schemas['BusinessKeyDetail']['status'] = 'pending'
    let relStatus: Schemas['RelationDetail']['status'] = 'pending'
    let policyDryRunCalled = false
    let policyCommitIfMatch: string | null = null
    let policyAckSent = false

    server.use(
      http.get('/api/v1/my/sources', () =>
        HttpResponse.json<Schemas['Page_MySourceItem_']>({
          items: [
            {
              id: 'sr_my_q4_csv',
              name: '华东Q4销售明细',
              kind: 'csv',
              status: 'active',
              ai_enabled: false,
              doubts: bkStatus === 'pending' || relStatus === 'pending' ? 2 : 0,
              reference_count: 1,
              current_file: v1,
              latest_file: v2,
            },
          ],
          next_cursor: null,
        }),
      ),
      http.get('/api/v1/my/sources/:id', () =>
        HttpResponse.json<Schemas['MySourceDetail']>(
          {
            id: 'sr_my_q4_csv',
            name: '华东Q4销售明细',
            kind: 'csv',
            status: 'active',
            ai_enabled: false,
            doubts: 2,
            reference_count: 1,
            current_file: v1,
            latest_file: v2,
            timezone: 'Asia/Shanghai',
            model_data_level: 'none',
          },
          { headers: { ETag: '"3"' } },
        ),
      ),
      http.get('/api/v1/my/sources/:id/file-versions', () =>
        HttpResponse.json<Schemas['Page_FileVersionItem_']>({
          items: [v2, v1],
          next_cursor: null,
        }),
      ),
      http.get('/api/v1/sources/:sourceId/catalog', () =>
        HttpResponse.json<Schemas['CatalogView']>({
          source: {
            id: 'sr_my_q4_csv',
            name: '华东Q4销售明细',
            kind: 'csv',
            structure_no: 1,
            file_version_no: 1,
          },
          tables: [
            {
              id: 'tb_csv_main',
              name: '销售明细',
              physical_name: 'sales_q4',
              row_meaning: '每行一笔订单',
              allow_detail: true,
              ai_visible: false,
              ready: true,
              fields: [
                {
                  id: 'fd_no',
                  name: '订单号',
                  physical_name: 'order_no',
                  type: 'text',
                  key: 'primary',
                  comment: null,
                  ai_visible: false,
                },
                {
                  id: 'fd_amt',
                  name: '实付金额',
                  physical_name: 'paid_amt',
                  type: 'decimal',
                  key: null,
                  comment: null,
                  ai_visible: false,
                },
              ],
            },
          ],
          relations: [],
        }),
      ),
      http.get('/api/v1/my/tables/:id/business-keys', () =>
        HttpResponse.json<Schemas['Page_BusinessKeyDetail_']>({
          items: [
            {
              id: 'bk_1',
              table_id: 'tb_csv_main',
              kind: 'identity',
              columns: [{ field_id: 'fd_no' }],
              target_table_id: null,
              origin: 'inferred',
              status: bkStatus,
              basis: null,
              doubts: ['INFERRED'],
              evidence: { rows: 1420, empty_rows: 0, unique: true, matched_rows: null },
              decided_by: null,
              decided_at: null,
            },
          ],
          next_cursor: null,
        }),
      ),
      http.post('/api/v1/my/business-keys/:id/confirm', () => {
        bkStatus = 'confirmed'
        return HttpResponse.json({ id: 'bk_1', status: 'confirmed' })
      }),
      http.get('/api/v1/my/sources/:id/relations', () =>
        HttpResponse.json<Schemas['Page_RelationDetail_']>({
          items: [
            {
              id: 'rl_my_1',
              from_table: 'tb_csv_main',
              to_table: 'tb_csv_main',
              cardinality: 'many_to_one',
              origin: 'inferred',
              keys: [{ from_field: 'fd_no', to_field: 'fd_no' }],
              status: relStatus,
              basis: null,
              doubts: ['LOW_MATCH'],
              evidence: {
                types_match: true,
                target_unique: true,
                from_rows: 100,
                matched_rows: 70,
                null_keys: 0,
              },
              replaces_id: null,
              note: null,
              decided_by: null,
              decided_at: null,
            },
          ],
          next_cursor: null,
        }),
      ),
      http.post('/api/v1/my/relations/:id/reject', () => {
        relStatus = 'rejected'
        return HttpResponse.json({ id: 'rl_my_1', status: 'rejected' })
      }),
      http.put('/api/v1/my/sources/:id/access-policy', async ({ request }) => {
        const body = (await request.json()) as Schemas['MyAccessPolicyUpdate']
        if (body.dry_run) {
          policyDryRunCalled = true
          return HttpResponse.json<
            Schemas['AccessPolicyPreview'] | Schemas['AccessPolicyApplied']
          >({
            will_send: [
              {
                table: '销售明细',
                physical_name: 'sales_q4',
                fields: [
                  { name: '订单号', physical_name: 'order_no', type: 'text', comment: null },
                ],
              },
            ],
            held_back: [],
            revoked_users: [],
          })
        }
        policyCommitIfMatch = request.headers.get('If-Match')
        policyAckSent = body.ai_disclosure_acknowledged
        return HttpResponse.json<
          Schemas['AccessPolicyPreview'] | Schemas['AccessPolicyApplied']
        >(
          { unready_tables: [], unusable_relations: [] },
          { headers: { ETag: '"4"' } },
        )
      }),
    )

    const { wrapper } = await mountPersonalFilesRoute()

    // 列表展示当前版本、最新版本、疑点数、引用数、AI 状态
    const card = wrapper.find('[data-my-file-card="sr_my_q4_csv"]')
    expect(card.text()).toContain('当前 F1')
    expect(card.text()).toContain('最新 F2')
    expect(card.text()).toContain('2 项待确认疑点')
    expect(card.text()).toContain('1 处引用')
    expect(card.text()).toContain('AI 默认关')

    // 版本列表展示 F2 和 F1
    await vi.waitFor(() => {
      expect(wrapper.find('[data-file-version-row="fv_q4_csv_2"]').exists()).toBe(true)
      expect(wrapper.find('[data-file-version-row="fv_q4_csv_1"]').exists()).toBe(true)
    })

    // 切换到业务标识与关系疑点页签：确认业务标识、拒绝关系，且不存在任何 defer / 暂不确认按钮
    await wrapper.find('[data-file-tab="doubts"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-my-bk-row="bk_1"]').exists()).toBe(true)
      expect(wrapper.find('[data-my-rel-row="rl_my_1"]').exists()).toBe(true)
    })
    expect(wrapper.find('[data-my-relations-section]').text()).not.toContain('暂不确认')
    expect(wrapper.find('[data-my-business-keys-section]').text()).not.toContain('暂不确认')

    await wrapper.find('[data-confirm-bk="bk_1"]').trigger('click')
    await vi.waitFor(() => {
      expect(bkStatus).toBe('confirmed')
    })

    await wrapper.find('[data-reject-rel="rl_my_1"]').trigger('click')
    await vi.waitFor(() => {
      expect(relStatus).toBe('rejected')
    })

    // 切换到允许 AI 使用范围页签：勾选字段 → dry_run 预览 → 勾选确认 → 带 If-Match 生效
    await wrapper.find('[data-file-tab="ai"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-ai-field-check="fd_no"]').exists()).toBe(true)
    })

    await wrapper.find('[data-ai-field-check="fd_no"]').trigger('click')
    await wrapper.find('[data-preview-my-ai-policy]').trigger('click')

    await vi.waitFor(() => {
      expect(policyDryRunCalled).toBe(true)
      expect(document.body.querySelector('[data-my-ai-preview-dialog]')).not.toBeNull()
    })

    const ackBox = document.body.querySelector('[data-my-ai-ack]') as HTMLElement
    ackBox.click()
    await vi.waitFor(() => {
      const commitBtn = document.body.querySelector('[data-commit-my-ai-policy]') as HTMLButtonElement
      expect(commitBtn.disabled).toBe(false)
      commitBtn.click()
    })

    await vi.waitFor(() => {
      expect(policyCommitIfMatch).toBe('"3"')
      expect(policyAckSent).toBe(true)
    })
  })
})

describe('FileUploadDialog 上传与 50 MiB 预检（P-16）', () => {
  it('拦截超过 50 MiB 的文件且不发起上传请求，合法文件携带 Idempotency-Key 并在 needs_action 时触发核对事件', async () => {
    // 规避 Vitest 5.1.2 与 jsdom 31.3.0 的 FormData/Blob 互转缺陷：仅在测试内借原生 Response 取得 Node FormData 与 File
    const probed = await new Response(
      '--b\r\nContent-Disposition: form-data; name="k"\r\n\r\nv\r\n--b--\r\n',
      { headers: { 'Content-Type': 'multipart/form-data; boundary=b' } },
    ).formData()
    vi.stubGlobal('FormData', probed.constructor)
    vi.stubGlobal('File', NodeFile)

    setMockUser('linxia')
    let uploadCalls = 0
    let capturedIdempotency: string | null = null
    let capturedFileName: string | null = null

    server.use(
      http.post('/api/v1/my/sources', async ({ request }) => {
        uploadCalls += 1
        capturedIdempotency = request.headers.get('Idempotency-Key')
        const fd = await request.formData()
        const uploaded = fd.get('file')
        capturedFileName =
          typeof uploaded === 'object' && uploaded !== null && 'name' in uploaded
            ? String((uploaded as { name: unknown }).name)
            : null
        return HttpResponse.json<Schemas['FileUploadAccepted']>(
          {
            source_id: 'sr_my_new_1',
            file_version_id: 'fv_new_1',
            file_version_no: 1,
            same_as_version_no: null,
            task_id: 'tk_parse_csv_1',
          },
          { status: 202 },
        )
      }),
      http.get('/api/v1/tasks/:id', () =>
        HttpResponse.json<Schemas['TaskDetail']>({
          id: 'tk_parse_csv_1',
          kind: 'file_parse',
          status: 'waiting_user',
          stage: 'csv_confirm',
          conversation_id: null,
          source_id: 'sr_my_new_1',
          error_code: null,
          result: { status: 'needs_action' },
          cancel_requested_at: null,
          created_at: '2026-12-27T10:00:00+08:00',
          started_at: '2026-12-27T10:00:00+08:00',
          finished_at: '2026-12-27T10:00:01+08:00',
        }),
      ),
    )

    const onNeedsAction = vi.fn()
    const wrapper = mount(FileUploadDialog, {
      attachTo: document.body,
      props: {
        open: true,
        mode: 'create',
        pollIntervalMs: 10,
        onNeedsAction,
      },
      global: { plugins: [createPinia(), [VueQueryPlugin, { queryClient }]] },
    })
    mounted = wrapper

    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-file-input]')).not.toBeNull()
    })

    // 1. 构造超过 50 MiB 的虚拟文件（用 defineProperty 指定 size 避免分配大内存）
    const oversized = new File(['abc'], 'huge.csv', { type: 'text/csv' })
    Object.defineProperty(oversized, 'size', { value: 50 * 1024 * 1024 + 1 })

    const inputEl = document.body.querySelector('[data-file-input]') as HTMLInputElement
    Object.defineProperty(inputEl, 'files', { value: [oversized], configurable: true })
    inputEl.dispatchEvent(new Event('change'))

    await vi.waitFor(() => {
      const errBox = document.body.querySelector('[data-file-client-error]')
      expect(errBox).not.toBeNull()
      expect(errBox!.textContent).toContain('50 MiB')
    })
    expect(uploadCalls).toBe(0)

    // 2. 选择合法 CSV 文件上传，验证携带 Idempotency-Key 且轮询后触发 needsAction
    const validFile = new File(['订单号,金额\nA01,100\n'], 'sales.csv', { type: 'text/csv' })
    Object.defineProperty(inputEl, 'files', { value: [validFile], configurable: true })
    inputEl.dispatchEvent(new Event('change'))

    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-selected-file-name]')?.textContent).toContain(
        'sales.csv',
      )
    })

    const submitBtn = document.body.querySelector('[data-file-upload-submit]') as HTMLButtonElement
    expect(submitBtn.disabled).toBe(false)
    submitBtn.click()

    await vi.waitFor(() => {
      expect(uploadCalls).toBe(1)
      expect(capturedIdempotency).toBeTruthy()
      expect(capturedFileName).toBe('sales.csv')
      expect(onNeedsAction).toHaveBeenCalledWith({
        sourceId: 'sr_my_new_1',
        fileVersionId: 'fv_new_1',
        fileVersionNo: 1,
      })
    })
  })
})

describe('FileChangesDialog CSV 预览与重新配置解析（P-16）', () => {
  it('展示 CSV 缺列名提示、警告与前 5 行纯文本预览，提交 parse-config 重新解析后支持映射启用', async () => {
    setMockUser('linxia')
    let parseConfigPayload: Schemas['ParseConfig'] | null = null
    let activatePayload: Schemas['StructureDecision'] | null = null
    let reparsed = false

    server.use(
      http.get('/api/v1/my/file-versions/:id/changes', () => {
        if (!reparsed) {
          return HttpResponse.json<Schemas['FileChanges']>({
            file_version_no: 2,
            status: 'needs_action',
            failure_code: 'DATE_AMBIGUOUS',
            problems: [{ sheet: null, column: '下单日期', rows: [2, 5], row_count: 2 }],
            notices: [
              { code: 'PRECISION_LOST', sheet: null, column: '长单号', rows: [3], row_count: 1 },
            ],
            csv: {
              encoding: 'gb18030',
              encoding_guessed: true,
              delimiter: ';',
              date_order: null,
            },
            preview: [
              {
                sheet: null,
                columns: ['订单号', '下单日期', '实付金额'],
                rows: [
                  ['O-101', '01/02/2026', '100.00'],
                  ['O-102', '03/04/2026', '50.00'],
                ],
              },
            ],
            changes: [
              {
                kind: 'renamed',
                table: '销售明细',
                field_id: 'fd_amt',
                from: '支付金额',
                candidates: ['实付金额'],
              },
            ],
            keys: [{ table: '销售明细', unique: true, empty_rows: 0 }],
            relations: [],
            totals: [{ table: '销售明细', field: '实付金额', before: '100.00', now: '150.00' }],
            coverage: [],
            affected: { boards: 2, shares: 1 },
          })
        }
        return HttpResponse.json<Schemas['FileChanges']>({
          file_version_no: 2,
          status: 'needs_action',
          failure_code: null,
          problems: [],
          notices: [],
          csv: { encoding: 'utf-8', encoding_guessed: false, delimiter: ',', date_order: 'dmy' },
          preview: [
            {
              sheet: null,
              columns: ['订单号', '下单日期', '实付金额'],
              rows: [['O-101', '2026-02-01', '100.00']],
            },
          ],
          changes: [
            {
              kind: 'renamed',
              table: '销售明细',
              field_id: 'fd_amt',
              from: '支付金额',
              candidates: ['实付金额'],
            },
          ],
          keys: [{ table: '销售明细', unique: true, empty_rows: 0 }],
          relations: [],
          totals: [{ table: '销售明细', field: '实付金额', before: '100.00', now: '150.00' }],
          coverage: [],
          affected: { boards: 2, shares: 1 },
        })
      }),
      http.put('/api/v1/my/file-versions/:id/parse-config', async ({ request }) => {
        parseConfigPayload = (await request.json()) as Schemas['ParseConfig']
        reparsed = true
        return HttpResponse.json<Schemas['TaskRef']>({ task_id: 'tk_reparse_1' }, { status: 202 })
      }),
      http.get('/api/v1/tasks/:id', () =>
        HttpResponse.json<Schemas['TaskDetail']>({
          id: 'tk_reparse_1',
          kind: 'file_parse',
          status: 'finished',
          stage: null,
          conversation_id: null,
          source_id: 'sr_my_q4_csv',
          error_code: null,
          result: {},
          cancel_requested_at: null,
          created_at: '2026-12-27T10:00:00+08:00',
          started_at: '2026-12-27T10:00:00+08:00',
          finished_at: '2026-12-27T10:00:01+08:00',
        }),
      ),
      http.post('/api/v1/my/file-versions/:id/activate', async ({ request }) => {
        activatePayload = (await request.json()) as Schemas['StructureDecision']
        return HttpResponse.json<Schemas['FileVersionItem']>(
          buildSampleVersion({ id: 'fv_q4_csv_2', file_version_no: 2, is_current: true }),
        )
      }),
    )

    const onActivated = vi.fn()
    const wrapper = mount(FileChangesDialog, {
      attachTo: document.body,
      props: {
        open: true,
        fileVersionId: 'fv_q4_csv_2',
        versionMeta: buildSampleVersion({
          id: 'fv_q4_csv_2',
          file_version_no: 2,
          is_current: false,
          status: 'needs_action',
        }),
        pollIntervalMs: 10,
        onActivated,
      },
      global: { plugins: [createPinia(), [VueQueryPlugin, { queryClient }]] },
    })
    mounted = wrapper

    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-file-preview]')).not.toBeNull()
    })

    // 核验前 5 行纯文本预览、警告和影响范围
    expect(document.body.textContent).toContain('O-101')
    expect(document.body.textContent).toContain('PRECISION_LOST')
    expect(document.body.textContent).toContain('150.00')
    // CSV 严禁提供 Excel 表头行配置
    expect(document.body.querySelector('[data-excel-header-rows]')).toBeNull()

    // 改选 UTF-8 + 逗号 + DMY 日期序并重新解析
    const encSelect = document.body.querySelector('[data-parse-encoding]') as HTMLSelectElement
    encSelect.value = 'utf-8'
    encSelect.dispatchEvent(new Event('change'))
    const delSelect = document.body.querySelector('[data-parse-delimiter]') as HTMLSelectElement
    delSelect.value = ','
    delSelect.dispatchEvent(new Event('change'))
    const dateSelect = document.body.querySelector('[data-parse-date-order]') as HTMLSelectElement
    dateSelect.value = 'dmy'
    dateSelect.dispatchEvent(new Event('change'))

    const reparseBtn = document.body.querySelector('[data-submit-parse-config]') as HTMLButtonElement
    reparseBtn.click()

    await vi.waitFor(() => {
      expect(parseConfigPayload).toEqual({
        encoding: 'utf-8',
        delimiter: ',',
        date_order: 'dmy',
      })
      expect(document.body.textContent).toContain('2026-02-01')
    })

    // 勾选改名后保持 AI 可见并启用新版
    const keepAi = document.body.querySelector('[data-keep-ai="fd_amt"]') as HTMLElement
    keepAi.click()
    const activateBtn = document.body.querySelector('[data-activate-file-version]') as HTMLButtonElement
    activateBtn.click()

    await vi.waitFor(() => {
      expect(activatePayload).toEqual({
        mappings: [
          { field_id: 'fd_amt', new_physical_name: '实付金额', keep_ai_visible: true },
        ],
        accept_missing: [],
      })
      expect(onActivated).toHaveBeenCalled()
    })
  })
})

describe('FileReferencesDialog 引用清单、解除绑定与安全删除（P-17）', () => {
  it('存在引用时禁删，解除看板数据绑定后引用清零并成功删除文件版本', async () => {
    setMockUser('linxia')
    let released = false
    let releaseBody: Schemas['ReleaseDataRequest'] | null = null
    let deletedCalled = false

    server.use(
      http.get('/api/v1/my/file-versions/:id/references', () =>
        HttpResponse.json<Schemas['FileReferences']>({
          file_version_no: 1,
          is_current: false,
          references: released
            ? []
            : [
                {
                  board_id: 'bd_7',
                  title: 'Q4 归档台账',
                  owner: '林夏',
                  owner_active: true,
                  archived: true,
                  draft: true,
                  version_nos: [1],
                },
              ],
        }),
      ),
      http.get('/api/v1/boards/:boardId/versions', () =>
        HttpResponse.json<Schemas['Page_VersionSummary_']>({
          items: [
            {
              id: 'vr_7_1',
              version_no: 1,
              source: { id: 'sr_my_q4_csv', name: '华东Q4销售明细', kind: 'csv' },
              created_by: '林夏',
              created_at: '2026-12-20T10:00:00+08:00',
            },
          ],
          next_cursor: null,
        }),
      ),
      http.post('/api/v1/boards/:boardId/release-data', async ({ request }) => {
        releaseBody = (await request.json()) as Schemas['ReleaseDataRequest']
        released = true
        return new HttpResponse(null, { status: 204 })
      }),
      http.delete('/api/v1/my/file-versions/:id', () => {
        if (!released) {
          return problemResponse('FILE_IN_USE', '仍有看板在读取此文件')
        }
        deletedCalled = true
        return new HttpResponse(null, { status: 204 })
      }),
    )

    const target: DeleteFileTarget = {
      kind: 'version',
      sourceId: 'sr_my_q4_csv',
      sourceName: '华东Q4销售明细',
      fileVersion: buildSampleVersion({ id: 'fv_q4_csv_1', file_version_no: 1, is_current: false }),
    }
    const onDeleted = vi.fn()
    const wrapper = mount(FileReferencesDialog, {
      attachTo: document.body,
      props: { open: true, target, onDeleted },
      global: { plugins: [createPinia(), [VueQueryPlugin, { queryClient }]] },
    })
    mounted = wrapper

    // 初始展示已归档看板引用并禁用删除按钮
    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-reference-board="bd_7"]')).not.toBeNull()
    })
    expect(document.body.textContent).toContain('Q4 归档台账')
    expect(document.body.textContent).toContain('已归档')
    const deleteBtn = document.body.querySelector('[data-confirm-delete-file]') as HTMLButtonElement
    expect(deleteBtn.disabled).toBe(true)

    // 点击「解除数据绑定」
    const releaseBtn = document.body.querySelector('[data-release-board="bd_7"]') as HTMLButtonElement
    releaseBtn.click()

    await vi.waitFor(() => {
      expect(releaseBody).toEqual({ version_ids: ['vr_7_1'], include_draft: true })
      expect(document.body.querySelector('[data-references-clear]')).not.toBeNull()
      expect(deleteBtn.disabled).toBe(false)
    })

    // 确认删除
    deleteBtn.click()
    await vi.waitFor(() => {
      expect(deletedCalled).toBe(true)
      expect(onDeleted).toHaveBeenCalledWith({ kind: 'version', id: 'fv_q4_csv_1' })
    })
  })
})
