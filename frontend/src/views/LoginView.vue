<template>
  <main class="login-layout">
    <div class="login-brand">
      <span class="brand-mark">SDLC</span>
      <div>
        <strong>智享生物</strong>
        <span class="brand-english" lang="en">Intellective Bio</span>
      </div>
    </div>

    <section class="login-panel" aria-labelledby="login-title">
      <form class="login-form" method="post" @submit.prevent="handleLogin">
        <header class="login-heading">
          <span class="login-shield" aria-hidden="true">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                 stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 2c2.5 2 5 3 8 3.5V12c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V5.5C7 5 9.5 4 12 2Z" />
              <path d="m9 12 2 2 4-4" />
            </svg>
          </span>
          <div>
            <h1 id="login-title">登录 SDLC 平台</h1>
            <p>使用您的企业账号登录</p>
          </div>
        </header>

        <label for="login-username">账号</label>
        <el-input
          id="login-username"
          v-model="loginForm.username"
          name="username"
          autocomplete="username"
          placeholder="请输入账号"
        />
        <label for="login-password">密码</label>
        <el-input
          id="login-password"
          v-model="loginForm.password"
          name="password"
          type="password"
          autocomplete="current-password"
          placeholder="请输入密码"
          show-password
        />
        <el-button class="login-submit" type="primary" native-type="submit" :loading="loading">
          登录
        </el-button>
      </form>
    </section>
  </main>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import { useAuthStore } from '../stores/auth'

const router = useRouter()
const route = useRoute()
const authStore = useAuthStore()
const loading = ref(false)
const loginForm = reactive({
  username: '',
  password: ''
})

async function handleLogin() {
  if (loading.value) return
  loading.value = true
  try {
    await authStore.login(loginForm.username, loginForm.password)
    ElMessage.success('登录成功')
    if (authStore.mustChangePassword) {
      router.push({ name: 'change-password', query: { redirect: loginRedirectPath() } })
      return
    }
    router.push(loginRedirectPath())
  } catch {
    ElMessage.error('登录失败，请确认账号密码和后端服务状态')
  } finally {
    loading.value = false
  }
}

function loginRedirectPath() {
  const redirect = Array.isArray(route.query.redirect) ? route.query.redirect[0] : route.query.redirect
  return redirect && redirect.startsWith('/') && !redirect.startsWith('//') ? redirect : '/'
}
</script>

<style scoped>
.login-layout {
  --login-accent: var(--el-color-primary);
  display: grid;
  grid-template-columns: 45% minmax(0, 1fr);
  height: 100%;
  height: 100dvh;
  overflow: auto;
  color: #203345;
  background: #fff;
}

.login-brand,
.login-heading {
  display: flex;
  align-items: center;
  gap: 14px;
}

.login-brand {
  justify-content: center;
  color: #fff;
  background: var(--app-navy);
}

.brand-mark,
.login-shield {
  display: grid;
  place-items: center;
  flex: none;
}

.brand-mark {
  width: 52px;
  height: 52px;
  border-radius: 7px;
  background: var(--login-accent);
  font-size: 14px;
  font-weight: 800;
}

.login-brand strong {
  font: 700 23px/32px var(--app-font-display);
}

.brand-english {
  display: block;
  margin-top: 4px;
  color: #cfe1ef;
  font-size: 9px;
  line-height: 12px;
  letter-spacing: 1.2px;
  text-transform: uppercase;
}

.login-panel {
  display: grid;
  place-items: center;
  padding: 32px;
}

.login-form {
  width: min(390px, 100%);
}

.login-heading {
  margin-bottom: 30px;
}

.login-shield {
  width: 40px;
  height: 40px;
  border-radius: 10px;
  color: var(--login-accent);
  background: #e7f1ff;
}

.login-heading h1 {
  margin: 0;
  font: 700 24px/32px var(--app-font-display);
}

.login-heading p {
  margin: 5px 0 0;
  color: #657789;
  font-size: 14px;
  line-height: 20px;
}

.login-form label {
  display: block;
  margin: 17px 0 7px;
  color: #42596c;
  font-size: 13px;
  line-height: 20px;
}

.login-form .el-input {
  --el-input-height: 42px;
  --el-input-border-radius: 5px;
  --el-input-border-color: #d3deed;
  --el-input-hover-border-color: #8aafe0;
  --el-input-focus-border-color: var(--login-accent);
  --el-input-placeholder-color: #657789;
}

.login-submit {
  --el-button-bg-color: var(--login-accent);
  --el-button-outline-color: var(--login-accent);
  width: 100%;
  height: 42px;
  margin-top: 25px;
  border: 0;
  border-radius: 6px;
  box-shadow: 0 4px 10px rgba(var(--el-color-primary-rgb), .12);
  font-weight: 600;
}

@media (max-width: 559px), (max-width: 720px) and (orientation: portrait) {
  .login-layout {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: clamp(104px, 23vh, 190px) auto;
  }

  .login-panel {
    align-items: start;
    padding: clamp(32px, 8vh, 72px) 24px 40px;
  }
}

@media (min-width: 560px) and (max-height: 380px) {
  .login-panel {
    padding: 12px 24px;
  }

  .login-heading {
    margin-bottom: 17px;
  }
}

@media (max-width: 720px), (pointer: coarse) {
  .login-form .el-input {
    font-size: 16px;
  }
}
</style>
