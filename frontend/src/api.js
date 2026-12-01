const BASE = '/api'

async function parseError(res) {
  let detail = `${res.status} ${res.statusText}`
  try {
    const data = await res.json()
    detail = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail ?? data)
  } catch { /* 保留默认错误信息 */ }
  return Object.assign(new Error(detail), { status: res.status })
}

async function request(path, { method = 'GET', body } = {}) {
  const opts = { method, headers: {} }
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(body)
  }
  let res
  try {
    res = await fetch(BASE + path, opts)
  } catch {
    throw new Error('无法连接后端服务，请确认 uvicorn 已启动')
  }
  if (!res.ok) throw await parseError(res)
  return res.status === 204 ? null : res.json()
}

async function stream(path, body, onEvent) {
  let res
  try {
    res = await fetch(BASE + path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
  } catch {
    throw new Error('无法连接后端服务，请确认 uvicorn 已启动')
  }
  if (!res.ok) throw await parseError(res)
  if (!res.body) throw new Error('浏览器不支持流式响应')

  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  function dispatch(block) {
    const data = block
      .split(/\r?\n/)
      .filter((line) => line.startsWith('data:'))
      .map((line) => line.slice(5).trimStart())
      .join('\n')
    if (!data) return
    let event
    try {
      event = JSON.parse(data)
    } catch {
      return
    }
    onEvent(event)
  }

  while (true) {
    const { value, done } = await reader.read()
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done })
    let match = buffer.match(/\r?\n\r?\n/)
    while (match) {
      dispatch(buffer.slice(0, match.index))
      buffer = buffer.slice(match.index + match[0].length)
      match = buffer.match(/\r?\n\r?\n/)
    }
    if (done) break
  }
  if (buffer.trim()) dispatch(buffer)
}

export const api = {
  get: (p) => request(p),
  post: (p, body) => request(p, { method: 'POST', body }),
  stream,
}
