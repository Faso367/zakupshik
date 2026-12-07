<script setup lang="ts">
const props = defineProps<{
  label: string
  total: string
  expanded: boolean
}>()
const emit = defineEmits<{ 'update:expanded': [expanded: boolean] }>()

function toggle(event: Event) {
  const card = event.currentTarget as HTMLDetailsElement
  if (card.open !== props.expanded) emit('update:expanded', card.open)
}
</script>

<template>
  <details class="variantCard" :open="expanded" @toggle="toggle">
    <summary>
      <span>{{ label }} <slot name="status" /></span>
      <strong>{{ total }}</strong>
    </summary>
    <div class="variantBody"><slot /></div>
  </details>
</template>

<style scoped>
.variantCard {
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
  min-width: 0;
}

summary {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  min-height: 44px;
  cursor: pointer;
  overflow-wrap: anywhere;
}

summary > span::before {
  content: '▸';
  margin-inline-end: 6px;
}

.variantCard[open] > summary > span::before { content: '▾'; }
summary > strong { text-align: end; font-variant-numeric: tabular-nums; }
.variantBody { padding: 0 12px 12px; min-width: 0; }
</style>
