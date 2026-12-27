/**
 * 舞台背景的斜纹场，登录页和新建看板首页共用。
 *
 * 平时只有四周隐约可见，指针经过时附近的斜纹亮起，入场时荡开一圈光波。
 * 用户开始输入后调用 `quiet(1)` 让背景静下来。系统要求减少动态效果时只画一张静态图。
 */
import { onBeforeUnmount, onMounted, watch, type Ref } from 'vue'
import { prefersReducedMotion } from '@/lib/motion'
import { useThemeStore } from '@/stores/theme'

/** 斜纹间距，像素。 */
const GAP = 28
/** 指针能照亮的半径，像素。 */
const REACH = 190

interface Wave {
  x: number
  y: number
  startedAt: number
  duration: number
  radius: number
}

const smoothstep = (from: number, to: number, value: number) => {
  const t = Math.min(1, Math.max(0, (value - from) / (to - from)))
  return t * t * (3 - 2 * t)
}

/**
 * 在画布上绘制斜纹场。
 * @param canvas 铺满舞台的画布，标 `aria-hidden`。
 * @param calmArea 标题与标志所在的区域，附近的斜纹压暗，避免干扰阅读。
 */
export function useStripeField(
  canvas: Ref<HTMLCanvasElement | null>,
  calmArea: Ref<HTMLElement | null>,
) {
  const theme = useThemeStore()
  let context: CanvasRenderingContext2D | null = null
  let observer: ResizeObserver | undefined
  let width = 0
  let height = 0
  let colors: string[] = []
  let base = ''
  let calm: { left: number; right: number; top: number; bottom: number } | null = null

  let frame = 0
  let lastFrame = 0
  let waves: Wave[] = []
  // 每个量都有当前值和目标值，逐帧靠近，移动和退场才不会突兀
  const pointer = { x: 0, y: 0, targetX: 0, targetY: 0, glow: 0, targetGlow: 0 }
  const hush = { value: 0, target: 0 }

  function draw(now: number) {
    if (!context || !width) return
    context.clearRect(0, 0, width, height)
    context.lineCap = 'round'
    const rest = (theme.resolvedMode === 'dark' ? 0.26 : 0.2) * (1 - 0.8 * hush.value)
    for (let row = 0, y = GAP / 2; y < height; y += GAP, row++) {
      for (let x = row % 2 ? GAP : GAP / 2; x < width; x += GAP) {
        const edge = smoothstep(
          0.42,
          1.15,
          Math.hypot((x - width / 2) / (width * 0.46), (y - height * 0.4) / (height * 0.56)),
        )
        const light = lightAt(x, y, now) * (1 - hush.value)
        const alpha = Math.min(1, rest * edge + light * 0.9)
        if (alpha < 0.012) continue
        const half = ((4.5 + 13 * light) / 2) * Math.SQRT1_2
        context.globalAlpha = alpha
        context.strokeStyle =
          light > 0.03 ? (colors[Math.floor((x + y) / (GAP * 5)) % 4] ?? base) : base
        context.lineWidth = 1.2 + 2.2 * light
        context.beginPath()
        context.moveTo(x - half, y + half)
        context.lineTo(x + half, y - half)
        context.stroke()
      }
    }
    context.globalAlpha = 1
  }

  function lightAt(x: number, y: number, now: number): number {
    let light = 0
    const distance = Math.hypot(x - pointer.x, y - pointer.y)
    if (pointer.glow > 0.01 && distance < REACH) {
      light = pointer.glow * (1 - distance / REACH) ** 2
    }
    for (const wave of waves) {
      const t = (now - wave.startedAt) / wave.duration
      if (t <= 0 || t >= 1) continue
      const radius = wave.radius * (1 - (1 - t) ** 2.2)
      const offset = Math.abs(Math.hypot(x - wave.x, y - wave.y) - radius) / 70
      if (offset < 1) light = Math.max(light, (1 - offset) ** 2 * (1 - t) * 0.8)
    }
    const inCalm = calm && x > calm.left && x < calm.right && y > calm.top && y < calm.bottom
    return inCalm ? light * 0.22 : light
  }

  function tick(now: number) {
    const elapsed = Math.min(64, now - (lastFrame || now - 16))
    const step = 1 - 0.84 ** (elapsed / 16.7)
    lastFrame = now
    pointer.x += (pointer.targetX - pointer.x) * step
    pointer.y += (pointer.targetY - pointer.y) * step
    pointer.glow += (pointer.targetGlow - pointer.glow) * step * 0.8
    hush.value += (hush.target - hush.value) * step * 0.42
    waves = waves.filter((wave) => now - wave.startedAt < wave.duration)
    draw(now)
    const moving =
      waves.length > 0 ||
      Math.abs(pointer.targetX - pointer.x) + Math.abs(pointer.targetY - pointer.y) > 0.4 ||
      Math.abs(pointer.targetGlow - pointer.glow) > 0.004 ||
      Math.abs(hush.target - hush.value) > 0.004
    // 静止后停掉逐帧绘制，不白白耗电
    frame = moving ? requestAnimationFrame(tick) : 0
    if (!moving) lastFrame = 0
  }

  function wake() {
    if (!context) return
    if (prefersReducedMotion()) {
      pointer.glow = 0
      hush.value = hush.target
      waves = []
      draw(0)
    } else if (!frame) {
      frame = requestAnimationFrame(tick)
    }
  }

  function readColors() {
    const style = getComputedStyle(document.documentElement)
    colors = [1, 2, 3, 4].map((n) => style.getPropertyValue(`--c${n}`).trim())
    base = style.getPropertyValue('--primary').trim()
  }

  function resize() {
    const element = canvas.value
    const box = element?.getBoundingClientRect()
    if (!element || !context || !box?.width) return
    width = box.width
    height = box.height
    const ratio = Math.min(window.devicePixelRatio || 1, 2)
    element.width = width * ratio
    element.height = height * ratio
    context.setTransform(ratio, 0, 0, ratio, 0, 0)
    const area = calmArea.value?.getBoundingClientRect()
    calm = area
      ? {
          left: area.left - box.left - 30,
          right: area.right - box.left + 30,
          top: area.top - box.top - 20,
          bottom: area.bottom - box.top + 16,
        }
      : null
    draw(performance.now())
  }

  onMounted(() => {
    // 单元测试环境没有画布，页面其余部分照常工作
    if (!canvas.value || typeof ResizeObserver === 'undefined') return
    context = canvas.value.getContext('2d')
    if (!context) return
    readColors()
    observer = new ResizeObserver(resize)
    observer.observe(canvas.value)
  })

  watch(
    () => [theme.active, theme.resolvedMode],
    () => {
      readColors()
      wake()
    },
  )

  onBeforeUnmount(() => {
    observer?.disconnect()
    cancelAnimationFrame(frame)
  })

  const toLocal = (clientX: number, clientY: number) => {
    const box = canvas.value?.getBoundingClientRect()
    return { x: clientX - (box?.left ?? 0), y: clientY - (box?.top ?? 0) }
  }

  return {
    /** 指针移动到某处，坐标取自鼠标事件。 */
    point(clientX: number, clientY: number) {
      const { x, y } = toLocal(clientX, clientY)
      pointer.targetX = x
      pointer.targetY = y
      // 刚进入时直接出现在指针处，不从上次的位置滑过来
      if (pointer.glow < 0.02) Object.assign(pointer, { x, y })
      pointer.targetGlow = 0.92 * (1 - hush.target)
      wake()
    },
    /** 指针离开舞台或进入表单。 */
    leave() {
      pointer.targetGlow = 0
      wake()
    },
    /** 背景安静的程度，0 为正常，1 为完全静止。 */
    quiet(level: number) {
      hush.target = level
      pointer.targetGlow = Math.min(pointer.targetGlow, 1 - level)
      wake()
    },
    /** 从某处荡开一圈光波，用于入场和重播。 */
    wave(clientX: number, clientY: number) {
      if (prefersReducedMotion() || hush.target > 0.9) return
      const { x, y } = toLocal(clientX, clientY)
      waves.push({
        x,
        y,
        startedAt: performance.now(),
        duration: 1150,
        radius: Math.hypot(width, height),
      })
      wake()
    },
  }
}
