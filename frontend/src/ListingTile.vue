<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ChevronRight } from '@lucide/vue'
import { getDetails } from './api'
import { price, useCatalog } from './catalog'
import ChoiceButton from './ChoiceButton.vue'
import ListingPhoto from './ListingPhoto.vue'

const props = defineProps({ item: { type: Object, required: true }, kind: String })
const catalog = useCatalog()
const tile = ref(null)
const index = ref(0)
const details = computed(() => catalog.details[props.item.id])
const failed = ref(false)
const controller = new AbortController()

async function load() {
    failed.value = false
    const id = props.item.id
    try {
        const data = await getDetails(id, controller.signal)
        if (!controller.signal.aborted && data.id === id) catalog.details[id] = data
    } catch { failed.value = true }
}
const observer = new IntersectionObserver(entries => {
    if (!entries.some(entry => entry.isIntersecting)) return
    observer.disconnect()
    if (!details.value) load()
}, { rootMargin: '250px' })
onMounted(() => observer.observe(tile.value))
onUnmounted(() => {
    observer.disconnect()
    controller.abort()
})
const rooms = { one: 'комната', few: 'комнаты', many: 'комнат' }
const plural = new Intl.PluralRules('ru')
</script>
<template>
    <article :id="'listing-' + item.id" ref="tile" tabindex="-1">
        <div class="cover">
            <ListingPhoto v-if="details" :item="details" :index="index" />
            <div v-else-if="failed" class="photo"><button @click="load">Повторить загрузку фото</button></div>
            <div v-else class="photo" aria-label="Загрузка фото"></div>
            <ChoiceButton :item="details || item" compact />
            <button v-if="details?.photo_ids?.length > 1" class="cycle" aria-label="Следующее фото"
                @click="index = (index + 1) % details.photo_ids.length"><ChevronRight /></button>
            <small v-if="catalog.visited.includes(item.id)" class="seen">Смотрели</small>
        </div>
        <div class="caption">
            <h2><RouterLink class="listing-link" :to="catalog.housing(item.id)">{{ item.address.replace(/^Омск, /, '') }}</RouterLink></h2>
            <strong>{{ price(item, kind) || 'Нет цены' }}</strong>
            <small>{{ item.district }} · {{ item.rooms }} {{ rooms[plural.select(item.rooms)] }}</small>
            <small v-if="price(item, kind)">за {{ kind === 'monthly' ? 'месяц' : 'ночь' }}</small>
        </div>
    </article>
</template>
