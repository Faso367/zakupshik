<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from '#app'
import { useSession } from '../composables/useSession'
import { sessionLoginLocation } from '../utils/sessionReturn'
import { sessionErrorMessage } from '../utils/sessionState'

const route = useRoute()
const router = useRouter()
const { buyer, changing, ensureSession, logout } = useSession()
const { totalCompanies } = useSelection()

const pickedTotal = computed(() => buyer.value ? totalCompanies.value : 0)
const inOrders = computed(() => route.path === '/orders' || route.path.startsWith('/orders/'))
const inHistory = computed(() => route.path === '/purchases' || route.path.startsWith('/purchases/'))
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
        <NuxtLink to="/orders" class="gb soft" :class="{ activeTool: inOrders }">Заказ</NuxtLink>
        <NuxtLink v-if="buyer" to="/purchases" class="gb soft" :class="{ activeTool: inHistory }">История</NuxtLink>
      </nav>
      <NuxtLink
        to="/selection"
        class="gb quiet"
        :aria-label="`Подборка, выбрано: ${pickedTotal}`"
      >
        <span class="ic ic-bookmark" aria-hidden="true" />
        Подборка <b class="pickedTotal">{{ pickedTotal }}</b>
      </NuxtLink>
      <div class="mastAccount">
        <template v-if="buyer">
          <span class="mastName">{{ buyer.display_name }}</span>
          <button type="button" class="gb textBtn" :disabled="changing" @click="signOut">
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

@container (max-width: 440px) {
  .mast {
    gap: 6px;
    padding-inline: 10px;
  }

  .mastNav .gb {
    padding-inline: 8px;
  }

  .mast > .quiet {
    gap: 4px;
    padding-inline: 0;
  }

  .mastAccount .gb {
    min-width: max-content;
  }

  .mastAccount .mastName {
    max-width: 45px;
  }
}

@container (max-width: 370px) {
  .mast {
    display: grid;
    grid-template-columns: minmax(0, 1fr) max-content;
    grid-template-areas: "brand orders" "selection account";
    height: auto;
    padding-block: 6px;
  }

  .wordmark {
    grid-area: brand;
    justify-self: start;
  }

  .mastNav {
    grid-area: orders;
    justify-self: end;
  }

  .mast > .quiet {
    grid-area: selection;
    justify-self: start;
    margin-left: 0;
  }

  .mastAccount {
    grid-area: account;
    justify-self: end;
  }
}

@container (370px < width <= 475px) {
  .mast:has(.mastNav > :nth-child(2)) {
    display: grid;
    grid-template-columns: minmax(0, 1fr) max-content;
    grid-template-areas: "brand orders" "selection account";
    height: auto;
    padding-block: 6px;
  }

  .wordmark { grid-area: brand; justify-self: start; }
  .mastNav { grid-area: orders; justify-self: end; }
  .mast > .quiet { grid-area: selection; justify-self: start; margin-left: 0; }
  .mastAccount { grid-area: account; justify-self: end; }
}
</style>
