<script setup lang="ts">
import { computed, nextTick, onScopeDispose, ref, shallowRef, useId, watch } from 'vue'
import { useCommunity } from '../../composables/useCommunity'
import { useSession } from '../../composables/useSession'
import {
  communityCategoryKey, communityError, communityErrorMessage, communityFields, type CategoryResponse,
} from '../../utils/communityForms'

const props = defineProps<{ categories: readonly CategoryResponse[] }>()
const open = defineModel<boolean>('open', { required: true })
const emit = defineEmits<{ selected: [category: CategoryResponse] }>()
const community = useCommunity()
const { authorKey, changing } = useSession()
const id = useId()
const modal = ref<HTMLDialogElement>()
const nameInput = ref<HTMLInputElement>()
const name = ref('')
const error = shallowRef<unknown>()
const existing = shallowRef<CategoryResponse>()
const pending = ref(false)
const fields = computed(() => communityFields(id, error.value))
let request: AbortController | undefined
let opener: HTMLElement | null = null

watch([open, modal], ([show, dialog]) => {
  if (!dialog || show === dialog.open) return
  if (show) {
    opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    dialog.showModal()
    nameInput.value?.focus()
  } else {
    dialog.close()
  }
}, { flush: 'post', immediate: true })

onScopeDispose(() => request?.abort())

watch(authorKey, (author, previous) => {
  if (previous !== undefined && author !== previous) {
    request?.abort()
    open.value = false
  }
}, { flush: 'sync' })

function closed() {
  if (modal.value?.open) return
  open.value = false
  request?.abort()
  pending.value = false
  name.value = ''
  error.value = undefined
  existing.value = undefined
  opener?.focus()
  opener = null
}

function select(category: CategoryResponse) {
  emit('selected', category)
  open.value = false
}

async function submit() {
  if (pending.value || changing.value) return
  error.value = undefined
  existing.value = undefined
  const controller = new AbortController()
  request = controller
  pending.value = true
  try {
    const category = await community.createCategory(name.value, controller.signal)
    if (!controller.signal.aborted) select(category)
  } catch (failure) {
    if (controller.signal.aborted) return
    error.value = failure
    if (communityError(failure)?.code === 'category_exists') {
      const key = communityCategoryKey(name.value)
      const matches = (items: readonly CategoryResponse[]) => items.find(item => communityCategoryKey(item.name) === key)
      existing.value = matches(props.categories)
      if (!existing.value) {
        const categories = await community.categories(controller.signal, name.value.trim()).catch(() => [])
        if (controller.signal.aborted) return
        // The API looks up the normalized name before considering synonyms.
        existing.value = categories[0]
      }
    }
    await nextTick()
    if (!controller.signal.aborted) nameInput.value?.focus()
  } finally {
    if (request === controller) pending.value = false
  }
}
</script>

<template>
  <dialog ref="modal" class="categoryDialog" :aria-labelledby="`${id}-title`" @close="closed">
    <form novalidate :aria-busy="pending" @submit.prevent="submit">
      <header>
        <h2 :id="`${id}-title`">Добавить категорию</h2>
        <button type="button" class="gb close" aria-label="Закрыть окно" @click="open = false">
          <span class="ic ic-x" aria-hidden="true" />
        </button>
      </header>
      <label class="field">
        <span>Название категории</span>
        <input ref="nameInput" v-model="name" name="name" maxlength="80" required autofocus
          :readonly="pending" v-bind="fields.attributes('name')"
          @input="error = undefined; existing = undefined">
      </label>
      <p v-if="error" :id="fields.errorId('name')" class="entryError" role="alert">
        {{ communityErrorMessage(error, 'Не удалось добавить категорию. Повторите попытку.') }}
      </p>
      <button v-if="existing" type="button" class="gb soft" @click="select(existing)">
        Выбрать «{{ existing.name }}»
      </button>
      <footer>
        <button type="button" class="gb soft" @click="open = false">Отмена</button>
        <button type="submit" class="gb primary" :disabled="pending || changing">Добавить</button>
      </footer>
    </form>
  </dialog>
</template>
