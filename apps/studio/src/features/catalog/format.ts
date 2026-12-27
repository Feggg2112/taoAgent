/** 数据目录与关系模块的纯展示格式化与徽标映射工具。 */
import type { components } from '@/api/schema'

type Schemas = components['schemas']

/** 计算表的主展示名：分模式数据库附带 `physical_schema`，CSV 无物理表名时退回中文显示名。 */
export function tablePhysicalLabel(table: {
  name: string
  physical_name: string | null
  physical_schema?: string | null
}): string {
  if (!table.physical_name) return table.name
  return table.physical_schema
    ? `${table.physical_schema}.${table.physical_name}`
    : table.physical_name
}

/** 是否存在独立于真实物理名的中文释义。 */
export function hasDistinctChineseName(table: {
  name: string
  physical_name: string | null
}): boolean {
  return Boolean(table.physical_name && table.name && table.name !== table.physical_name)
}

/** 字段逻辑类型中文名。 */
export function fieldTypeLabel(type: Schemas['CatalogFieldView']['type']): string {
  switch (type) {
    case 'text':
      return '文本'
    case 'integer':
      return '整数'
    case 'decimal':
      return '小数'
    case 'date':
      return '日期'
    case 'datetime':
      return '日期时间'
    case 'boolean':
      return '布尔'
    case 'other':
      return '其他'
  }
}

/** 字段时间基准中文名。 */
export function timeBasisLabel(basis: Schemas['AdminFieldDetail']['time_basis']): string {
  switch (basis) {
    case 'business':
      return '业务时区'
    case 'utc':
      return 'UTC'
    case 'offset':
      return '带时区偏移'
    default:
      return '未指定'
  }
}

/** 关系来历中文名。 */
export function originLabel(origin: Schemas['CatalogRelationView']['origin']): string {
  switch (origin) {
    case 'declared':
      return '声明'
    case 'inferred':
      return '推测'
    case 'manual':
      return '人工'
  }
}

/** 关系基数完整中文名。 */
export function cardinalityLabel(
  cardinality: Schemas['CatalogRelationView']['cardinality'],
): string {
  return cardinality === 'one_to_one' ? '一对一（1:1）' : '多对一（N:1）'
}

/** 关系基数画布短标。 */
export function cardinalityShort(
  cardinality: Schemas['CatalogRelationView']['cardinality'],
): string {
  return cardinality === 'one_to_one' ? '1:1' : 'N:1'
}

/** 关系状态徽标配置。 */
export function relationStatusMeta(status: Schemas['RelationDetail']['status']): {
  label: string
  tone: 'ok' | 'primary' | 'warn' | 'danger'
} {
  switch (status) {
    case 'confirmed':
      return { label: '已确认', tone: 'ok' }
    case 'pending':
      return { label: '待确认', tone: 'primary' }
    case 'deferred':
      return { label: '暂不确认', tone: 'warn' }
    case 'rejected':
      return { label: '已拒绝', tone: 'danger' }
  }
}

/** 业务标识状态徽标配置。 */
export function businessKeyStatusMeta(status: Schemas['BusinessKeyDetail']['status']): {
  label: string
  tone: 'ok' | 'warn' | 'danger'
} {
  switch (status) {
    case 'confirmed':
      return { label: '已成立', tone: 'ok' }
    case 'pending':
      return { label: '待核实', tone: 'warn' }
    case 'rejected':
      return { label: '已拒绝', tone: 'danger' }
  }
}

/** 关系疑点代码中文说明。 */
export function relationDoubtLabel(
  doubt: Schemas['RelationDetail']['doubts'][number],
): string {
  switch (doubt) {
    case 'NOT_ENFORCED':
      return '数据库未强制执行该外键'
    case 'NAME_DIFFERS':
      return '两端字段名称不同'
    case 'TYPE_DIFFERS':
      return '两端字段类型不一致'
    case 'TARGET_NOT_UNIQUE':
      return '目标键列不唯一'
    case 'LOW_MATCH':
      return '键值匹配率偏低'
    case 'NOT_SAMPLED':
      return '未开启采样验证'
    case 'MULTIPLE_CANDIDATES':
      return '存在多个候选关联'
    case 'TIMEOUT':
      return '自动识别查询超时'
    case 'COLUMN_CHANGED':
      return '新结构中键列发生变化'
  }
}

/** 业务标识疑点代码中文说明。 */
export function businessKeyDoubtLabel(
  doubt: Schemas['BusinessKeyDetail']['doubts'][number],
): string {
  switch (doubt) {
    case 'INFERRED':
      return '系统推测候选，需人工核实'
    case 'MULTIPLE_CANDIDATES':
      return '存在多个候选标识'
    case 'NOT_UNIQUE':
      return '存在重复值'
    case 'HAS_EMPTY':
      return '存在空值行'
    case 'LOW_MATCH':
      return '匹配率偏低'
    case 'TIMEOUT':
      return '唯一性统计超时'
    case 'COLUMN_CHANGED':
      return '新结构中列已变化'
  }
}

/** 计算匹配率百分比字符串。 */
export function formatMatchRate(
  matched: number | null | undefined,
  total: number | null | undefined,
): string {
  if (matched == null || total == null || total <= 0) return '—'
  return `${((matched / total) * 100).toFixed(1)}%`
}
