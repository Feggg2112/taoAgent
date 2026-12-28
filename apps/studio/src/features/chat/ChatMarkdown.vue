<script lang="ts">
/** 只将 Markdown 语法树映射到固定的 Vue 节点，HTML、链接和图片均不产生可执行内容或网络请求。 */
import { marked, type Token, type Tokens } from 'marked'
import { defineComponent, h, onBeforeUnmount, shallowRef, watch, type PropType, type VNodeChild } from 'vue'

// 仅替换展示文本中的完整编号，避免业务标签被再次解释成 Markdown 或 HTML。
const descriptions: Record<string, string> = {
  ou: '结果列', wg: '画布组件', pl: '分析计划', cb: '计算口径', dm: '分组字段', mt: '指标',
  pg: '画布页面', pn: '下钻面板', rw: '行值', ft: '筛选条件', pa: '参数', co: '明细列',
  ex: '执行记录', fd: '字段', tb: '数据表', src: '数据源', st: '结构版本', rl: '关联关系',
  qs: '问题', cl: '确认项', cc: '确认记录', bd: '看板', tk: '任务', cv: '会话', mg: '消息',
}
const reference = new RegExp('\\b(' + Object.keys(descriptions).join('|') + ')_[A-Za-z0-9_]{1,60}\\b', 'g')
function readable(text: string, labels: Record<string, string>) {
  return text.replace(reference, (id, prefix: string) => {
    const label = labels[id]?.trim()
    if (label && !/^[a-z]{2,3}_[A-Za-z0-9_]+$/.test(label)) return label
    if (id.startsWith('wg_table_')) return '明细表'
    if (id.startsWith('wg_chart_')) return '图表'
    return descriptions[prefix]!
  })
}

function renderTokens(tokens: Token[], labels: Record<string, string>, depth = 0): VNodeChild[] {
  if (depth > 24) return tokens.map(t => t.raw)
  return tokens.map((token): VNodeChild => {
    const nested = () => renderTokens(('tokens' in token && token.tokens) || [], labels, depth + 1)
    switch (token.type) {
      case 'space': return null
      case 'paragraph': return h('p', nested())
      case 'heading': return h('h4', nested())
      case 'strong': return h('strong', nested())
      case 'em': return h('em', nested())
      case 'del': return h('del', nested())
      case 'br': return h('br')
      case 'hr': return h('hr')
      case 'blockquote': return h('blockquote', nested())
      case 'codespan': return h('code', readable(token.text, labels))
      case 'code': return h('pre', [h('code', token.text)])
      case 'list': {
        const list = token as Tokens.List
        return h(list.ordered ? 'ol' : 'ul', { start: list.start || undefined },
          list.items.map(item => h('li', renderTokens(item.tokens, labels, depth + 1))))
      }
      case 'table': {
        const table = token as Tokens.Table
        const row = (cells: Tokens.TableCell[]) => h('tr', cells.map(cell =>
          h(cell.header ? 'th' : 'td', { class: cell.align === 'right' ? 'md-right' : cell.align === 'center' ? 'md-center' : '' }, renderTokens(cell.tokens, labels, depth + 1))))
        return h('div', { class: 'md-scroll' }, [h('table', [
          h('thead', [row(table.header)]), h('tbody', table.rows.map(row)),
        ])])
      }
      case 'link': return nested()
      case 'image': return token.text
      case 'text': return token.tokens ? nested() : readable(token.text, labels)
      default: return token.raw
    }
  })
}

export default defineComponent({
  props: { text: { type: String, required: true }, streaming: Boolean, labels: { type: Object as PropType<Record<string, string>>, default: () => ({}) } },
  setup(props) {
    const source = shallowRef(props.text)
    let frame: number | undefined
    function flush() {
      source.value = props.text
      frame = undefined
    }
    // 同一帧只解析一次，流结束时立即落下最后一段。
    watch(() => [props.text, props.streaming], () => {
      if (props.streaming) frame ??= requestAnimationFrame(flush)
      else {
        if (frame !== undefined) cancelAnimationFrame(frame)
        flush()
      }
    })
    onBeforeUnmount(() => { if (frame !== undefined) cancelAnimationFrame(frame) })
    return () => {
      try {
        return h('div', { class: 'tao-markdown' }, renderTokens(marked.lexer(source.value, { gfm: true, breaks: true }), props.labels))
      } catch {
        return h('div', { class: 'tao-markdown whitespace-pre-wrap' }, readable(props.text, props.labels))
      }
    }
  },
})
</script>

<style>
.tao-markdown { min-width: 0; max-width: 100%; white-space: normal; overflow-wrap: anywhere; line-height: 1.7; }
.tao-markdown :is(p,h4,blockquote,ul,ol,pre,.md-scroll) { margin: .55em 0; }
.tao-markdown > :first-child { margin-top: 0; }
.tao-markdown > :last-child { margin-bottom: 0; }
.tao-markdown :is(strong,h4) { font-weight: 700; }
.tao-markdown :is(ul,ol) { padding-inline-start: 1.55em; list-style: disc outside; }
.tao-markdown ol { list-style-type: decimal; }
.tao-markdown li + li { margin-top: .3em; }
.tao-markdown blockquote { border-left: 3px solid var(--primary); padding-left: .7em; }
.tao-markdown :is(code,pre) { font: .93em/1.6 ui-monospace, monospace; background: var(--muted); border-radius: 5px; padding: .12em .32em; }
.tao-markdown :is(pre,.md-scroll) { max-width: 100%; overflow-x: auto; }
.tao-markdown pre { white-space: pre; padding: .7em; }
.tao-markdown pre code { padding: 0; font: inherit; }
.tao-markdown table { border-collapse: collapse; font-size: .94em; min-width: 100%; }
.tao-markdown :is(th,td) { padding: .3em .6em; white-space: nowrap; border: 1px solid var(--border); text-align: left; }
.tao-markdown .md-right { text-align: right; }
.tao-markdown .md-center { text-align: center; }
.tao-markdown th { background: var(--muted); }
</style>
