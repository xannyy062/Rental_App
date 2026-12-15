<script setup>
import { computed, defineAsyncComponent, nextTick, ref } from 'vue'
import { CalendarDays, ChevronDown, List, Map as MapIcon, MapPin, Search, SlidersHorizontal } from '@lucide/vue'
import { defaults, useCatalog } from './catalog'
import FilterDialog from './FilterDialog.vue'
import ListingTile from './ListingTile.vue'

const CatalogMap = defineAsyncComponent(() => import('./CatalogMap.vue'))
const catalog = useCatalog()
const dialog = ref(null)
const onMap = ref(false)
const filters = computed(() => catalog.filters)
const selected = computed(() => searchSummary.value || hasPrice.value || filters.value.rooms
    || filters.value.amenity.length || filters.value.min_rating)
const hasPrice = computed(() => filters.value.min_rate !== '' || filters.value.max_rate !== '')
const date = new Intl.DateTimeFormat('ru', { day: 'numeric', month: 'short', timeZone: 'UTC' })
const dates = computed(() => filters.value.start_date
    ? date.formatRange(new Date(filters.value.start_date), new Date(filters.value.end_date)) : '')
const searchSummary = computed(() => [filters.value.district, dates.value].filter(Boolean).join(', '))
const quick = computed(() => [
    ['price', 'Цена за ночь', hasPrice.value],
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

catalog.load()
</script>

<template>
    <header>
        <nav class="wrap row" aria-label="Каталог">
            <a class="brand" href="./" aria-label="Rental App — в начало каталога">
                <svg width="37" height="37" viewBox="0 0 40 40" fill="currentColor" aria-hidden="true">
                    <path d="M3 17q0-2 2-3.6L17 4q3-2.4 6 0l12 9.4q2 1.6 2 3.6v15q0 4-4 4h-9V23a4 4 0 0 0-8 0v13H7q-4 0-4-4Z"/>
                </svg>Rental App
            </a>
            <button class="search" @click="dialog.open('search')">
                <span class="desktop"><MapPin />{{ filters.district || 'Все районы' }}</span>
                <span class="desktop"><CalendarDays />{{ dates || 'Даты поездки' }}</span>
                <span class="mobile">{{ searchSummary || 'Район и даты' }}</span>
                <span class="search-icon"><Search /></span>
            </button>
        </nav>
    </header>
    <main class="wrap">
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
            <button v-if="catalog.points.length" class="primary toggle" @click="onMap = !onMap">
                <template v-if="onMap"><List />Списком</template>
                <template v-else><MapIcon />На карте</template>
            </button>
        </div>
        <FilterDialog ref="dialog" @apply="apply" />
        <template v-if="onMap">
            <CatalogMap :points="catalog.points" @select="select" />
            <p v-if="catalog.points.length < catalog.items.length">Часть объявлений без координат видна только в списке.</p>
        </template>
        <section v-else-if="catalog.items.length" class="results" aria-label="Результаты поиска">
            <ListingTile v-for="item in catalog.items" :key="item.id" :item="item" />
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
    </main>
</template>
