import { Sidebar } from "/sidebar/sidebar.js"

const sessionsEl = document.querySelector("#sessions")
const noticeEl = document.querySelector("#notice")
const chatEl = document.querySelector("#chat")
let sessionId = null
let generation = 0
let timer = null

function headers(extra = {}) {
  return { "X-Dsh-Lua-Web": "1", ...extra }
}

async function json(path, options = {}) {
  const response = await fetch(path, { ...options, headers: headers(options.headers) })
  const payload = await response.json()
  if (!response.ok) throw new Error(payload.code || "请求失败")
  return payload
}

function showError(error) {
  noticeEl.hidden = false
  noticeEl.textContent = error.message || String(error)
}

function clearError() {
  noticeEl.hidden = true
  noticeEl.textContent = ""
}

async function encode(blob) {
  const bytes = new Uint8Array(await blob.arrayBuffer())
  let binary = ""
  for (const byte of bytes) binary += String.fromCharCode(byte)
  return btoa(binary)
}

function paintSessions(items) {
  sessionsEl.replaceChildren()
  for (const item of items) {
    const li = document.createElement("li")
    const button = document.createElement("button")
    button.type = "button"
    button.setAttribute("aria-current", item.session_id === sessionId ? "true" : "false")
    const title = document.createElement("span")
    title.className = "title"
    title.textContent = item.title || item.session_id.slice(0, 8)
    const ident = document.createElement("span")
    ident.className = "id"
    ident.textContent = item.session_id.slice(0, 8)
    button.append(title, ident)
    button.addEventListener("click", () => selectSession(item.session_id).catch(showError))
    li.append(button)
    sessionsEl.append(li)
  }
}

async function refreshSessions() {
  const payload = await json("/api/sessions")
  paintSessions(payload.sessions || [])
}

async function refreshFeed() {
  const mark = generation
  const feed = await json("/api/feed")
  if (mark !== generation) return
  sessionId = feed.session_id
  view.update(feed)
  await refreshSessions()
}

async function post(path, body) {
  try {
    const payload = await json(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
    if (payload.accepted === false || payload.stopped === false) {
      return { ok: false, message: "请求已失效，请刷新后重试" }
    }
    await refreshFeed()
    return { ok: true }
  } catch (error) {
    return { ok: false, message: error.message }
  }
}

async function selectSession(nextId) {
  generation += 1
  clearError()
  await json("/api/select", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: nextId }),
  })
  await refreshFeed()
}

const view = Sidebar.mount(chatEl, {
  onSay: async (text, images) => post("/api/say", {
    text, session_id: sessionId, images: await Promise.all(images.map(encode)),
  }),
  onDecide: (requestId, decision) => post("/api/decide", { request_id: requestId, decision }),
  onAnswer: (requestId, answers) => post("/api/answer", { request_id: requestId, answers }),
  onStop: () => post("/api/stop", {}),
  onCommit: () => post("/api/commit", {}),
})

document.querySelector("#new-session").addEventListener("click", () => {
  generation += 1
  post("/api/new", {}).then((result) => {
    if (!result.ok) showError(new Error(result.message))
  })
})

async function poll() {
  try {
    await refreshFeed()
    clearError()
  } catch (error) {
    showError(error)
  }
  timer = setTimeout(poll, 400)
}

poll()
