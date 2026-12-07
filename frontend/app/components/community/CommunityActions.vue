<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute } from '#app'
import { useSession } from '../../composables/useSession'
import type { CategoryResponse } from '../../utils/communityForms'
import CategoryDialog from './CategoryDialog.vue'

const props = defineProps<{ categories: readonly CategoryResponse[]; categoryId?: string | null }>()
const emit = defineEmits<{ 'category-selected': [category: CategoryResponse] }>()
const route = useRoute()
const session = useSession()
const open = ref(false)
const checking = ref(false)
const error = ref('')
const candidateLocation = computed(() => ({
  path: '/candidates/new',
  query: { category_id: props.categoryId ?? undefined, returnTo: route.fullPath },
}))

async function openCategory() {
  if (checking.value) return
  checking.value = true
  error.value = ''
  try {
    open.value = await session.requireBuyer(route.fullPath)
  } catch {
    error.value = 'Не удалось проверить сеанс. Повторите попытку.'
  } finally {
    checking.value = false
  }
}
</script>

<template>
  <span class="communityActions">
    <NuxtLink :to="candidateLocation" class="gb soft">
      <span class="ic ic-plus" aria-hidden="true" /> Добавить кандидата
    </NuxtLink>
    <button type="button" class="gb soft" aria-haspopup="dialog" :aria-disabled="checking" @click="openCategory">
      <span class="ic ic-layers" aria-hidden="true" /> Добавить категорию
    </button>
  </span>
  <p v-if="error" class="entryError" role="alert">{{ error }}</p>
  <CategoryDialog v-model:open="open" :categories="categories" @selected="emit('category-selected', $event)" />
</template>
