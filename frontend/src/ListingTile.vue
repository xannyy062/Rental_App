<script setup>
import { ref } from 'vue'
import { ChevronRight } from '@lucide/vue'
import { price, useCatalog } from './catalog'
import ChoiceButton from './ChoiceButton.vue'
import ListingPhoto from './ListingPhoto.vue'

defineProps({ item: { type: Object, required: true }, kind: String })
const catalog = useCatalog()
const index = ref(0)
const rooms = { one: 'комната', few: 'комнаты', many: 'комнат' }
const plural = new Intl.PluralRules('ru')
</script>
<template>
    <article :id="'listing-' + item.id" tabindex="-1">
        <div class="cover">
            <ListingPhoto :item="item" :index="index" />
            <ChoiceButton :item="item" compact />
            <template v-if="item.photo_ids?.length > 1">
                <button class="cycle" aria-label="Следующее фото"
                    @click="index = (index + 1) % item.photo_ids.length"><ChevronRight /></button>
                <span class="counter" aria-live="polite">{{ index + 1 }} / {{ item.photo_ids.length }}</span>
            </template>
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
