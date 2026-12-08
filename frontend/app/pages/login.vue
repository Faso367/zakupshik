<script setup lang="ts">
import { nextTick, ref } from 'vue'
import { useHead, useRoute, useRouter } from '#app'
import { useSession } from '../composables/useSession'
import { sessionReturnTo } from '../utils/sessionReturn'
import { sessionErrorMessage } from '../utils/sessionState'

useHead({ title: 'Вход — Маршрут закупок' })

const route = useRoute()
const router = useRouter()
const { changing, login } = useSession()
const username = ref('')
const password = ref('')
const error = ref('')
const errorTarget = ref<HTMLParagraphElement>()

async function submit() {
  if (changing.value) return
  const returnTo = sessionReturnTo(route.query.returnTo)
  error.value = ''

  try {
    await login({ username: username.value, password: password.value })
  } catch (failure) {
    error.value = sessionErrorMessage(failure, 'Не удалось войти. Повторите попытку.')
    await nextTick()
    errorTarget.value?.focus()
    return
  }

  password.value = ''
  await router.replace(returnTo)
}
</script>

<template>
  <section class="routeCols" aria-labelledby="login-title">
    <div class="routeList entryPage">
      <h1 id="login-title">Вход для закупщика</h1>
      <form :aria-busy="changing" @submit.prevent="submit">
        <label class="field">
          <span id="login-name-label">Логин</span>
          <input
            v-model="username"
            name="username"
            autocomplete="username"
            pattern="[A-Za-z0-9_.\-]+"
            maxlength="80"
            required
            aria-labelledby="login-name-label"
            :aria-describedby="error ? 'login-name-hint login-error' : 'login-name-hint'"
          >
          <small id="login-name-hint">До 80 символов. Латинские буквы, цифры, точка, дефис и подчёркивание.</small>
        </label>
        <label class="field">
          <span id="login-password-label">Пароль</span>
          <input
            v-model="password"
            name="password"
            type="password"
            autocomplete="current-password"
            maxlength="256"
            required
            aria-labelledby="login-password-label"
            :aria-describedby="error ? 'login-password-hint login-error' : 'login-password-hint'"
          >
          <small id="login-password-hint">Введите выданный пароль. До 256 символов.</small>
        </label>
        <p v-if="error" id="login-error" ref="errorTarget" role="alert" tabindex="-1">
          {{ error }}
        </p>
        <footer>
          <button type="submit" class="gb primary" :disabled="changing">
            {{ changing ? 'Вход…' : 'Войти' }}
          </button>
        </footer>
      </form>
    </div>
  </section>
</template>
