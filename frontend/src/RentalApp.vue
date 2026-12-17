<script setup>
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Menu, X, Search, CalendarDays, MessageCircle, Home, ShieldCheck, UserRound, Bookmark } from '@lucide/vue'
import { account } from './api'
import { useCatalog } from './catalog'
import ChoiceRail from './ChoiceRail.vue'

const catalog = useCatalog()
const route = useRoute()
const router = useRouter()
const expanded = ref(false)
const toggle = ref(null)
watch(() => route.fullPath, () => { expanded.value = false })
watch(account, user => {
    if (!user) {
        catalog.selection = []
        catalog.visited = []
        catalog.trip = null
    }
    if (!user && route.meta.access !== 'public') router.replace({ path: '/login', query: { next: route.fullPath } })
})
function leaveInspection(event) {
    if (!route.path.startsWith('/housing/') || event.target.closest('input, select, .map, dialog')) return
    router.push(route.query.from === 'compare' ? '/compare' : '/')
}
function close() {
    expanded.value = false
    toggle.value.focus()
}
</script>
<template>
    <header @keydown.esc="close">
        <RouterLink class="brand" to="/">
            <svg viewBox="0 0 38 40" fill="none" aria-hidden="true">
                <path d="M3 36V8q0-3 3-3h22q3 0 3 3v28" stroke="currentColor" stroke-width="4" />
                <path d="M8 8 25 1v31L8 39Z" fill="currentColor" stroke="#f6f5f9" stroke-width="1.5" />
                <circle cx="20" cy="20" r="1.8" fill="#fff" />
            </svg>Заходи
        </RouterLink>
        <nav aria-label="Основное меню">
            <RouterLink to="/" :class="{ current: route.path.startsWith('/housing/') }"><Search />Поиск жилья</RouterLink>
            <RouterLink to="/bookings"><CalendarDays />Мои брони</RouterLink>
            <RouterLink to="/chat"><MessageCircle />Сообщения</RouterLink>
            <RouterLink v-if="!account" to="/owner/new"><Home />Сдать жильё</RouterLink>
            <template v-if="account?.status === 'ACTIVE'">
                <RouterLink to="/owner"><Home />Моё жильё</RouterLink>
                <RouterLink v-if="account.is_moderator" to="/moderation"><ShieldCheck />Модерация</RouterLink>
            </template>
        </nav>
        <ChoiceRail />
        <RouterLink to="/compare" class="compact" :aria-label="'Мой выбор · ' + catalog.selection.length"><Bookmark />{{ catalog.selection.length }}</RouterLink>
        <div class="userbar">
            <RouterLink :to="account ? '/profile' : '/login'"><UserRound />{{ account ? 'Кабинет' : 'Войти' }}</RouterLink>
            <button ref="toggle" class="plain" aria-label="Меню" :aria-expanded="expanded"
                @click="expanded = !expanded"><X v-if="expanded" /><Menu v-else /></button>
            <div v-if="expanded" class="dropdown" @click="expanded = false">
                <RouterLink to="/">Каталог</RouterLink>
                <template v-if="account">
                    <RouterLink to="/profile">Профиль</RouterLink>
                    <RouterLink to="/bookings">Мои брони</RouterLink>
                    <template v-if="account.status === 'ACTIVE'">
                        <RouterLink to="/owner">Моё жильё</RouterLink>
                        <RouterLink v-if="account.is_moderator" to="/moderation">Модерация</RouterLink>
                    </template>
                    <RouterLink to="/chat">Сообщения</RouterLink>
                    <RouterLink to="/notifications">Уведомления</RouterLink>
                    <RouterLink to="/complaints">Мои жалобы</RouterLink>
                </template>
                <template v-else>
                    <RouterLink to="/owner/new">Сдать жильё</RouterLink>
                    <RouterLink to="/login">Войти</RouterLink>
                    <RouterLink to="/register">Регистрация</RouterLink>
                </template>
            </div>
        </div>
    </header>
    <main tabindex="-1" @keydown.esc="leaveInspection" @click="expanded = false">
        <RouterView v-if="account || route.meta.access === 'public'" :key="route.fullPath" />
    </main>
</template>
