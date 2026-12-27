/** 路由与侧栏入口的声明格式。每个功能在自己的 `routes.ts` 里默认导出一份。 */
import type { Component } from 'vue'
import type { RouteRecordRaw } from 'vue-router'

/**
 * 谁能打开：
 * - `user`：登录用户，缺省值
 * - `admin`：平台管理员，其他人转到无权访问页
 * - `anonymous`：只给未登录的人，已登录时转到首页
 * - `public`：不看登录状态，不读取会话，用于访客分享页
 */
export type Access = 'user' | 'admin' | 'anonymous' | 'public'

/**
 * 外壳：
 * - `workspace`：顶栏 + 侧栏，缺省值
 * - `focus`：只有顶栏，用于登录页和看板编辑器
 * - `blank`：没有外壳，页面自己画全部内容
 */
export type Layout = 'workspace' | 'focus' | 'blank'

declare module 'vue-router' {
  interface RouteMeta {
    /** 浏览器标题。 */
    title: string
    /** 谁能打开。 @default 'user' */
    access?: Access
    /** 使用哪种外壳。 @default 'workspace' */
    layout?: Layout
    /** 侧栏里高亮哪个入口，填该入口的路由名。缺省为路由自己。 */
    nav?: string
    /** 对应《页面覆盖清单》的页面编号。 */
    pages: readonly string[]
  }
}

/** 侧栏分组，按 `NAV_GROUPS` 的顺序显示。 */
export type NavGroup = 'create' | 'work' | 'share' | 'platform' | 'private'

/** 一个侧栏入口。同一页面给两种角色时声明两条。 */
export interface NavEntry {
  /** 目标路由名。 */
  to: string
  /** 显示的文字。 */
  label: string
  /** 图标。 */
  icon: Component
  /** 给哪种角色看。只影响显示，权限由路由和接口判断。 */
  audience: 'member' | 'admin'
  /** 所在分组。`create` 组显示为主按钮。 */
  group: NavGroup
  /** 组内次序，小的在前。 */
  order: number
}

/** 一个功能的路由和入口。 */
export interface FeatureRoutes {
  /** 路由，路径写完整，不嵌套外壳。 */
  routes: RouteRecordRaw[]
  /** 侧栏入口，没有时省略。 */
  nav?: NavEntry[]
}
