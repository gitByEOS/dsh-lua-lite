const VERBS = {
  read_file: ["正在读取", "已读取"],
  read_skill: ["正在读取", "已读取"],
  read_image: ["正在读取图片", "已读取图片"],
  create_file: ["正在创建", "已创建"],
  edit_file: ["正在编辑", "已编辑"],
  grep: ["正在检索", "已检索"],
  glob: ["正在检索", "已检索"],
  bash: ["正在运行", "已运行"],
  job_output: ["正在查看", "已查看"],
  job_list: ["正在查看", "已查看"],
  job_kill: ["正在停止", "已停止"],
}

const FILES = new Set(["read_file", "read_skill", "read_image", "create_file", "edit_file", "grep", "glob"])

const CD_PREFIX = /^(?:builtin\s+)?cd\s+(?:--\s+)?(?:'[^']*'|"[^"]*"|\S+)\s*(?:&&|;)\s*/

function bashDetail(text) {
  let line = text.split("\n")[0].replace(/\s+/g, " ").trim()
  while (CD_PREFIX.test(line)) {
    const rest = line.replace(CD_PREFIX, "")
    if (!rest || rest === line) break
    line = rest
  }
  return line.slice(0, 80)
}

function detail(item) {
  const text = (item.display || "").trim()
  if (!text) return ""
  if (item.name === "bash") return bashDetail(text)
  if (FILES.has(item.name)) return text.split("/").pop()
  return text.split("\n")[0].slice(0, 60)
}

function stat(item) {
  if (item.phase !== "tool_result") return ""
  const added = Number(item.added) || 0
  const removed = Number(item.removed) || 0
  if (added && removed) return `+${added} -${removed}`
  if (added) return `+${added}`
  if (removed) return `-${removed}`
  return ""
}

function toolLine(item) {
  const pair = VERBS[item.name] || ["正在处理", "已处理"]
  const verb = item.phase === "tool_result" ? pair[1] : pair[0]
  return [verb, detail(item), stat(item)].filter(Boolean).join(" ")
}

export { toolLine }
