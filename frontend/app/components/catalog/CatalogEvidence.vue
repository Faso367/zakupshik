<script setup lang="ts">
import type { components } from '~/api/generated/schema'
import { catalogDate, catalogLink } from '~/utils/catalogDisplay'

const props = defineProps<{
  evidence?: components['schemas']['Evidence'] | components['schemas']['ManualEvidence'] | null
}>()

const observation = computed(() => props.evidence && 'observed_at' in props.evidence ? props.evidence : null)
const href = computed(() => catalogLink(observation.value?.url))
</script>

<template>
  <small v-if="observation" class="factEvidence">
    <a v-if="href" :href="href" class="source" target="_blank" rel="noopener noreferrer">
      Источник условия <span class="ic ic-arrow-up-right" aria-hidden="true" />
    </a>
    <time :datetime="observation.observed_at">{{ catalogDate(observation.observed_at) }}</time>
    <q v-if="observation.quote">{{ observation.quote }}</q>
  </small>
  <small v-else-if="evidence && 'origin' in evidence" class="factEvidence">
    Внесено вручную<span v-if="evidence.author"> · {{ evidence.author.display_name }}</span>
  </small>
</template>

<style scoped>
.factEvidence {
  display: flex;
  flex-wrap: wrap;
  gap: 0.25em 0.65em;
  margin-top: 0.35em;
}

.factEvidence q {
  flex-basis: 100%;
}
</style>
