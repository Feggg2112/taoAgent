/**
 * 多页看板页面协议 v1.0 标准 JSON Schema（Draft-07），供 Ajv 严格结构校验。
 * 全层级启用 `additionalProperties: false`，显式拦截未知组件与非受控脚本字段。
 */

const IDENTIFIER_SCHEMA = {
  type: 'string',
  minLength: 1,
  maxLength: 64,
  pattern: '^[a-zA-Z0-9_-]+$',
} as const

const SHORT_TEXT_SCHEMA = {
  type: 'string',
  minLength: 1,
  maxLength: 128,
} as const

const FILTER_CONDITION_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  required: ['field', 'op', 'value'],
  properties: {
    field: SHORT_TEXT_SCHEMA,
    op: { type: 'string', enum: ['eq', 'ne', 'contains', 'gt', 'gte', 'lt', 'lte'] },
    value: { type: ['string', 'number', 'boolean'] },
  },
} as const

const SORT_RULE_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  required: ['field'],
  properties: {
    field: SHORT_TEXT_SCHEMA,
    direction: { type: 'string', enum: ['asc', 'desc'] },
  },
} as const

const METRIC_BINDING_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  required: ['op'],
  properties: {
    op: { type: 'string', enum: ['count', 'sum', 'avg', 'min', 'max', 'distinct'] },
    field: { anyOf: [SHORT_TEXT_SCHEMA, { type: 'null' }] },
    label: { type: 'string', maxLength: 64 },
    decimals: { type: 'integer', minimum: 0, maximum: 8 },
  },
} as const

const NODE_INTERACTIONS_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    listenTo: {
      type: 'array',
      maxItems: 20,
      items: IDENTIFIER_SCHEMA,
    },
    emitAction: {
      anyOf: [{ type: 'string', enum: ['query', 'reset', 'switchPage'] }, { type: 'null' }],
    },
    targetPageId: {
      anyOf: [IDENTIFIER_SCHEMA, { type: 'null' }],
    },
  },
} as const

/** 构造单个组件节点的严格 Schema 定义。 */
function nodeVariant(type: string, propsSchema: Record<string, unknown>) {
  return {
    type: 'object',
    additionalProperties: false,
    required: ['id', 'type', 'span', 'props'],
    properties: {
      id: IDENTIFIER_SCHEMA,
      type: { const: type },
      title: { type: 'string', maxLength: 128 },
      span: { type: 'integer', minimum: 3, maximum: 12 },
      datasetId: { anyOf: [{ type: 'string', maxLength: 64 }, { type: 'null' }] },
      interactions: NODE_INTERACTIONS_SCHEMA,
      props: propsSchema,
    },
  }
}

/** 协议 v1.0 完整 JSON Schema 对象。 */
export const DASHBOARD_JSON_SCHEMA = {
  $schema: 'http://json-schema.org/draft-07/schema#',
  title: 'AgentStudioDashboardSchemaV1',
  type: 'object',
  additionalProperties: false,
  required: ['protocolVersion', 'title', 'pages'],
  properties: {
    protocolVersion: { const: '1.0' },
    title: SHORT_TEXT_SCHEMA,
    defaultDatasetId: { anyOf: [{ type: 'string', maxLength: 64 }, { type: 'null' }] },
    fixedFilters: {
      type: 'array',
      maxItems: 20,
      items: FILTER_CONDITION_SCHEMA,
    },
    pages: {
      type: 'array',
      minItems: 1,
      maxItems: 20,
      items: {
        type: 'object',
        additionalProperties: false,
        required: ['id', 'name', 'columns', 'nodes'],
        properties: {
          id: IDENTIFIER_SCHEMA,
          name: { type: 'string', minLength: 1, maxLength: 64 },
          columns: { const: 12 },
          nodes: {
            type: 'array',
            maxItems: 80,
            items: {
              oneOf: [
                nodeVariant('heading', {
                  type: 'object',
                  additionalProperties: false,
                  required: ['level', 'text'],
                  properties: {
                    level: { type: 'string', enum: ['h1', 'h2'] },
                    text: { type: 'string', minLength: 1, maxLength: 160 },
                    subtitle: { type: 'string', maxLength: 300 },
                    align: { type: 'string', enum: ['left', 'center', 'right'] },
                  },
                }),
                nodeVariant('text', {
                  type: 'object',
                  additionalProperties: false,
                  required: ['content'],
                  properties: {
                    content: { type: 'string', minLength: 1, maxLength: 2000 },
                    tone: { type: 'string', enum: ['default', 'muted', 'accent'] },
                  },
                }),
                nodeVariant('action-button', {
                  type: 'object',
                  additionalProperties: false,
                  required: ['label', 'action'],
                  properties: {
                    label: { type: 'string', minLength: 1, maxLength: 64 },
                    variant: { type: 'string', enum: ['primary', 'secondary', 'outline'] },
                    action: { type: 'string', enum: ['query', 'reset', 'switchPage'] },
                    targetPageId: { anyOf: [IDENTIFIER_SCHEMA, { type: 'null' }] },
                  },
                }),
                nodeVariant('filter-bar', {
                  type: 'object',
                  additionalProperties: false,
                  required: ['items'],
                  properties: {
                    items: {
                      type: 'array',
                      maxItems: 12,
                      items: {
                        type: 'object',
                        additionalProperties: false,
                        required: ['id', 'field', 'control'],
                        properties: {
                          id: IDENTIFIER_SCHEMA,
                          field: SHORT_TEXT_SCHEMA,
                          label: { type: 'string', maxLength: 64 },
                          control: {
                            type: 'string',
                            enum: ['select', 'input', 'dateRange', 'numberRange', 'segment'],
                          },
                          operator: {
                            anyOf: [
                              { type: 'string', enum: ['eq', 'contains', 'between'] },
                              { type: 'null' },
                            ],
                          },
                          placeholder: { type: 'string', maxLength: 64 },
                          options: {
                            type: 'array',
                            maxItems: 100,
                            items: { type: 'string', maxLength: 128 },
                          },
                        },
                      },
                    },
                    showQueryButton: { type: 'boolean' },
                    showResetButton: { type: 'boolean' },
                    queryLabel: { type: 'string', maxLength: 32 },
                    resetLabel: { type: 'string', maxLength: 32 },
                  },
                }),
                nodeVariant('select-filter', {
                  type: 'object',
                  additionalProperties: false,
                  required: ['field'],
                  properties: {
                    field: SHORT_TEXT_SCHEMA,
                    label: { type: 'string', maxLength: 64 },
                    placeholder: { type: 'string', maxLength: 64 },
                    options: {
                      type: 'array',
                      maxItems: 200,
                      items: { type: 'string', maxLength: 128 },
                    },
                    clearable: { type: 'boolean' },
                  },
                }),
                nodeVariant('search-input', {
                  type: 'object',
                  additionalProperties: false,
                  required: ['field'],
                  properties: {
                    field: SHORT_TEXT_SCHEMA,
                    label: { type: 'string', maxLength: 64 },
                    placeholder: { type: 'string', maxLength: 64 },
                    operator: { type: 'string', enum: ['contains', 'eq'] },
                  },
                }),
                nodeVariant('segment-filter', {
                  type: 'object',
                  additionalProperties: false,
                  required: ['field'],
                  properties: {
                    field: SHORT_TEXT_SCHEMA,
                    label: { type: 'string', maxLength: 64 },
                    options: {
                      type: 'array',
                      maxItems: 24,
                      items: { type: 'string', maxLength: 64 },
                    },
                    includeAll: { type: 'boolean' },
                    allLabel: { type: 'string', maxLength: 32 },
                  },
                }),
                nodeVariant('metric-card', {
                  type: 'object',
                  additionalProperties: false,
                  required: ['op'],
                  properties: {
                    op: { type: 'string', enum: ['count', 'sum', 'avg', 'min', 'max', 'distinct'] },
                    field: { anyOf: [SHORT_TEXT_SCHEMA, { type: 'null' }] },
                    label: { type: 'string', maxLength: 64 },
                    decimals: { type: 'integer', minimum: 0, maximum: 8 },
                    prefix: { type: 'string', maxLength: 16 },
                    suffix: { type: 'string', maxLength: 16 },
                    trendText: { type: 'string', maxLength: 64 },
                    fixedFilters: {
                      type: 'array',
                      maxItems: 20,
                      items: FILTER_CONDITION_SCHEMA,
                    },
                  },
                }),
                nodeVariant('line-chart', {
                  type: 'object',
                  additionalProperties: false,
                  required: ['dimension', 'metric'],
                  properties: {
                    dimension: SHORT_TEXT_SCHEMA,
                    metric: METRIC_BINDING_SCHEMA,
                    sortDirection: { type: 'string', enum: ['asc', 'desc'] },
                    limit: { type: 'integer', minimum: 1, maximum: 50 },
                    smooth: { type: 'boolean' },
                    area: { type: 'boolean' },
                    fixedFilters: {
                      type: 'array',
                      maxItems: 20,
                      items: FILTER_CONDITION_SCHEMA,
                    },
                  },
                }),
                nodeVariant('bar-chart', {
                  type: 'object',
                  additionalProperties: false,
                  required: ['dimension', 'metric'],
                  properties: {
                    dimension: SHORT_TEXT_SCHEMA,
                    metric: METRIC_BINDING_SCHEMA,
                    sortDirection: { type: 'string', enum: ['asc', 'desc'] },
                    limit: { type: 'integer', minimum: 1, maximum: 50 },
                    horizontal: { type: 'boolean' },
                    fixedFilters: {
                      type: 'array',
                      maxItems: 20,
                      items: FILTER_CONDITION_SCHEMA,
                    },
                  },
                }),
                nodeVariant('pie-chart', {
                  type: 'object',
                  additionalProperties: false,
                  required: ['dimension', 'metric'],
                  properties: {
                    dimension: SHORT_TEXT_SCHEMA,
                    metric: METRIC_BINDING_SCHEMA,
                    donut: { type: 'boolean' },
                    limit: { type: 'integer', minimum: 1, maximum: 20 },
                    fixedFilters: {
                      type: 'array',
                      maxItems: 20,
                      items: FILTER_CONDITION_SCHEMA,
                    },
                  },
                }),
                nodeVariant('data-table', {
                  type: 'object',
                  additionalProperties: false,
                  required: ['columns'],
                  properties: {
                    columns: {
                      type: 'array',
                      minItems: 1,
                      maxItems: 50,
                      items: {
                        type: 'object',
                        additionalProperties: false,
                        required: ['field'],
                        properties: {
                          field: SHORT_TEXT_SCHEMA,
                          label: { type: 'string', maxLength: 64 },
                          align: { type: 'string', enum: ['left', 'center', 'right'] },
                          width: {
                            anyOf: [
                              { type: 'integer', minimum: 60, maximum: 800 },
                              { type: 'null' },
                            ],
                          },
                          decimals: {
                            anyOf: [{ type: 'integer', minimum: 0, maximum: 8 }, { type: 'null' }],
                          },
                          thousands: { type: 'boolean' },
                          currency: { type: 'string', enum: ['', '¥', '$'] },
                          bold: { type: 'boolean' },
                          rules: {
                            type: 'array',
                            maxItems: 12,
                            items: {
                              type: 'object',
                              additionalProperties: false,
                              required: ['op', 'value', 'color'],
                              properties: {
                                op: {
                                  type: 'string',
                                  enum: ['eq', 'ne', 'contains', 'gt', 'gte', 'lt', 'lte'],
                                },
                                value: { type: ['string', 'number', 'boolean'] },
                                color: { type: 'string', pattern: '^#[0-9a-fA-F]{6}$' },
                                badge: { type: 'boolean' },
                              },
                            },
                          },
                        },
                      },
                    },
                    pageSize: { type: 'integer', minimum: 1, maximum: 200 },
                    defaultSort: {
                      type: 'array',
                      maxItems: 5,
                      items: SORT_RULE_SCHEMA,
                    },
                    striped: { type: 'boolean' },
                    bordered: { type: 'boolean' },
                    fixedFilters: {
                      type: 'array',
                      maxItems: 20,
                      items: FILTER_CONDITION_SCHEMA,
                    },
                  },
                }),
              ],
            },
          },
        },
      },
    },
  },
} as const
