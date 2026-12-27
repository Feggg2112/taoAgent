/**
 * 后端还没有导出的接口。
 *
 * 功能先于后端开发时，在自己的目录里补充声明，之后就能像已导出的接口一样调用：
 *
 * ```ts
 * declare module '@/api/pending' {
 *   interface PendingPaths {
 *     '/api/v1/boards': { get: Operation<{ query?: { q?: string }; response: Page<Board> }> }
 *   }
 * }
 * ```
 *
 * 后端导出同一路径后，以导出的为准，这里的声明自动失效，届时删掉即可。
 */

/** 各功能补充的接口声明，由各功能目录合并进来。 */
// eslint-disable-next-line @typescript-eslint/no-empty-object-type -- 空接口用来被各功能扩充
export interface PendingPaths {}

/** 一个待导出接口的描述。 */
interface OperationShape {
  /** 查询参数。 */
  query?: Record<string, unknown>
  /** 路径参数。 */
  path?: Record<string, string>
  /** JSON 正文。 */
  body?: unknown
  /** 成功时的正文，没有正文时写 `undefined`。 */
  response: unknown
}

/** 把简写的描述转成 openapi-fetch 能识别的结构。 */
export type Operation<T extends OperationShape> = {
  parameters: {
    query?: T extends { query: infer Q } ? Q : never
    header?: never
    cookie?: never
  } & (T extends { path: infer P } ? { path: P } : { path?: never })
  responses: {
    200: {
      headers: Record<string, unknown>
      content: { 'application/json': T['response'] }
    }
  }
} & (T extends { body: infer B }
  ? { requestBody: { content: { 'application/json': B } } }
  : { requestBody?: never })

/** 列表的一页，与后端 `Page` 相同。 */
export interface Page<T> {
  /** 本页内容。 */
  items: T[]
  /** 下一页游标，为空表示没有更多。 */
  next_cursor: string | null
}
