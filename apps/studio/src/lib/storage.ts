/** 浏览器本地存储的安全读写。隐私模式或容量已满时静默放弃，不影响页面使用。 */

/** 读取 JSON，读不到或格式不对时返回 `null`，由调用方校验内容。 */
export function readJson(key: string, storage: Storage = localStorage): unknown {
  try {
    return JSON.parse(storage.getItem(key) ?? 'null')
  } catch {
    return null
  }
}

/** 写入 JSON。 */
export function writeJson(key: string, value: unknown, storage: Storage = localStorage): void {
  try {
    storage.setItem(key, JSON.stringify(value))
  } catch {
    // 存不下时只影响下次打开的默认值
  }
}
