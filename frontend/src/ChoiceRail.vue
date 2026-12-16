<script setup>
import { Columns2, X } from '@lucide/vue'
import { price, useCatalog } from './catalog'
import { computed } from 'vue'
import ListingPhoto from './ListingPhoto.vue'

const catalog = useCatalog()
const trip = computed(() => catalog.trip || catalog.filters)
</script>
<template>
    <section class="choices" aria-label="Подборка">
        <h2 class="row">Мой выбор <small>{{ catalog.selection.length }} / 3</small></h2>
        <template v-if="!catalog.selection.length">
            <svg class="illus" viewBox="0 0 192 130" aria-hidden="true">
<defs><filter id="sh"><feDropShadow dx="0" dy="3" stdDeviation="3" flood-color="#28224a" flood-opacity=".11"/></filter>
<pattern id="hatch" width="5" height="4" patternUnits="userSpaceOnUse"><path d="M0 4 5 0" stroke="#6951bd" stroke-width=".8"/></pattern></defs>
<g transform="rotate(-13 85 66)" filter="url(#sh)"><rect x="22" y="21" width="101" height="88" rx="4" fill="white"/><path fill="#ddd7fd" d="M29 28h87v62H29Z"/><circle cx="50" cy="44" r="10" fill="#ffb787"/><path d="M29 65 54 54l35 19v17H29z" fill="#a396ed"/><path d="M29 85 72 66l44 8v16H29Z" fill="#7e6ccc"/></g>
<g transform="rotate(8 108 70)" filter="url(#sh)"><rect x="65" y="17" width="109" height="97" rx="4" fill="#fff"/><path fill="#eeeafe" d="M72 24h95v72H72Z"/><path d="M72 88 103 67h64v29H72Z" fill="#d0c8ff"/>
<g stroke="#46328a" stroke-width="1.4" stroke-linejoin="round"><path d="M109 65V40a15 15 0 0 1 30 0v25Z" fill="#fff"/><path d="M124 25v40m-15-23h30M91 66h70" fill="none"/><path d="M99 81V63q0-7 6-7h34q5 0 5 6v19Z" fill="#a799ef"/><rect x="95" y="68" width="54" height="15" rx="5" fill="#faf8ff"/><path d="M99 84v4m44-4v4M121 69v8m-20 1h41M88 51v28m-5 0h10" fill="none"/><path d="M78 52h20l-5-12H83Z" fill="#ffcc9b"/><path d="m104 59 12 2-2 9-12-2Z" fill="url(#hatch)"/></g></g><path d="M148 12h21v36l-10.5-8-10.5 8Z" fill="#573bd0"/></svg>
            <p class="muted">Отмечайте квартиры закладкой, чтобы сравнить цены и удобства.</p>
        </template>
        <div v-for="item in catalog.selection" :key="item.id" class="picked">
            <RouterLink :to="catalog.housing(item.id, 'compare')">
                <ListingPhoto :item="catalog.details[item.id] || item" mini />
                <span>{{ item.address.replace(/^Омск, /, '').replace('набережная', 'наб.') }}
                    <small>{{ price(catalog.details[item.id] || item, trip.rental_type) || 'Нет тарифа' }}
                        {{ price(catalog.details[item.id] || item, trip.rental_type) ? (trip.rental_type === 'daily' ? '/ ночь' : '/ месяц') : '' }}
                    </small>
                </span>
            </RouterLink>
            <button class="plain" :aria-label="'Убрать из выбора ' + item.address" @click="catalog.toggle(item)"><X /></button>
        </div>
        <RouterLink v-if="catalog.selection.length" to="/compare" class="action">
            <Columns2 />{{ catalog.selection.length > 1 ? 'Сравнить' : 'Мой вариант' }}
        </RouterLink>
    </section>
</template>
