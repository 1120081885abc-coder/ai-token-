<script setup>
import { ref, onMounted, onUnmounted } from 'vue'
import { api } from './api'

const health = ref(null)
let timer = null

async function check() {
  try {
    health.value = await api.get('/health')
  } catch {
    health.value = null
  }
}

onMounted(() => {
  check()
  timer = setInterval(check, 8000)
})
onUnmounted(() => clearInterval(timer))
</script>

<template>
  <div class="app">
    <header class="topbar">
      <div class="brand">hana AI 智能客服中转站</div>
      <div v-if="health" class="health" :title="health.database.ok ? 'MySQL 正常' : health.database.error">
        <span class="dot" :class="health.status === 'ok' ? 'ok' : 'bad'"></span>
        {{ health.status === 'ok' ? '服务正常' : '服务异常' }}
      </div>
      <div v-else class="health"><span class="dot bad"></span> 后端未连接</div>
    </header>
    <router-view />
  </div>
</template>
