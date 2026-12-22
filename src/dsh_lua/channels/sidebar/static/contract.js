const kinds = new Set(["user", "draft", "thinking", "tool", "approval", "question", "settled"])

function requireText(value, message) {
  if (typeof value !== "string" || !value) throw new TypeError(message)
}

function validateQuestions(questions) {
  if (!Array.isArray(questions) || !questions.length) throw new TypeError("侧栏问题列表不能为空")
  const ids = new Set()
  for (const question of questions) {
    requireText(question?.id, "侧栏问题缺少身份")
    requireText(question.prompt, "侧栏问题缺少正文")
    if (ids.has(question.id)) throw new TypeError("侧栏问题身份重复")
    ids.add(question.id)
    if (question.options === undefined) continue
    if (!Array.isArray(question.options) || !question.options.length) throw new TypeError("侧栏选项不能为空")
    const options = new Set()
    for (const option of question.options) {
      requireText(option?.id, "侧栏选项缺少身份")
      requireText(option.label, "侧栏选项缺少文案")
      if (options.has(option.id)) throw new TypeError("侧栏选项身份重复")
      options.add(option.id)
    }
  }
}

function validateAnswers(answers, questions) {
  if (!answers || typeof answers !== "object" || Array.isArray(answers)) throw new TypeError("侧栏答案无效")
  for (const question of questions) {
    const value = answers[question.id]
    if (typeof value === "string" && value) continue
    if (Array.isArray(value) && value.length && value.every((item) => typeof item === "string" && item)) continue
    throw new TypeError("侧栏答案无效")
  }
}

function validateEvent(item) {
  requireText(item?.id, "侧栏事件缺少身份")
  requireText(item.turn_id, "侧栏事件缺少轮次身份")
  if (!kinds.has(item.kind)) throw new TypeError("侧栏事件种类无效")
  if (["user", "draft"].includes(item.kind) && typeof item.text !== "string") throw new TypeError("侧栏正文必须是文本")
  if (item.revision !== undefined && (!Number.isInteger(item.revision) || item.revision < 1)) throw new TypeError("侧栏修订必须是正整数")
  if (["question", "approval"].includes(item.kind)) requireText(item.request_id, "侧栏请求缺少身份")
  if (item.kind === "question") validateQuestions(item.questions)
  if (item.kind === "question" && item.state !== undefined && !["answered", "expired"].includes(item.state)) {
    throw new TypeError("侧栏提问状态无效")
  }
  if (item.kind === "question" && item.state === "answered") validateAnswers(item.answers, item.questions)
  if (item.kind === "approval") requireText(item.operation, "侧栏审批缺少操作内容")
  if (item.kind === "approval" && item.decision !== undefined && !["allow", "deny", "cancelled"].includes(item.decision)) {
    throw new TypeError("侧栏审批决定无效")
  }
  if (item.kind === "tool") {
    requireText(item.call_id, "侧栏工具缺少调用身份")
    if (!["tool_started", "tool_queued", "tool_result"].includes(item.phase)) throw new TypeError("侧栏工具阶段无效")
  }
}

export function validateSnapshot(snapshot) {
  if (!snapshot || !Array.isArray(snapshot.events) || typeof snapshot.running !== "boolean"
    || !(snapshot.session_id === null || typeof snapshot.session_id === "string" && snapshot.session_id)) {
    throw new TypeError("侧栏快照缺少会话、运行状态或事件列表")
  }
  for (const name of ["workspace", "permission", "branch", "error", "model", "effort"]) {
    if (snapshot[name] != null && typeof snapshot[name] !== "string") throw new TypeError(`侧栏 ${name} 必须是文本`)
  }
  if (snapshot.changes != null) {
    const { added, deleted } = snapshot.changes
    if (!Number.isInteger(added) || added < 0 || !Number.isInteger(deleted) || deleted < 0) {
      throw new TypeError("侧栏更改统计必须是非负整数")
    }
  }
  if (snapshot.max_context != null && (!Number.isInteger(snapshot.max_context) || snapshot.max_context < 1)) {
    throw new TypeError("侧栏窗口必须是正整数")
  }
  if (snapshot.usage != null && (typeof snapshot.usage !== "object" || Array.isArray(snapshot.usage))) {
    throw new TypeError("侧栏用量必须是对象")
  }
  const ids = new Set()
  for (const item of snapshot.events) {
    validateEvent(item)
    if (ids.has(item.id)) throw new TypeError("侧栏事件身份重复")
    ids.add(item.id)
  }
  if (snapshot.session_id === null && snapshot.events.length) throw new TypeError("无会话的快照不能包含历史")
}
