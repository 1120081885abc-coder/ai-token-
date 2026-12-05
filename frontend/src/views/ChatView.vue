<script setup>
import { ref, computed, nextTick, onMounted } from 'vue'
import { api } from '../api'

const USER_KEY = 'hana_relay_user'
const SESSION_KEY = 'hana_relay_session'
const TOOL_LABELS = {
  get_user_account: '账户余额',
  get_token_usage: 'Token 用量',
}
const users = ref([])
const userId = ref('')
const sessionId = ref('')
const messages = ref([])
const input = ref('')
const sending = ref(false)
const loading = ref(false)
const error = ref('')
const copied = ref(false)
const lastTokens = ref(0)
const lastTools = ref([])
const listEl = ref(null)
let lastId = 0

const currentUser = computed(() => users.value.find((u) => u.id === userId.value))
const balance = computed(() => currentUser.value?.token_balance ?? 0)

function scrollBottom() {
  nextTick(() => {
    if (listEl.value) listEl.value.scrollTop = listEl.value.scrollHeight
  })
}

async function loadUsers() {
  users.value = await api.get('/users')
  const saved = localStorage.getItem(USER_KEY)
  userId.value = users.value.some((u) => u.id === saved) ? saved : (users.value[0]?.id || '')
}

async function fetchMessages() {
  if (!sessionId.value) return
  const rows = await api.get(`/chat/${sessionId.value}/messages?after_id=${lastId}`)
  for (const m of rows) {
    if (m.id <= lastId) continue
    messages.value.push(m)
    lastId = m.id
  }
  scrollBottom()
}

function resetSession() {
  sessionId.value = ''
  messages.value = []
  lastId = 0
  lastTokens.value = 0
  lastTools.value = []
  error.value = ''
  localStorage.removeItem(SESSION_KEY)
}

async function restoreSession() {
  const saved = localStorage.getItem(SESSION_KEY)
  if (!saved) return
  try {
    const session = await api.get(`/chat/${saved}`)
    if (session.user_id !== userId.value) throw new Error('会话属于其他用户')
    sessionId.value = saved
    await fetchMessages()
  } catch {
    localStorage.removeItem(SESSION_KEY)
    resetSession()
  }
}

async function selectUser() {
  localStorage.setItem(USER_KEY, userId.value)
  resetSession()
  await restoreSession()
}

async function reloadMessages() {
  if (!sessionId.value) return
  const rows = await api.get(`/chat/${sessionId.value}/messages?after_id=0`)
  messages.value = rows
  lastId = rows.length ? rows[rows.length - 1].id : 0
  scrollBottom()
}

function pushLocalMessage(text) {
  const stamp = Date.now()
  messages.value.push({ id: `local-u-${stamp}`, role: 'user', content: text })
  messages.value.push({ id: `local-b-${stamp}`, role: 'bot', content: '', sources: [], streaming: true })
  // 取回数组中的响应式代理，直接改原始对象不会触发 Vue 重新渲染
  const bot = messages.value[messages.value.length - 1]
  scrollBottom()
  return bot
}

async function send() {
  const text = input.value.trim()
  if (!text || sending.value || !userId.value) return
  sending.value = true
  error.value = ''
  input.value = ''
  let retried = false
  try {
    while (true) {
      const bot = pushLocalMessage(text)
      let completed = false
      try {
        await api.stream(
          '/chat',
          {
            user_id: userId.value,
            message: text,
            session_id: sessionId.value || null,
          },
          (event) => {
            if (event.type === 'meta') {
              sessionId.value = event.session_id
              localStorage.setItem(SESSION_KEY, event.session_id)
            } else if (event.type === 'delta') {
              bot.content += event.content
              scrollBottom()
            } else if (event.type === 'done') {
              completed = true
              bot.streaming = false
              bot.sources = event.sources || []
              if (currentUser.value) currentUser.value.token_balance = event.token_balance
              lastTokens.value = event.tokens_used
              lastTools.value = event.tools_used || []
            } else if (event.type === 'error') {
              throw new Error(event.message || 'AI 服务暂时不可用')
            }
          },
        )
        if (!completed) throw new Error('流式连接中断')
        await reloadMessages()
        break
      } catch (e) {
        bot.streaming = false
        if (e.status === 404 && sessionId.value && !retried) {
          retried = true
          resetSession()
          continue
        }
        throw e
      }
    }
  } catch (e) {
    error.value = e.message
  } finally {
    sending.value = false
  }
}

async function copySession() {
  try {
    await navigator.clipboard.writeText(sessionId.value)
    copied.value = true
    setTimeout(() => { copied.value = false }, 1500)
  } catch (e) {
    error.value = e.message
  }
}

onMounted(async () => {
  loading.value = true
  try {
    await loadUsers()
    if (userId.value) await restoreSession()
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="page">
    <div class="chat-card">
      <div class="chat-head">
        <div>
          <h2>AI 对话</h2>
          <div class="muted" v-if="sessionId">
            会话 {{ sessionId.slice(0, 8) }}…
            <button class="link-btn" @click="copySession">{{ copied ? '已复制' : '复制 ID' }}</button>
          </div>
          <div class="muted" v-else>发送消息后自动创建会话</div>
        </div>
        <div class="head-right">
          <select v-model="userId" @change="selectUser" aria-label="选择用户">
            <option v-for="u in users" :key="u.id" :value="u.id">{{ u.name }}</option>
          </select>
          <span class="balance">Token {{ balance.toLocaleString() }}</span>
          <button class="btn ghost sm" @click="resetSession">新会话</button>
        </div>
      </div>

      <div class="msg-list" ref="listEl">
        <div v-if="loading" class="empty">正在加载…</div>
        <div v-else-if="!messages.length" class="empty">
          可以问：张三有多少 Token？我充了多少钱？我用了多少 Token？
        </div>
        <div v-for="m in messages" :key="m.id" class="message-row" :class="m.role">
          <div class="bubble" :class="m.role">
            <div class="who">{{ m.role === 'user' ? currentUser?.name || '用户' : 'AI 客服' }}</div>
            <div class="content">{{ m.streaming && !m.content ? '正在生成…' : m.content }}<span v-if="m.streaming" class="cursor"></span></div>
            <div v-if="m.sources?.length" class="sources">
              <span v-for="(s, i) in m.sources" :key="i" class="source">{{ s.title }} · {{ (s.score * 100).toFixed(0) }}%</span>
            </div>
          </div>
        </div>
      </div>

      <div v-if="lastTools.length" class="tool-line">
        已通过 MCP 查询：{{ lastTools.map((name) => TOOL_LABELS[name] || name).join('、') }}
      </div>
      <div v-if="lastTokens" class="usage-line">本次回复消耗 {{ lastTokens }} Token</div>
      <div v-if="error" class="error chat-error">{{ error }}</div>
      <form class="chat-input" @submit.prevent="send">
        <input v-model="input" :disabled="sending || loading" maxlength="4000" placeholder="输入问题，回车发送…" aria-label="消息内容" />
        <button class="btn primary" type="submit" :disabled="sending || loading || !input.trim()">{{ sending ? '发送中…' : '发送' }}</button>
      </form>
    </div>
  </div>
</template>
