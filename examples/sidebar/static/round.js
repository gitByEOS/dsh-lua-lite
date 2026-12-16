// 一轮打字的纯计算：计时格式化、紧迫感分档、成绩结算。不碰 DOM，node 可直接验
const PRESSURE_STEPS = [
  { atMs: 40000, level: "urgent" },
  { atMs: 20000, level: "rising" },
]

export function formatSeconds(elapsedMs) {
  return `${(Math.max(0, elapsedMs) / 1000).toFixed(2)} s`
}

export function pressure(elapsedMs) {
  const step = PRESSURE_STEPS.find((item) => elapsedMs >= item.atMs)
  return step ? step.level : "calm"
}

export function summarize({ elapsedMs, hits, misses }) {
  const minutes = Math.max(0, elapsedMs) / 60000
  const strokes = hits + misses
  return {
    seconds: formatSeconds(elapsedMs),
    speed: minutes > 0 ? Math.round(hits / 5 / minutes) : 0,
    accuracy: strokes ? Math.round((hits / strokes) * 100) : 100,
  }
}
