import { Sidebar } from "/sidebar/sidebar.js"
import { captureRegion } from "./capture.js"

// 此模块只适配示例 HTTP，组件不需要知道端点和轮询
export function mountHost(container, { interval = 400, request = fetch } = {}) {
  let state = "active"
  let sessionId = null
  let generation = 0
  let timer = null
  const requests = new Set()
  let refreshQueue = Promise.resolve()

  async function json(path, options = {}) {
    const controller = new AbortController()
    requests.add(controller)
    try {
      const response = await request(path, { ...options, signal: controller.signal })
      const payload = await response.json()
      if (!response.ok) throw new Error(payload.code === "session_busy" ? "上一句还没说完" : "连接失败，请重试")
      return payload
    } finally {
      requests.delete(controller)
    }
  }

  function refresh() {
    const mark = generation
    const next = refreshQueue.then(async () => {
      if (state !== "active" || mark !== generation) return
      const feed = await json("/api/feed")
      if (state !== "active" || mark !== generation) return
      sessionId = feed.session_id
      container.removeAttribute("aria-label")
      view.update(feed)
    })
    refreshQueue = next.catch(() => {})
    return next
  }

  async function post(path, body) {
    if (state !== "active") return { ok: false, message: "对话已关闭" }
    try {
      const payload = await json(path, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      })
      if (payload.accepted === false || payload.stopped === false) return { ok: false, message: "请求已失效，请刷新后重试" }
      // 动作回执与读取失败是两件事，不能因为刷新失败重复提交
      if (state === "active") refresh().catch(() => {})
      return { ok: true }
    } catch (error) {
      return { ok: false, message: error.message }
    }
  }

  async function encode(blob) {
    const bytes = new Uint8Array(await blob.arrayBuffer())
    let binary = ""
    for (const byte of bytes) binary += String.fromCharCode(byte)
    return btoa(binary)
  }

  const view = Sidebar.mount(container, {
    onSay: async (text, images) => post("/api/say", {
      text, session_id: sessionId, images: await Promise.all(images.map(encode)),
    }),
    onNewSession: async () => {
      generation += 1
      const result = await post("/api/new", {})
      return result
    },
    onDecide: (requestId, decision) => post("/api/decide", { request_id: requestId, decision }),
    onAnswer: (requestId, answers) => post("/api/answer", { request_id: requestId, answers }),
    onStop: () => post("/api/stop", {}),
    onCapture: captureRegion,
  })

  async function poll() {
    if (state !== "active") return
    try { await refresh() } catch {
      // 不伪造 idle 快照覆盖当前运行；下一次成功读取恢复真实状态
      if (state === "active") container.setAttribute("aria-label", "暂时无法连接")
    } finally {
      if (state === "active") timer = setTimeout(poll, interval)
    }
  }
  poll()

  return {
    unmount() {
      if (state !== "active") return
      state = "closed"
      generation += 1
      clearTimeout(timer)
      for (const controller of requests) controller.abort()
      view.unmount()
    },
  }
}

const container = document.querySelector("#sidebar")
if (container) {
  const host = mountHost(container)
  window.addEventListener("pagehide", () => host.unmount(), { once: true })
}
