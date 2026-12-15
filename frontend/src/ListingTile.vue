<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { ImageOff } from '@lucide/vue'
import { getDetails } from './api'
import { price } from './catalog'

const props = defineProps({ kind: String, item: { type: Object, required: true } })
const photo = ref('')
const missing = ref(false)
const tile = ref(null)
const controller = new AbortController()
const observer = new IntersectionObserver(async entries => {
    if (!entries.some(entry => entry.isIntersecting)) return
    observer.disconnect()
    const { item } = props
    try {
        const data = item.photo_ids ? item : await getDetails(item.id, controller.signal)
        const id = data.photo_ids?.[0]
        if (id && data.id === item.id) photo.value = '/v1/listings/' + item.id + '/photos/' + id
        else missing.value = true
    } catch {
        missing.value = true
    }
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
        <div class="photo">
            <template v-if="missing"><ImageOff :size="23" />Нет фото</template>
            <img v-else-if="photo" :src="photo" :alt="'Жильё по адресу ' + item.address" @error="missing = true">
        </div>
        <h2><RouterLink :to="{ path: '/housing/' + item.id, query: { tariff: kind } }">{{ item.address }}</RouterLink></h2>
        <div class="meta">{{ item.district }} · {{ item.rooms }} {{ rooms[plural.select(item.rooms)] }}</div>
        <div v-if="price(item, kind)" class="price"><strong>{{ price(item, kind) }}</strong> за {{ kind === 'monthly' ? 'месяц' : 'ночь' }}</div>
        <div v-else>Цена не указана</div>
    </article>
</template>
