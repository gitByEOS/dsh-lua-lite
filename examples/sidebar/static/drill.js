import { formatSeconds, pressure, summarize } from "./round.js"

const passage = document.querySelector("#passage")
const entry = document.querySelector("#entry")
const stats = document.querySelector("#stats")
const timer = document.querySelector("#timer")
const overlay = document.querySelector("#overlay")
const overlayTag = document.querySelector("#overlay-tag")
const overlayTitle = document.querySelector("#overlay-title")
const overlayMeta = document.querySelector("#overlay-meta")
const overlayAction = document.querySelector("#overlay-action")

let lines = []
let index = 0
let hits = 0
let misses = 0
let phase = "idle"
let startedAt = 0
let elapsedMs = 0
let frameId = 0
let beat = -1

function resetRound() {
  index = 0
  hits = 0
  misses = 0
  elapsedMs = 0
  beat = -1
  entry.value = ""
}

function paintTimer() {
  timer.textContent = formatSeconds(elapsedMs)
  timer.dataset.pressure = pressure(elapsedMs)
  const currentBeat = Math.floor(elapsedMs / 1000)
  if (currentBeat === beat) return
  beat = currentBeat
  timer.classList.remove("beat")
  void timer.offsetWidth
  timer.classList.add("beat")
}

function tick() {
  elapsedMs = performance.now() - startedAt
  paintTimer()
  frameId = requestAnimationFrame(tick)
}

function paint() {
  const target = lines[index] || ""
  const typed = entry.value
  passage.replaceChildren()
  for (let i = 0; i < target.length; i += 1) {
    const span = document.createElement("span")
    span.textContent = target[i]
    if (i < typed.length) span.className = typed[i] === target[i] ? "done" : "bad"
    passage.append(span)
  }
  const total = hits + misses
  const accuracy = total ? Math.round((hits / total) * 100) : 100
  stats.textContent = `第 ${index + 1} / ${lines.length} 题 · 准确 ${accuracy}%`
}

function advance() {
  if (entry.value !== lines[index]) return
  if (index + 1 >= lines.length) return finishRound()
  index += 1
  entry.value = ""
  paint()
}

function overlayView() {
  if (!lines.length) {
    return { tag: "词库", title: "没有可打的句子", meta: "让右侧助手往 drills.json 写几句，再点重新载入词库", action: "等待词库", isReady: false }
  }
  if (phase === "done") {
    const result = summarize({ elapsedMs, hits, misses })
    return { tag: "结算", title: result.seconds, meta: `${result.speed} 字/分 · 准确 ${result.accuracy}% · 共 ${lines.length} 句`, action: "再来一次", isReady: true }
  }
  return { tag: "准备", title: "点击开始，读秒立刻跳", meta: `共 ${lines.length} 句 · 打完最后一句自动结算`, action: "开始", isReady: true }
}

function showOverlay() {
  const view = overlayView()
  overlayTag.textContent = view.tag
  overlayTitle.textContent = view.title
  overlayMeta.textContent = view.meta
  overlayAction.textContent = view.action
  overlayAction.disabled = !view.isReady
  overlay.hidden = false
  entry.disabled = true
}

function startRound() {
  if (!lines.length) return
  resetRound()
  phase = "running"
  overlay.hidden = true
  entry.disabled = false
  startedAt = performance.now()
  paintTimer()
  paint()
  entry.focus()
  cancelAnimationFrame(frameId)
  frameId = requestAnimationFrame(tick)
}

function finishRound() {
  cancelAnimationFrame(frameId)
  elapsedMs = performance.now() - startedAt
  phase = "done"
  paint()
  paintTimer()
  showOverlay()
}

entry.addEventListener("input", () => {
  const target = lines[index] || ""
  const typed = entry.value
  const at = typed.length - 1
  if (at >= 0 && typed.length > target.length) misses += 1
  else if (at >= 0) typed[at] === target[at] ? hits += 1 : misses += 1
  paint()
})

entry.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault()
    advance()
  }
})

async function loadDeck() {
  const response = await fetch("/drills.json", { cache: "no-store" })
  const deck = await response.json()
  lines = Array.isArray(deck.lines) ? deck.lines.filter((line) => typeof line === "string" && line) : []
  document.querySelector("h1").textContent = deck.title || "打字台"
  cancelAnimationFrame(frameId)
  phase = "idle"
  resetRound()
  paint()
  paintTimer()
  showOverlay()
}

const foldButton = document.querySelector("#fold")

// 箭头方向从 body.rail-hidden 派生，状态只有一处事实源
function renderFold() {
  const isFolded = document.body.classList.contains("rail-hidden")
  foldButton.textContent = isFolded ? "<< 展开对话栏" : ">> 收回对话栏"
  foldButton.setAttribute("aria-expanded", String(!isFolded))
}

document.querySelector("#reload").addEventListener("click", loadDeck)
foldButton.addEventListener("click", () => {
  document.body.classList.toggle("rail-hidden")
  renderFold()
})
renderFold()
overlayAction.addEventListener("click", startRound)
document.addEventListener("keydown", (event) => {
  if (phase === "running" || event.key !== "Enter") return
  if (event.target === entry || event.target.closest(".dsh-sidebar")) return
  startRound()
})

loadDeck()
