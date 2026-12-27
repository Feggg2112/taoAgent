/** 幂等键。保存版本、创建分享、上传文件、创建来源和资产交接都要带，发消息时用作 `client_message_id`。 */

/** 生成一个幂等键。用 http 地址访问局域网部署时没有 `randomUUID`，改用随机字节。 */
export function createIdempotencyKey(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
    byte.toString(16).padStart(2, '0'),
  ).join('')
}

/**
 * 一处提交入口使用的幂等键，例如一个“保存”按钮对应一个实例。
 *
 * 超时或断网时不知道服务端是否已经执行，重试必须沿用原来的键，否则会重复创建。
 * 内容改了则必须换键，否则返回 `IDEMPOTENCY_MISMATCH`。
 *
 * ```ts
 * const submission = new IdempotentSubmission()
 * await call(api.POST('/api/v1/…', { body, headers: submission.headers(body) }))
 * submission.done()
 * ```
 */
export class IdempotentSubmission {
  private key: string | null = null
  private content = ''

  /**
   * 本次提交要带的请求头。内容与上次相同就沿用原来的键。
   * @param content 能代表提交内容的值，须能转成 JSON。文件传名称、大小和修改时间。
   */
  headers(content: unknown): { 'Idempotency-Key': string } {
    const next = JSON.stringify(content) ?? ''
    if (this.key === null || next !== this.content) {
      this.key = createIdempotencyKey()
      this.content = next
    }
    return { 'Idempotency-Key': this.key }
  }

  /** 提交成功后调用。用户再次提交同样的内容时视为新的操作。 */
  done(): void {
    this.key = null
  }
}
