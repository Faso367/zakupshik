<script setup lang="ts">
import { computed, nextTick, onScopeDispose, ref, shallowRef, useId, watch } from 'vue'
import { useCommunity } from '../../composables/useCommunity'
import { useSession } from '../../composables/useSession'
import { communityErrorMessage, communityFields } from '../../utils/communityForms'
import type { components } from '../../api/generated/schema'

const props = defineProps<{ supplierId: string }>()
const emit = defineEmits<{ 'count-change': [count: number]; posted: [count: number] }>()
const community = useCommunity()
const { authorKey, changing } = useSession()
const id = useId()
const comments = shallowRef<components['schemas']['CommentResponse'][]>([])
const count = ref(0)
const text = ref('')
const input = ref<HTMLTextAreaElement>()
const reading = ref(false)
const posting = ref(false)
const readError = ref('')
const postError = shallowRef<unknown>()
const announcement = ref('')
const fields = computed(() => communityFields(id, postError.value))
let controller: AbortController | undefined
let draft = new AbortController()

function resetDraft() {
  draft.abort()
  draft = new AbortController()
  text.value = ''
  postError.value = undefined
  announcement.value = ''
  posting.value = false
}

async function load(supplierId: string) {
  controller?.abort()
  const request = new AbortController()
  controller = request
  reading.value = true
  readError.value = ''
  try {
    const result = await community.getComments(supplierId, request.signal)
    if (request.signal.aborted) return
    comments.value = result.comments
    count.value = result.count
    emit('count-change', result.count)
  } catch (failure) {
    if (!request.signal.aborted) readError.value = communityErrorMessage(failure, 'Не удалось загрузить комментарии.')
  } finally {
    if (!request.signal.aborted) reading.value = false
  }
}

watch(() => props.supplierId, (supplierId) => {
  comments.value = []
  count.value = 0
  resetDraft()
  void load(supplierId)
}, { immediate: true, flush: 'sync' })

watch(authorKey, (author, previous) => {
  if (previous !== undefined && author !== previous) resetDraft()
}, { flush: 'sync' })

onScopeDispose(() => {
  controller?.abort()
  draft.abort()
})

async function submit() {
  if (reading.value || posting.value || changing.value || readError.value || !controller) return
  const signal = AbortSignal.any([controller.signal, draft.signal])
  posting.value = true
  postError.value = undefined
  announcement.value = ''
  try {
    const result = await community.addComment(props.supplierId, text.value, signal)
    if (signal.aborted) return
    if (!comments.value.some(entry => entry.id === result.comment.id)) {
      comments.value = [...comments.value, result.comment]
    }
    count.value = result.count
    text.value = ''
    announcement.value = 'Комментарий добавлен.'
    emit('count-change', result.count)
    emit('posted', result.count)
  } catch (failure) {
    if (signal.aborted) return
    postError.value = failure
    await nextTick()
    if (!signal.aborted) input.value?.focus()
  } finally {
    if (!signal.aborted) posting.value = false
  }
}
</script>

<template>
  <section id="supplier-comments" class="commentsBlock" aria-label="Комментарии к поставщику" tabindex="-1">
    <h2>Комментарии <span class="total">{{ count }}</span></h2>
    <p v-if="reading" role="status">Загружаем комментарии…</p>
    <div v-if="readError">
      <p role="alert">{{ readError }}</p>
      <button type="button" class="gb soft" @click="load(supplierId)">Повторить загрузку</button>
    </div>
    <ul v-if="comments.length">
      <li v-for="comment in comments" :key="comment.id">{{ comment.text }}</li>
    </ul>
    <form class="note" :aria-busy="posting" novalidate @submit.prevent="submit">
      <label class="field">
        <span>Публичный комментарий</span>
        <textarea ref="input" v-model="text" name="text" maxlength="600" required
          :readonly="posting" v-bind="fields.attributes('text')" @input="postError = undefined" />
      </label>
      <p v-if="postError" :id="fields.errorId('text')" class="entryError" role="alert">
        {{ communityErrorMessage(postError, 'Не удалось отправить комментарий. Повторите попытку.') }}
      </p>
      <button type="submit" class="gb soft" :disabled="reading || posting || changing || Boolean(readError)">
        {{ posting ? 'Отправляем…' : 'Добавить комментарий' }}
      </button>
      <p role="status">{{ announcement }}</p>
    </form>
  </section>
</template>
