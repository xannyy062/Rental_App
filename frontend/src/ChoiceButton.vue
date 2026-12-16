<script setup>
import { computed } from 'vue'
import { Bookmark } from '@lucide/vue'
import { useCatalog } from './catalog'

const props = defineProps({ item: { type: Object, required: true }, compact: Boolean })
const catalog = useCatalog()
const selected = computed(() => catalog.selection.some(row => row.id === props.item.id))
const label = computed(() => selected.value ? 'В моём выборе' : 'В мой выбор')
const full = computed(() => !selected.value && catalog.selection.length >= 3)
</script>
<template>
    <button :class="['bookmark', { compactMark: compact }]" :aria-pressed="selected"
        :title="full ? 'В подборке три квартиры. Открыть подборку' : label"
        :aria-label="full ? 'Подборка заполнена. Открыть мой выбор' : label + ' · ' + item.address"
        @click="full ? $router.push('/compare') : catalog.toggle(item)">
        <Bookmark /><template v-if="!compact">{{ full ? 'Открыть мой выбор' : label }}</template>
    </button>
</template>
