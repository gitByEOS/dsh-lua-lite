function escapeText(text) {
  return text.replace(/[&<>"]/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[char]))
}

function inline(text, streaming) {
  let html = ""
  let index = 0
  while (index < text.length) {
    if (text.startsWith("**", index)) {
      const end = text.indexOf("**", index + 2)
      if (end > index + 2) {
        html += `<strong>${inline(text.slice(index + 2, end), streaming)}</strong>`
        index = end + 2
        continue
      }
    }
    if (text[index] === "`") {
      const end = text.indexOf("`", index + 1)
      if (end > index) {
        html += `<code>${escapeText(text.slice(index + 1, end))}</code>`
        index = end + 1
        continue
      }
    }
    if (text[index] === "*" && text[index + 1] !== "*") {
      const end = text.indexOf("*", index + 1)
      if (end > index + 1) {
        html += `<em>${inline(text.slice(index + 1, end), streaming)}</em>`
        index = end + 1
        continue
      }
    }
    if (text[index] === "[") {
      const labelEnd = text.indexOf("]", index + 1)
      if (labelEnd > index && text[labelEnd + 1] === "(") {
        const urlEnd = text.indexOf(")", labelEnd + 2)
        const url = urlEnd > labelEnd ? text.slice(labelEnd + 2, urlEnd) : ""
        if (/^https?:\/\//i.test(url) && !/[\s<>"]/.test(url)) {
          html += `<a href="${escapeText(url)}" target="_blank" rel="noopener noreferrer">${inline(text.slice(index + 1, labelEnd), streaming)}</a>`
          index = urlEnd + 1
          continue
        }
      }
    }
    if (!streaming && text[index] === "$" && text[index + 1] !== "$") {
      const end = text.indexOf("$", index + 1)
      if (end > index + 1 && !text.slice(index + 1, end).includes("\n")) {
        html += `<code>${escapeText(text.slice(index, end + 1))}</code>`
        index = end + 1
        continue
      }
    }
    html += escapeText(text[index])
    index += 1
  }
  return html
}

function cells(line) {
  let text = line.trim()
  if (text.startsWith("|")) text = text.slice(1)
  if (text.endsWith("|")) text = text.slice(0, -1)
  return text.split("|").map((cell) => cell.trim())
}

function isSeparator(line) {
  const parts = cells(line)
  return parts.length > 1 && parts.every((cell) => /^:?-+:?$/.test(cell))
}

function isTableStart(lines, index) {
  return lines[index].includes("|") && index + 1 < lines.length && isSeparator(lines[index + 1])
}

function blocks(text) {
  const lines = text.split("\n")
  const found = []
  let index = 0
  while (index < lines.length) {
    const line = lines[index]
    if (line.startsWith("```")) {
      const body = []
      index += 1
      let closed = false
      while (index < lines.length) {
        if (lines[index].trim() === "```") {
          closed = true
          index += 1
          break
        }
        body.push(lines[index])
        index += 1
      }
      found.push({ type: "code", text: body.join("\n"), closed })
      continue
    }
    if (!line.trim()) {
      index += 1
      continue
    }
    const heading = /^(#{1,3}) /.exec(line)
    if (heading) {
      found.push({ type: "heading", level: heading[1].length, text: line.slice(heading[1].length + 1) })
      index += 1
      continue
    }
    if (/^[-*] /.test(line)) {
      const items = []
      while (index < lines.length && /^[-*] /.test(lines[index])) {
        items.push(lines[index].slice(2))
        index += 1
      }
      found.push({ type: "list", items })
      continue
    }
    if (/^\d+\. /.test(line)) {
      const items = []
      while (index < lines.length && /^\d+\. /.test(lines[index])) {
        items.push(lines[index].replace(/^\d+\. /, ""))
        index += 1
      }
      found.push({ type: "ordered", items })
      continue
    }
    if (isTableStart(lines, index)) {
      const header = cells(line)
      index += 2
      const rows = []
      while (index < lines.length && lines[index].includes("|") && lines[index].trim()) {
        rows.push(cells(lines[index]))
        index += 1
      }
      found.push({ type: "table", header, rows })
      continue
    }
    const paragraph = [line]
    index += 1
    while (index < lines.length && lines[index].trim() && !lines[index].startsWith("```")
      && !/^#{1,3} /.test(lines[index]) && !/^[-*] /.test(lines[index]) && !/^\d+\. /.test(lines[index])
      && !isTableStart(lines, index)) {
      paragraph.push(lines[index])
      index += 1
    }
    found.push({ type: "paragraph", text: paragraph.join("\n") })
  }
  return found
}

function renderBlock(block, streaming) {
  if (block.type === "code") return `<pre><code>${escapeText(block.text)}</code></pre>`
  if (block.type === "heading") return `<h${block.level}>${inline(block.text, streaming)}</h${block.level}>`
  if (block.type === "list") return `<ul>${block.items.map((item) => `<li>${inline(item, streaming)}</li>`).join("")}</ul>`
  if (block.type === "ordered") return `<ol>${block.items.map((item) => `<li>${inline(item, streaming)}</li>`).join("")}</ol>`
  if (block.type === "table") {
    const head = block.header.map((cell) => `<th>${inline(cell, streaming)}</th>`).join("")
    const body = block.rows.map((row) => `<tr>${row.map((cell) => `<td>${inline(cell, streaming)}</td>`).join("")}</tr>`).join("")
    return `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`
  }
  if (!streaming && block.text.startsWith("$$") && block.text.endsWith("$$") && block.text.length > 4) {
    return `<pre><code>${escapeText(block.text)}</code></pre>`
  }
  return `<p>${inline(block.text, streaming)}</p>`
}

function renderMarkdown(text, streaming) {
  return blocks(text).map((block) => renderBlock(block, streaming)).join("")
}

export { renderMarkdown }
