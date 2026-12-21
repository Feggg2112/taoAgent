import { type ClassValue, clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'

/**
 * 合并条件 CSS 类名并自动解决 Tailwind 工具类冲突。
 * @param inputs 任意数量的类名字符串、对象或数组。
 * @returns 去重合并后的类名字符串。
 */
export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

/**
 * 从对象中排除指定键，生成浅拷贝（用于向 Reka UI 原语透传属性时剔除 class 等自定义键）。
 * @param source 源对象。
 * @param keys 需要排除的键名列表。
 * @returns 排除指定键后的新对象。
 */
export function omitKeys<T extends object, K extends keyof T>(
  source: T,
  keys: readonly K[],
): Omit<T, K> {
  const result = { ...source }
  for (const key of keys) {
    delete result[key]
  }
  return result
}
