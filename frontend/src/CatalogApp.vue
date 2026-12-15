<script setup>
import { computed, defineAsyncComponent, nextTick, ref } from 'vue'
import { CalendarDays, ChevronDown, List, MapPin, Search, SlidersHorizontal } from '@lucide/vue'
import { defaults, useCatalog } from './catalog'
import FilterDialog from './FilterDialog.vue'
import ListingTile from './ListingTile.vue'

const CatalogMap = defineAsyncComponent(() => import('./CatalogMap.vue'))
const catalog = useCatalog()
const dialog = ref(null)
const onMap = ref(false)
const filters = computed(() => catalog.filters)
const selected = computed(() => filters.value.rental_type === 'monthly' || searchSummary.value || hasPrice.value || filters.value.rooms
    || filters.value.amenity.length || filters.value.min_rating)
const hasPrice = computed(() => filters.value.min_rate !== '' || filters.value.max_rate !== '')
const date = new Intl.DateTimeFormat('ru', { day: 'numeric', month: 'short', timeZone: 'UTC' })
const dates = computed(() => filters.value.start_date
    ? date.formatRange(new Date(filters.value.start_date), new Date(filters.value.end_date)) : '')
const searchSummary = computed(() => [filters.value.district, dates.value].filter(Boolean).join(', '))
const quick = computed(() => [
    ['price', filters.value.rental_type === 'monthly' ? 'Цена за месяц' : 'Цена за ночь', hasPrice.value],
    ['rooms', 'Комнаты', filters.value.rooms],
    ['amenity', 'Удобства', filters.value.amenity.length],
])

function apply(values) {
    onMap.value = false
    catalog.filters = values
    catalog.load()
}

async function select(id) {
    onMap.value = false
    await nextTick()
    const tile = document.getElementById('listing-' + id)
    tile?.focus()
    tile?.scrollIntoView({ block: 'center' })
}

if (!catalog.items.length) catalog.load()
</script>

<template>
    <Teleport to="#catalog-search">
            <button class="search" @click="dialog.open('search')">
                <span class="desktop"><MapPin />{{ filters.district || 'Все районы' }}</span>
                <span class="desktop"><CalendarDays />{{ dates || 'Даты поездки' }}</span>
                <span class="mobile">{{ searchSummary || 'Район и даты' }}</span>
                <span class="search-icon"><Search /></span>
            </button>
    </Teleport>
    <section>
        <h1>Жильё в Омске</h1>
        <div class="toolbar">
            <button v-for="[key, label, active] in quick" :key="key" class="desktop"
                :class="{ active }" @click="dialog.open(key)">
                {{ label }}<ChevronDown :size="16" />
            </button>
            <button :class="{ active: selected }" @click="dialog.open('all')">
                <SlidersHorizontal />Фильтры
            </button>
            <button v-if="selected" class="plain reset" @click="apply(defaults())">Сбросить</button>
            <button v-if="catalog.points.length" class="map-button toggle" @click="onMap = !onMap">
                <template v-if="onMap"><List />Списком</template>
                <template v-else><MapPin />На карте</template>
            </button>
        </div>
        <FilterDialog ref="dialog" @apply="apply" />
        <template v-if="onMap">
            <CatalogMap :points="catalog.points" :kind="filters.rental_type" @select="select" />
            <p v-if="catalog.points.length < catalog.items.length">Часть объявлений без координат видна только в списке.</p>
        </template>
        <section v-else-if="catalog.items.length" class="results" aria-label="Результаты поиска">
            <ListingTile v-for="item in catalog.items" :key="item.id" :item="item" :kind="filters.rental_type" />
        </section>
        <div v-if="catalog.loading" class="status" role="status">Загружаем объявления…</div>
        <div v-else-if="catalog.error" class="status" role="alert">
            <h2>{{ catalog.error }}</h2>
            <button @click="catalog.load(!!catalog.cursor)">Повторить</button>
        </div>
        <div v-else-if="!catalog.items.length" class="status" role="status">
            <h2>Ничего не найдено</h2>
            <button @click="dialog.open('all')">Изменить фильтры</button>
        </div>
        <button v-else-if="catalog.cursor && !onMap" class="more" @click="catalog.load(true)">Показать ещё</button>
    </section>
</template>
