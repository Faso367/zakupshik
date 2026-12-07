<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from '#app'
import { useSession } from '../composables/useSession'
import { catalogOrderReturn, catalogQueryValue } from '../utils/catalogRoute'
import { sessionLoginLocation } from '../utils/sessionReturn'
import { sessionErrorMessage } from '../utils/sessionState'

const route = useRoute()
const router = useRouter()
const { buyer, changing, ensureSession, logout } = useSession()
const { totalCompanies } = useSelection()

const pickedTotal = computed(() => buyer.value ? totalCompanies.value : 0)
const section = computed(() => {
  const path = route.path
  if (path.startsWith('/suppliers/')) {
    if (catalogOrderReturn(route.query)) return 'orders'
    if (['compare', 'selection'].includes(catalogQueryValue(route.query, 'from') ?? '')) return 'selection'
    return 'catalog'
  }
  if (path === '/' || path === '/candidates/new') return 'catalog'
  return path.split('/')[1]
})
const loginLocation = computed(() => sessionLoginLocation(route.fullPath))
const logoutError = ref('')

void ensureSession().catch(() => {
  // Public browsing remains available. Protected routes and sign-in retry this read.
})

watch([buyer, changing], ([current, busy], [previous, wasBusy]) => {
  const middleware = route.meta.middleware
  const protectedRoute = Array.isArray(middleware) ? middleware.includes('auth') : middleware === 'auth'
  if (!current && !busy && (previous || wasBusy) && protectedRoute) {
    void router.replace(loginLocation.value)
  }
})

async function signOut() {
  if (changing.value) return
  logoutError.value = ''
  try {
    await logout()
  } catch (error) {
    logoutError.value = sessionErrorMessage(error, 'Не удалось выйти. Повторите попытку.')
  }
}
</script>

<template>
  <div class="goods route">
    <header class="mast">
      <NuxtLink to="/" class="wordmark" aria-label="Goulash, к поиску">
        <span class="brandShape" aria-hidden="true"><i /><i /><i /></span>
        goulash<span class="brandDot">.</span>
      </NuxtLink>
      <nav class="mastNav" aria-label="Закупки">
        <NuxtLink to="/" class="gb soft" :class="{ activeTool: section === 'catalog' }">Поставщики</NuxtLink>
        <NuxtLink to="/orders" class="gb soft" :class="{ activeTool: section === 'orders' }">Заказы</NuxtLink>
        <NuxtLink v-if="buyer" to="/purchases" class="gb soft" :class="{ activeTool: section === 'purchases' }">История</NuxtLink>
      </nav>
      <NuxtLink
        to="/selection"
        class="gb quiet"
        :class="{ activeTool: section === 'selection' }"
        :aria-label="`Подборка, выбрано: ${pickedTotal}`"
      >
        <span class="ic ic-bookmark" aria-hidden="true" />
        Подборка <b class="pickedTotal">{{ pickedTotal }}</b>
      </NuxtLink>
      <div class="mastAccount">
        <template v-if="buyer">
          <span id="current-buyer" class="mastName">{{ buyer.display_name }}</span>
          <button type="button" class="gb textBtn" aria-describedby="current-buyer" :disabled="changing" @click="signOut">
            {{ changing ? 'Выход…' : 'Выйти' }}
          </button>
        </template>
        <NuxtLink v-else-if="route.path !== '/login'" :to="loginLocation" class="gb textBtn">
          Войти
        </NuxtLink>
      </div>
    </header>
    <main>
      <p v-if="logoutError" class="note" role="alert">{{ logoutError }}</p>
      <slot />
    </main>
  </div>
</template>

<style scoped>
.wordmark {
  text-decoration: none;
}

.wordmark,
.mast > .quiet,
.mastAccount .gb {
  flex-shrink: 0;
  white-space: nowrap;
}

.mastAccount {
  display: flex;
  align-items: center;
  gap: inherit;
  min-width: 0;
}

.mastAccount .mastName {
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mastNav {
  display: flex;
  gap: 6px;
  white-space: nowrap;
}

.mast > .quiet {
  margin-left: auto;
}

@container (max-width: 730px) {
  .mast {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto auto;
    grid-template-areas: "brand selection account" "nav nav nav";
    gap: 4px 8px;
    height: auto;
    padding: 6px 10px;
  }
  .wordmark { grid-area: brand; justify-self: start; }
  .mastNav { grid-area: nav; gap: 3px; }
  .mastNav .gb { min-height: 38px; padding-inline: 10px; }
  .mast > .quiet { grid-area: selection; padding-inline: 5px; gap: 4px; }
  .mastAccount { grid-area: account; gap: 4px; }
  .mastAccount .gb { padding-inline: 5px; }
}
@container (max-width: 410px) {
  .mast { gap: 4px; grid-template-rows: minmax(43px, auto) auto; }
  .mast .mastName { display: none; }
  .mast > .quiet, .mastAccount .gb { min-height: 40px; }
}
</style>
