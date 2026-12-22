import { renderMarkdown } from "./markdown.js"
import { toolLine } from "./tools.js"
import { validateSnapshot } from "./contract.js"

function paintMarkdown(node, text, streaming) {
  node.classList.add("markdown")
  node.innerHTML = renderMarkdown(text || "", streaming)
}

const mounts = new WeakMap()
const BRANCH_ICON = `<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><circle cx="7" cy="5" r="2" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="7" cy="19" r="2" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="17" cy="8" r="2" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M7 7v10M7 12.2c2.4-.3 4.6-1.6 6.4-3.1 1-.8 2.2-1.3 3.6-1.1" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>`
const RING_ICON = `<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><circle class="ring-track" cx="8" cy="8" r="6" pathLength="100"/><circle class="ring-fill" cx="8" cy="8" r="6" pathLength="100"/></svg>`

function formatTokens(value) {
  const unit = value >= 1000000 ? 1000000 : value >= 1000 ? 1000 : 0
  if (!unit) return String(value)
  const scaled = Math.round(value / unit * 10) / 10
  const text = Number.isInteger(scaled) ? String(scaled) : scaled.toFixed(1)
  return `${text}${unit === 1000000 ? "m" : "k"}`
}

function roundedPercentUnits(cacheReadTokens, denominator, decimalPlaces) {
  const unitsPerPercent = decimalPlaces === 0 ? 1 : 10
  const scale = unitsPerPercent * 100
  const doubledScale = scale * 2
  const denominatorQuotient = Math.floor(denominator / doubledScale)
  const denominatorRemainder = denominator % doubledScale
  let lower = 0
  let upper = scale
  while (lower < upper) {
    const candidate = Math.floor((lower + upper + 1) / 2)
    const factor = candidate * 2 - 1
    const threshold = factor * denominatorQuotient
      + Math.ceil(factor * denominatorRemainder / doubledScale)
    if (cacheReadTokens >= threshold) lower = candidate
    else upper = candidate - 1
  }
  return lower
}

function displayPercentUnits(units, decimalPlaces) {
  if (decimalPlaces === 0) return String(units)
  const whole = Math.floor(units / 10)
  const tenths = units % 10
  return tenths === 0 ? String(whole) : `${whole}.${tenths}`
}

function formatCacheHitPercent(cacheReadTokens, promptTokens, decimalPlaces = 1) {
  if (promptTokens === 0) return null
  const missedInputTokens = promptTokens - cacheReadTokens
  if (missedInputTokens === 0) return "100"
  const roundedUnits = roundedPercentUnits(cacheReadTokens, promptTokens, decimalPlaces)
  const fullHitUnits = decimalPlaces === 0 ? 100 : 1000
  if (roundedUnits < fullHitUnits) return displayPercentUnits(roundedUnits, decimalPlaces)
  let distinguishingPlaces = 1
  let scaledDoubleGap = missedInputTokens * 200
  const denominatorTens = Math.floor(promptTokens / 10)
  while (scaledDoubleGap <= denominatorTens) {
    scaledDoubleGap *= 10
    distinguishingPlaces += 1
  }
  const denominatorOnes = promptTokens % 10
  let roundedLoss = 5
  for (let loss = 1; loss < 5; loss += 1) {
    const factor = loss * 2 + 1
    const threshold = factor * denominatorTens + Math.floor(factor * denominatorOnes / 10)
    if (scaledDoubleGap <= threshold) {
      roundedLoss = loss
      break
    }
  }
  return `99.${"9".repeat(distinguishingPlaces - 1)}${10 - roundedLoss}`
}

function contextTipText(snapshot) {
  const fill = contextFill(snapshot)
  if (fill) {
    const lines = [
      `已使用 ${fill.percent}% 上下文${fill.over ? " · 超限" : ""}`,
      `${formatTokens(fill.used)} / ${formatTokens(fill.maximum)} token`,
    ]
    const usage = shownUsage(snapshot.usage)
    if (usage && Object.prototype.hasOwnProperty.call(usage, "cache_read_input_tokens")) {
      const hit = formatCacheHitPercent(usage.cache_read_input_tokens, usage.input_tokens, 1)
      if (hit !== null) lines.push(`缓存命中 ${hit}%`)
    }
    return lines.join("\n")
  }
  if (Number.isInteger(snapshot.max_context) && snapshot.max_context > 0) {
    return `窗口 ${formatTokens(snapshot.max_context)}`
  }
  return "未声明窗口"
}

function effortLabel(value) {
  if (typeof value !== "string" || !value.trim()) return ""
  const text = value.trim().toLowerCase().replace(/[_-]+/g, " ")
  return text === "extra high" || text === "xhigh" ? "xhigh" : value.trim()
}

function shownUsage(usage) {
  if (!usage || usage.input_includes_cache !== true) return null
  const fields = ["input_tokens", "output_tokens", "total_tokens"]
  if (fields.some((key) => !Number.isInteger(usage[key]) || usage[key] < 0)) return null
  if (usage.total_tokens < Math.max(usage.input_tokens, usage.output_tokens)) return null
  const cached = usage.cache_read_input_tokens ?? 0
  if (!Number.isInteger(cached) || cached < 0 || cached > usage.input_tokens) return null
  return usage
}

function contextFill(snapshot) {
  const maximum = snapshot.max_context
  const usage = shownUsage(snapshot.usage)
  if (!Number.isInteger(maximum) || maximum < 1 || !usage) return null
  const used = usage.input_tokens
  return { used, maximum, percent: Math.min(Math.round(used * 100 / maximum), 100), over: used > maximum }
}

function mountId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = [...bytes].map((byte) => byte.toString(16).padStart(2, "0")).join("")
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

function labelFold(section) {
  const fold = section.querySelector(".turn-fold")
  const steps = section.dataset.steps || "0"
  fold.textContent = section.classList.contains("collapsed") ? `展开这一轮 · ${steps}` : `收起这一轮 · ${steps}`
}

export const Sidebar = {
  mount(container, actions = {}) {
    if (!(container instanceof HTMLElement) || mounts.has(container)) throw new TypeError("侧栏容器无效或已挂载")
    for (const name of ["onSay", "onStop", "onNewSession", "onAnswer", "onDecide", "onCapture", "onCommit"]) {
      if (actions[name] !== undefined && typeof actions[name] !== "function") throw new TypeError(`侧栏动作 ${name} 必须是函数`)
    }
    const lifetime = new AbortController()
    const instance = mountId()
    const hadClass = container.classList.contains("dsh-sidebar")
    let isMounted = true
    let generation = 0
    let sessionId
    let pending = null
    container.classList.add("dsh-sidebar")
    container.replaceChildren()
    const header = document.createElement("header")
    const brand = document.createElement("div")
    brand.className = "brand"
    const title = document.createElement("strong")
    title.textContent = "对话"
    const workspace = document.createElement("span")
    workspace.className = "path"
    brand.append(title, workspace)
    const status = document.createElement("span")
    status.className = "status"
    status.textContent = "连接中"
    header.append(brand, status)
    const log = document.createElement("div")
    log.className = "log"
    const dock = document.createElement("footer")
    dock.className = "dock"
    const tools = document.createElement("div")
    tools.className = "tools"
    const shoot = document.createElement("button")
    shoot.type = "button"
    shoot.className = "tool"
    shoot.title = "截图"
    shoot.innerHTML = `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><circle cx="6" cy="7" r="2.2" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="6" cy="17" r="2.2" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M8 8.2 19 18M8 15.8 19 6" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>`
    const fresh = document.createElement("button")
    fresh.type = "button"
    fresh.className = "tool"
    fresh.textContent = "新会话"
    const commit = document.createElement("button")
    commit.type = "button"
    commit.className = "tool"
    commit.hidden = true
    const commitMark = document.createElement("span")
    commitMark.className = "icon"
    commitMark.innerHTML = BRANCH_ICON
    const commitText = document.createElement("span")
    commitText.textContent = "提交"
    commit.append(commitMark, commitText)
    const facts = document.createElement("span")
    facts.className = "facts"
    const model = document.createElement("span")
    model.className = "fact model empty"
    model.hidden = true
    const modelName = document.createElement("span")
    modelName.className = "model-name"
    const modelEffort = document.createElement("span")
    modelEffort.className = "model-effort"
    const modelRing = document.createElement("span")
    modelRing.className = "icon ring"
    modelRing.innerHTML = RING_ICON
    const ringFill = modelRing.querySelector(".ring-fill")
    model.append(modelName, modelEffort, modelRing)
    const changes = document.createElement("span")
    changes.className = "fact changes"
    changes.hidden = true
    const changesLabel = document.createElement("span")
    changesLabel.textContent = "更改"
    const plus = document.createElement("span")
    plus.className = "plus"
    const minus = document.createElement("span")
    minus.className = "minus"
    changes.append(changesLabel, plus, minus)
    const permission = document.createElement("span")
    permission.className = "fact"
    const permissionMark = document.createElement("span")
    permissionMark.className = "icon"
    permissionMark.innerHTML = `<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="M12 3.2 19 6.1v5.4c0 4.1-2.7 7-7 8.8-4.3-1.8-7-4.7-7-8.8V6.1L12 3.2z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/><circle cx="12" cy="10.4" r="1.6" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M12 12v3.1" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>`
    const permissionText = document.createElement("span")
    permission.append(permissionMark, permissionText)
    const branch = document.createElement("span")
    branch.className = "fact"
    const branchMark = document.createElement("span")
    branchMark.className = "icon"
    branchMark.innerHTML = BRANCH_ICON
    const branchText = document.createElement("span")
    branch.append(branchMark, branchText)
    facts.append(model, changes, permission, branch)
    const commitTip = document.createElement("div")
    commitTip.className = "commit-tip"
    commitTip.hidden = true
    commitTip.setAttribute("role", "status")
    commitTip.textContent = "无任何修改可提交"
    const contextTip = document.createElement("div")
    contextTip.className = "context-tip"
    contextTip.hidden = true
    contextTip.setAttribute("role", "tooltip")
    tools.append(commitTip, contextTip, shoot, fresh, commit, facts)
    const shots = document.createElement("div")
    shots.className = "shots"
    const composer = document.createElement("form")
    composer.className = "composer"
    const editor = document.createElement("div")
    editor.className = "editor"
    const input = document.createElement("textarea")
    input.placeholder = "说一句，回车发送"
    const action = document.createElement("button")
    action.type = "button"
    action.textContent = "发送"
    editor.append(shots, input)
    composer.append(editor, action)
    dock.append(tools, composer)
    container.append(header, log, dock)

    const seen = new Map()
    const turns = new Map()
    const toolRows = new Map()
    const objectUrls = new Set()
    const captureControllers = new Set()

    function listen(node, name, handler) {
      node.addEventListener(name, handler, { signal: lifetime.signal })
    }

    async function invoke(name, args, message) {
      const mark = generation
      try {
        const result = await actions[name](...args)
        if (!isMounted || mark !== generation) return null
        return result && typeof result.ok === "boolean" ? result : { ok: false, message }
      } catch {
        return isMounted && mark === generation ? { ok: false, message } : null
      }
    }
    let thinking = null
    let turn = null
    let running = false
    let staged = []
    const images = []

    function settleCard(card, nodes) {
      card.classList.add("settled")
      card.replaceChildren(...nodes)
    }

    function sealTurn() {
      if (!turn) return
      if (turn.raw) {
        paintMarkdown(turn.answer, turn.raw, false)
        turn.answer.hidden = false
      }
      const pending = turn.section.querySelector(".card:not(.settled)")
      if (!pending && Number(turn.section.dataset.steps) > 0) {
        turn.section.classList.add("collapsed")
        turn.fold.hidden = false
        labelFold(turn.section)
      }
      turn = null
    }

    function beginTurn(text, turnId) {
      sealTurn()
      const section = document.createElement("section")
      section.className = "turn"
      section.dataset.steps = "0"
      const user = document.createElement("div")
      user.className = "bubble user"
      user.textContent = text
      user.hidden = !text
      for (const url of staged) {
        const img = document.createElement("img")
        img.src = url
        img.alt = "截图"
        user.append(img)
        user.hidden = false
      }
      staged = []
      const fold = document.createElement("button")
      fold.type = "button"
      fold.className = "turn-fold"
      fold.hidden = true
      listen(fold, "click", () => {
        section.classList.toggle("collapsed")
        labelFold(section)
      })
      const process = document.createElement("div")
      process.className = "turn-process"
      const answer = document.createElement("div")
      answer.className = "bubble markdown turn-answer"
      answer.hidden = true
      section.append(user, fold, process, answer)
      log.append(section)
      turn = { section, fold, process, answer, raw: "", turnId }
      turns.set(turnId, turn)
      log.scrollTop = log.scrollHeight
    }

    function ensureTurn(turnId) {
      if (turn && turn.turnId === turnId) return turn
      const existing = turns.get(turnId)
      if (existing) return existing
      beginTurn("", turnId)
      return turn
    }

    function closeThinking() {
      if (!thinking) return
      const seconds = Math.max(1, Math.round((Date.now() - Number(thinking.dataset.started)) / 1000))
      thinking.textContent = `思考了 ${seconds}秒`
      thinking = null
    }

    function noteThinking(item) {
      if (thinking) return
      const current = ensureTurn(item.turn_id)
      thinking = document.createElement("div")
      thinking.className = "process"
      thinking.dataset.started = String(Date.now())
      thinking.textContent = "思考中"
      current.process.append(thinking)
    }

    function noteTool(item) {
      if (item.name === "ask_user") return
      closeThinking()
      const key = JSON.stringify([item.session_id, item.turn_id, item.call_id])
      const current = ensureTurn(item.turn_id)
      let row = toolRows.get(key)
      if (!row) {
        row = document.createElement("div")
        row.className = "process"
        current.process.append(row)
        toolRows.set(key, row)
        current.section.dataset.steps = String(Number(current.section.dataset.steps) + 1)
        current.fold.hidden = false
        labelFold(current.section)
      }
      row.textContent = toolLine(item)
    }

    function placeCard(card, item) {
      const current = ensureTurn(item.turn_id)
      current.process.append(card)
      current.section.dataset.steps = String(Number(current.section.dataset.steps) + 1)
      current.fold.hidden = false
      labelFold(current.section)
    }

    function optionLabel(question, value) {
      const option = (question.options || []).find((item) => item.id === value)
      return option ? option.label : value
    }

    function answerText(question, value) {
      if (Array.isArray(value)) return value.map((id) => optionLabel(question, id)).join("、")
      return optionLabel(question, value)
    }

    function settleQuestion(card, item, answers) {
      const nodes = []
      for (const question of item.questions || []) {
        const prompt = document.createElement("div")
        prompt.textContent = question.prompt
        const answer = document.createElement("div")
        answer.className = "answer"
        answer.textContent = answerText(question, answers[question.id])
        nodes.push(prompt, answer)
      }
      settleCard(card, nodes)
    }

    function settleApproval(card, operation, decision) {
      const prompt = document.createElement("div")
      prompt.textContent = operation
      const answer = document.createElement("div")
      answer.className = "answer"
      answer.textContent = decision
      settleCard(card, [prompt, answer])
    }

    function questionBlock(item, question) {
      const block = document.createElement("div")
      const prompt = document.createElement("div")
      prompt.textContent = question.prompt
      block.append(prompt)
      for (const option of question.options || []) {
        const label = document.createElement("label")
        const choice = document.createElement("input")
        choice.type = question.multiple ? "checkbox" : "radio"
        choice.name = `${instance}:${item.id}:${question.id}`
        choice.dataset.question = question.id
        choice.value = option.id
        label.append(choice, document.createTextNode(" " + option.label))
        block.append(label)
      }
      const field = document.createElement("input")
      field.type = "text"
      if (question.options) {
        field.placeholder = "自定义回复"
        field.dataset.custom = question.id
      } else field.dataset.question = question.id
      block.append(field)
      return block
    }

    function renderSettledQuestion(item) {
      const card = document.createElement("div")
      card.className = "card"
      card.dataset.kind = "question"
      card.dataset.request = item.request_id
      if (item.state === "answered") settleQuestion(card, item, item.answers)
      else settleQuestion(card, item, Object.fromEntries((item.questions || []).map((question) => [question.id, "未回答"])))
      placeCard(card, item)
    }

    function renderQuestion(item) {
      if (item.state === "answered" || item.state === "expired") return renderSettledQuestion(item)
      const card = document.createElement("div")
      card.className = "card"
      card.dataset.kind = "question"
      card.dataset.request = item.request_id
      for (const question of item.questions) card.append(questionBlock(item, question))
      const row = document.createElement("div")
      row.className = "row"
      const button = document.createElement("button")
      button.type = "button"
      button.textContent = "回答"
      button.disabled = !actions.onAnswer
      listen(button, "click", () => submitAnswers(item, card, row))
      row.append(button)
      card.append(row)
      placeCard(card, item)
    }

    async function submitAnswers(item, card, row) {
      const answers = Object.create(null)
      for (const question of item.questions || []) {
        const custom = card.querySelector(`[data-custom="${CSS.escape(question.id)}"]`)
        const written = custom ? custom.value.trim() : ""
        if (written) {
          answers[question.id] = written
        } else if (question.multiple) {
          answers[question.id] = [...card.querySelectorAll(`input[data-question="${CSS.escape(question.id)}"]:checked`)].map((node) => node.value)
          if (!answers[question.id].length) return
        } else if (question.options) {
          const picked = card.querySelector(`input[data-question="${CSS.escape(question.id)}"]:checked`)
          if (!picked) return
          answers[question.id] = picked.value
        } else {
          const text = card.querySelector(`input[data-question="${CSS.escape(question.id)}"]`).value.trim()
          if (!text) return
          answers[question.id] = text
        }
      }
      await submitCard("onAnswer", [item.request_id, answers], row, (card) => settleQuestion(card, item, answers), "回答失败，请重试")
    }

    async function submitCard(name, args, row, settle, failure) {
      if (row.dataset.pending === "true") return
      row.dataset.pending = "true"
      const buttons = [...row.querySelectorAll("button")]
      buttons.forEach((button) => { button.disabled = true })
      const result = await invoke(name, args, failure)
      if (!result) return
      row.dataset.pending = "false"
      if (result.ok) settle(row.parentElement)
      else {
        buttons.forEach((button) => { button.disabled = false })
        let message = row.querySelector(".action-error")
        if (!message) { message = document.createElement("span"); message.className = "action-error"; row.append(message) }
        message.textContent = result.message || failure
      }
    }

    function renderApproval(item) {
      const card = document.createElement("div")
      card.className = "card"
      card.dataset.kind = "approval"
      card.dataset.request = item.request_id
      const operation = item.operation || "请求执行操作"
      if (item.decision) {
        const label = { allow: "已允许", deny: "已拒绝", cancelled: "已取消" }[item.decision]
        settleApproval(card, operation, label)
        placeCard(card, item)
        return
      }
      const line = document.createElement("div")
      line.textContent = operation
      card.append(line)
      const row = document.createElement("div")
      row.className = "row"
      for (const [decision, label] of [["allow", "允许"], ["deny", "拒绝"]]) {
        const button = document.createElement("button")
        button.type = "button"
        button.textContent = label
        button.disabled = !actions.onDecide
        listen(button, "click", () => submitCard(
          "onDecide", [item.request_id, decision], row,
          (card) => settleApproval(card, item.operation || "请求执行操作", decision === "allow" ? "已允许" : "已拒绝"),
          "未能提交，请重试",
        ))
        row.append(button)
      }
      card.append(row)
      placeCard(card, item)
    }

    function render(item) {
      const previous = seen.get(item.id)
      if (previous && item.kind === "question" && item.state) {
        const card = log.querySelector(`.card[data-request="${CSS.escape(item.request_id)}"]`)
        if (card && !card.classList.contains("settled")) {
          if (item.state === "answered") settleQuestion(card, item, item.answers)
          else settleQuestion(card, item, Object.fromEntries((item.questions || []).map((question) => [question.id, "未回答"])))
        }
        seen.set(item.id, { text: item.text, revision: item.revision })
        return
      }
      if (previous && item.kind === "approval" && item.decision) {
        const card = log.querySelector(`.card[data-request="${CSS.escape(item.request_id)}"]`)
        if (card && !card.classList.contains("settled")) {
          const label = { allow: "已允许", deny: "已拒绝", cancelled: "已取消" }[item.decision]
          settleApproval(card, item.operation || "请求执行操作", label)
        }
        seen.set(item.id, { text: item.text, revision: item.revision })
        return
      }
      if (previous && item.kind !== "draft") return
      if (previous && item.revision !== undefined && previous.revision >= item.revision) return
      if (previous && previous.text === item.text
        && (item.revision !== undefined || turns.get(item.turn_id)?.raw === item.text)) {
        seen.set(item.id, { text: item.text, revision: item.revision })
        return
      }
      seen.set(item.id, { text: item.text, revision: item.revision })
      if (item.kind === "user") {
        closeThinking()
        beginTurn(item.text, item.turn_id)
      }
      if (item.kind === "thinking") noteThinking(item)
      if (item.kind === "draft") {
        closeThinking()
        const current = ensureTurn(item.turn_id)
        current.raw = item.text
        paintMarkdown(current.answer, current.raw, running)
        current.answer.hidden = false
      }
      if (item.kind === "tool") noteTool(item)
      if (item.kind === "question") {
        closeThinking()
        renderQuestion(item)
      }
      if (item.kind === "approval") {
        closeThinking()
        renderApproval(item)
      }
      if (item.kind === "settled") {
        closeThinking()
        sealTurn()
        if (item.state === "failed" && typeof item.code === "string" && item.code) note(item.code)
      }
    }

    function paintShots() {
      shots.replaceChildren()
      for (const item of images) {
        const img = document.createElement("img")
        img.src = item.url
        img.alt = "截图"
        shots.append(img)
      }
    }

    function addImage(blob) {
      if (images.length >= 8) {
        note("最多八张图片")
        return false
      }
      if (!(blob instanceof Blob) || !["image/png", "image/jpeg"].includes(blob.type)
        || blob.size > 5 * 1024 * 1024 || !blob.size) {
        note("图片格式或大小无效")
        return false
      }
      const url = URL.createObjectURL(blob)
      objectUrls.add(url)
      images.push({ url, blob })
      paintShots()
      return true
    }

    function pasteImages(event) {
      const transfer = event.clipboardData
      if (!transfer) return
      const files = []
      for (const item of transfer.items) {
        if (item.kind !== "file") continue
        const file = item.getAsFile()
        if (file) files.push(file)
      }
      if (!files.length) return
      event.preventDefault()
      for (const file of files) addImage(file)
    }

    let commitTipTimer = 0
    let lastSnapshot = { max_context: null, usage: null }
    let contextTipOpen = false
    function hideCommitTip() {
      commitTip.hidden = true
      window.clearTimeout(commitTipTimer)
    }
    function placeTip(tip, anchor) {
      const toolsBox = tools.getBoundingClientRect()
      const anchorBox = anchor.getBoundingClientRect()
      const center = anchorBox.left - toolsBox.left + anchorBox.width / 2
      const left = Math.max(0, Math.min(center - tip.offsetWidth / 2, tools.clientWidth - tip.offsetWidth))
      tip.style.left = `${left}px`
      tip.style.setProperty("--tip-arrow", `${center - left}px`)
    }
    function showCommitTip() {
      commitTip.hidden = false
      const room = tools.clientWidth - commitTip.offsetWidth
      const left = Math.max(0, Math.min(commit.offsetLeft, room))
      commitTip.style.left = `${left}px`
      commitTip.style.setProperty("--tip-arrow", `${commit.offsetLeft + commit.offsetWidth / 2 - left}px`)
      window.clearTimeout(commitTipTimer)
      commitTipTimer = window.setTimeout(hideCommitTip, 2600)
    }
    function hideContextTip() {
      contextTipOpen = false
      contextTip.hidden = true
    }
    function showContextTip() {
      if (model.hidden) return hideContextTip()
      contextTipOpen = true
      contextTip.hidden = false
      contextTip.textContent = contextTipText(lastSnapshot)
      placeTip(contextTip, modelRing)
    }
    function note(text) {
      const line = document.createElement("div")
      line.className = "tool"
      line.textContent = text
      log.append(line)
    }

    async function capture() {
      if (images.length >= 8 || pending === "capture") return
      pending = "capture"
      paintAction()
      const controller = new AbortController()
      captureControllers.add(controller)
      const mark = generation
      try {
        const blob = await actions.onCapture(controller.signal)
        if (!isMounted || mark !== generation || !blob) return
        if (!(blob instanceof Blob) || !["image/png", "image/jpeg", "image/webp", "image/gif"].includes(blob.type)
          || blob.size > 10 * 1024 * 1024 || !blob.size) throw new TypeError("图片格式或大小无效")
        const url = URL.createObjectURL(blob)
        objectUrls.add(url)
        images.push({ url, blob })
        paintShots()
      } catch {
        if (isMounted && mark === generation) note("未能获取图片，请重试")
      } finally {
        captureControllers.delete(controller)
        if (isMounted && mark === generation) { pending = null; paintAction() }
      }
    }

    function resetView() {
      sealTurn()
      log.replaceChildren()
      seen.clear()
      toolRows.clear()
      turns.clear()
      thinking = null
      turn = null
      staged = []
      images.length = 0
      for (const url of objectUrls) URL.revokeObjectURL(url)
      objectUrls.clear()
      for (const controller of captureControllers) controller.abort()
      captureControllers.clear()
      input.value = ""
      pending = null
      paintShots()
    }

    function paintAction() {
      action.textContent = running ? "停止" : "发送"
      action.disabled = pending !== null || !(running ? actions.onStop : actions.onSay)
      input.disabled = pending === "send" || !actions.onSay
      fresh.hidden = !actions.onNewSession
      fresh.disabled = running || pending !== null
      shoot.hidden = !actions.onCapture || !actions.onSay
      shoot.disabled = pending !== null || images.length >= 8
      commit.disabled = running || pending !== null
    }

    function update(snapshot) {
      if (!isMounted) return
      validateSnapshot(snapshot)
      if (sessionId !== snapshot.session_id) {
        // 空会话取得正式身份并不切换正在提交的输入与附件
        if (sessionId !== null) {
          generation += 1
          resetView()
        }
        sessionId = snapshot.session_id
      }
      running = snapshot.running
      paintAction()
      status.textContent = snapshot.error ? "连接异常" : (running ? "回复中" : "就绪")
      workspace.textContent = snapshot.workspace || ""
      workspace.title = workspace.textContent
      const permissionLabel = { "workspace-write": "可写", "read-only": "只读", "danger-full-access": "完全访问" }[snapshot.permission] || snapshot.permission || ""
      permissionText.textContent = permissionLabel
      permission.hidden = !permissionLabel
      branchText.textContent = snapshot.branch || ""
      branch.hidden = !snapshot.branch
      const modelLabel = snapshot.model || ""
      model.hidden = !modelLabel
      modelName.textContent = modelLabel
      const effort = effortLabel(snapshot.effort)
      modelEffort.textContent = effort
      modelEffort.hidden = !effort
      const fill = contextFill(snapshot)
      model.classList.toggle("empty", !fill)
      model.classList.toggle("over", Boolean(fill?.over))
      ringFill.style.strokeDasharray = fill ? `${fill.percent} 100` : "0 100"
      lastSnapshot = snapshot
      if (model.hidden) hideContextTip()
      else if (contextTipOpen) showContextTip()
      const diff = snapshot.changes
      changes.hidden = !diff
      commit.hidden = !actions.onCommit || !diff
      if (diff) {
        plus.textContent = `+${diff.added}`
        minus.textContent = `-${diff.deleted}`
      }
      for (const item of snapshot.events) render(item)
      if (!running) { closeThinking(); sealTurn() }
    }

    listen(action, "click", async () => {
      if (pending !== null) return
      if (running) {
        pending = "stop"
        paintAction()
        const result = await invoke("onStop", [], "未能停止，请重试")
        if (!result) return
        if (!result.ok) note(result.message || "未能停止，请重试")
        pending = null
        paintAction()
        return
      }
      const text = input.value.trim() || (images.length ? "请看图片" : "")
      if (!text || !actions.onSay) return
      pending = "send"
      paintAction()
      const attached = [...images]
      // 宿主可能在动作返回前同步推送新事件
      staged = attached.map((item) => item.url)
      const result = await invoke("onSay", [text, attached.map((item) => item.blob)], "未能发送，请重试")
      if (!result) return
      pending = null
      if (result.ok) {
        input.value = ""
        images.splice(0, attached.length)
        paintShots()
      } else {
        staged = []
        note(result.message || "未能发送，请重试")
      }
      paintAction()
    })
    listen(modelRing, "mouseenter", showContextTip)
    listen(modelRing, "mouseleave", hideContextTip)
    listen(shoot, "click", capture)
    listen(commit, "click", async () => {
      if (running || pending !== null || !actions.onCommit) return
      pending = "commit"
      paintAction()
      const result = await invoke("onCommit", [], "未能提交，请重试")
      if (!result) return
      pending = null
      if (!result.ok && result.message === "nothing_to_commit") showCommitTip()
      else if (!result.ok) note(result.message || "未能提交，请重试")
      else hideCommitTip()
      paintAction()
    })
    listen(fresh, "click", async () => {
      if (running || pending !== null || !actions.onNewSession) return
      pending = "new"
      paintAction()
      const result = await invoke("onNewSession", [], "未能新建会话，请重试")
      if (!result) return
      pending = null
      if (!result.ok) note(result.message || "未能新建会话，请重试")
      paintAction()
    })
    listen(input, "keydown", (event) => {
      if (event.key !== "Enter" || event.shiftKey || event.isComposing) return
      event.preventDefault()
      if (!running && pending === null) action.click()
    })
    listen(input, "paste", pasteImages)
    listen(composer, "submit", (event) => { event.preventDefault() })

    paintAction()
    const view = {
      update,
      unmount() {
        if (!isMounted) return
        isMounted = false
        generation += 1
        lifetime.abort()
        resetView()
        container.replaceChildren()
        if (!hadClass) container.classList.remove("dsh-sidebar")
        mounts.delete(container)
      },
    }
    mounts.set(container, view)
    return view
  },
}
