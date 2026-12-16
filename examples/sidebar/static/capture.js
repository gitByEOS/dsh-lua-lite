function selectRegion(signal) {
  return new Promise((resolve) => {
    const mask = document.createElement("div")
    mask.className = "dsh-snip"
    const box = document.createElement("div")
    box.className = "dsh-snip-box"
    box.hidden = true
    const hint = document.createElement("p")
    hint.textContent = "拖一块区域，Esc 取消"
    mask.append(box, hint)
    document.body.append(mask)
    let start = null
    let done = false
    function finish(rect) {
      if (done) return
      done = true
      signal.removeEventListener("abort", cancel)
      mask.remove()
      resolve(rect)
    }
    function point(event) {
      return { x: event.clientX, y: event.clientY }
    }
    const cancel = () => finish(null)
    signal.addEventListener("abort", cancel, { once: true })
    if (signal.aborted) { finish(null); return }
    mask.addEventListener("pointerdown", (event) => {
      event.preventDefault()
      start = point(event)
      mask.setPointerCapture(event.pointerId)
    })
    mask.addEventListener("pointermove", (event) => {
      if (!start) return
      const now = point(event)
      box.hidden = false
      box.style.left = `${Math.min(start.x, now.x)}px`
      box.style.top = `${Math.min(start.y, now.y)}px`
      box.style.width = `${Math.abs(now.x - start.x)}px`
      box.style.height = `${Math.abs(now.y - start.y)}px`
    })
    mask.addEventListener("pointerup", (event) => {
      if (!start) return finish(null)
      const now = point(event)
      const rect = {
        x: Math.min(start.x, now.x),
        y: Math.min(start.y, now.y),
        width: Math.abs(now.x - start.x),
        height: Math.abs(now.y - start.y),
      }
      finish(rect.width < 4 || rect.height < 4 ? null : rect)
    })
    mask.addEventListener("keydown", (event) => {
      if (event.key === "Escape") finish(null)
    })
    mask.tabIndex = 0
    mask.focus()
  })
}

function intersects(box, rect) {
  return box.width > 0 && box.height > 0
    && box.right > rect.x && box.left < rect.x + rect.width
    && box.bottom > rect.y && box.top < rect.y + rect.height
}

function paintRegion(rect) {
  const ratio = window.devicePixelRatio || 1
  const canvas = document.createElement("canvas")
  canvas.width = Math.max(1, Math.round(rect.width * ratio))
  canvas.height = Math.max(1, Math.round(rect.height * ratio))
  const context = canvas.getContext("2d")
  context.scale(ratio, ratio)
  context.translate(-rect.x, -rect.y)
  context.beginPath()
  context.rect(rect.x, rect.y, rect.width, rect.height)
  context.clip()
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT)
  let element = document.body
  while (element) {
    if (!element.closest(".dsh-snip")) {
      const box = element.getBoundingClientRect()
      const style = getComputedStyle(element)
      if (style.display !== "none" && style.visibility !== "hidden" && intersects(box, rect)) {
        if (style.backgroundColor && style.backgroundColor !== "rgba(0, 0, 0, 0)") {
          context.fillStyle = style.backgroundColor
          context.fillRect(box.left, box.top, box.width, box.height)
        }
        if (element instanceof HTMLImageElement && element.complete && element.naturalWidth) {
          try { context.drawImage(element, box.left, box.top, box.width, box.height) } catch { /* 跨域图跳过 */ }
        }
        const raw = [...element.childNodes].filter((node) => node.nodeType === 3).map((node) => node.textContent).join("")
        if (raw.trim()) {
          context.fillStyle = style.color
          context.font = style.font
          context.textBaseline = "top"
          const padLeft = parseFloat(style.paddingLeft) || 0
          const padTop = parseFloat(style.paddingTop) || 0
          const limit = Math.max(8, box.width - padLeft - (parseFloat(style.paddingRight) || 0))
          const lineHeight = Number.isFinite(parseFloat(style.lineHeight)) ? parseFloat(style.lineHeight) : (parseFloat(style.fontSize) || 14) * 1.4
          let y = box.top + padTop
          for (const piece of raw.split("\n")) {
            let line = ""
            for (const char of piece) {
              if (line && context.measureText(line + char).width > limit) {
                context.fillText(line, box.left + padLeft, y)
                y += lineHeight
                line = char
              } else line += char
            }
            context.fillText(line, box.left + padLeft, y)
            y += lineHeight
          }
        }
      }
    }
    element = walker.nextNode()
  }
  return new Promise((resolve) => canvas.toBlob(resolve, "image/png"))
}


// 示例宿主的 DOM 重绘，不是像素级屏幕截图
export async function captureRegion(signal) {
  const rect = await selectRegion(signal)
  if (!rect || signal.aborted) return null
  await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))
  return signal.aborted ? null : paintRegion(rect)
}
