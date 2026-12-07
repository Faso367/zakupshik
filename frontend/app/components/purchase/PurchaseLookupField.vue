<script setup lang="ts" generic="T">
import { computed, ref, useId, watch } from 'vue'
import { usePurchaseSuggestions, type PurchaseSearch, type PurchaseSuggestion } from '../../composables/usePurchaseSuggestions'

const props = defineProps<{
  label: string
  labelledBy?: string
  id?: string
  text: string
  error?: string
  search?: PurchaseSearch<T>
  allowEmptyQuery?: boolean
}>()
const emit = defineEmits<{
  edit: [text: string]
  choose: [value: T]
}>()

const instanceId = useId()
const inputId = computed(() => props.id ?? `purchase-lookup-${instanceId}`)
const listId = `purchase-options-${instanceId}`
const open = ref(false)
const activeIndex = ref(-1)
const query = computed(() => {
  const text = props.text.trim()
  if (open.value && props.search && (text || props.allowEmptyQuery)) return text
})
const expanded = computed(() => query.value !== undefined)
const { state, options } = usePurchaseSuggestions(() => props.search, () => query.value)
const optionId = (index: number) => `${listId}-${index}`

watch(options, () => { activeIndex.value = -1 }, { flush: 'sync' })

function choose(option: PurchaseSuggestion<T>) {
  open.value = false
  emit('choose', option.value)
}

function onInput(event: Event) {
  open.value = true
  emit('edit', (event.target as HTMLInputElement).value)
}

function onKeydown(event: KeyboardEvent) {
  if (!props.search || event.isComposing) return

  if (event.key === 'Escape' && expanded.value) {
    event.preventDefault()
    open.value = false
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    open.value = true
    if (!expanded.value) return
    event.preventDefault()
    if (!options.value.length) return

    const last = options.value.length - 1
    activeIndex.value = event.key === 'ArrowDown'
      ? (activeIndex.value >= last ? 0 : activeIndex.value + 1)
      : (activeIndex.value <= 0 ? last : activeIndex.value - 1)
    document.getElementById(optionId(activeIndex.value))?.scrollIntoView({ block: 'nearest' })
  } else if (event.key === 'Enter' && expanded.value) {
    event.preventDefault()
    const option = options.value[activeIndex.value]
    if (option) choose(option)
  }
}
</script>

<template>
  <div class="field lookup">
    <label v-if="!labelledBy" :for="inputId">{{ label }}</label>
    <input
      :id="inputId" :name="label" :value="text" autocomplete="off"
      :aria-labelledby="labelledBy"
      :role="search ? 'combobox' : undefined"
      :aria-autocomplete="search ? 'list' : undefined"
      :aria-expanded="search ? expanded : undefined"
      :aria-controls="expanded ? listId : undefined"
      :aria-activedescendant="expanded && options[activeIndex] ? optionId(activeIndex) : undefined"
      :aria-invalid="error ? true : undefined"
      :aria-describedby="error ? `${inputId}-error` : undefined"
      maxlength="80"
      @focus="open = true" @blur="open = false" @input="onInput" @keydown="onKeydown"
    >
    <small v-if="error" :id="`${inputId}-error`" role="status">{{ error }}</small>
    <div v-if="expanded" class="suggestions">
      <ul :id="listId" role="listbox" :aria-label="label" :aria-busy="state.status === 'pending'">
        <li
          v-for="(option, index) in options" :id="optionId(index)" :key="option.key"
          role="option" :aria-selected="index === activeIndex"
          @pointerdown.prevent @click="choose(option)"
        >
          <span>{{ option.label }}</span>
          <small v-if="option.detail">{{ option.detail }}</small>
        </li>
      </ul>
      <p v-if="state.status === 'pending'" role="status">Поиск…</p>
      <p v-else-if="state.status === 'error'" role="status">Не удалось загрузить подсказки. Откройте поле ещё раз.</p>
      <p v-else-if="!options.length" role="status">Ничего не найдено.</p>
    </div>
  </div>
</template>

<style scoped>
.lookup {
  position: relative;
}

.lookup label {
  color: var(--ink);
  font-size: 13px;
  font-weight: 685;
}

.suggestions {
  position: absolute;
  z-index: 1;
  inset: calc(100% + 4px) 0 auto;
  max-height: 15rem;
  overflow: auto;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: var(--surface);
}

.suggestions ul {
  margin: 0;
  padding: 0;
  list-style: none;
}

.suggestions li,
.suggestions p {
  padding: 8px 10px;
  overflow-wrap: anywhere;
}

.suggestions li {
  display: grid;
  cursor: pointer;
}

.suggestions li:is(:hover, [aria-selected="true"]) {
  background: var(--soft);
}
</style>
