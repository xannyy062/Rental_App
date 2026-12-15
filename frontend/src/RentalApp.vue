<script setup>
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Menu, MapPin, X } from '@lucide/vue'
import { account } from './api'

const route = useRoute()
const router = useRouter()
const expanded = ref(false)
const toggle = ref(null)
watch(() => route.fullPath, () => { expanded.value = false })
watch(account, user => {
    if (!user && route.meta.access !== 'public') router.replace('/login')
})
function close() {
    expanded.value = false
    toggle.value.focus()
}
</script>
<template>
    <header @keydown.esc="close">
        <nav class="wrap row" aria-label="Основное меню">
            <RouterLink class="brand" to="/">Rental App</RouterLink>
            <span class="city"><MapPin :size="18" /> Омск</span>
            <div class="spacer"></div>
            <div id="catalog-search"></div>
            <RouterLink v-if="account" class="desktop" to="/bookings">Мои брони</RouterLink>
            <RouterLink v-else class="desktop" to="/login">Войти</RouterLink>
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
                    <RouterLink to="/login">Войти</RouterLink>
                    <RouterLink to="/register">Регистрация</RouterLink>
                </template>
            </div>
        </nav>
    </header>
    <main class="wrap" tabindex="-1" @click="expanded = false">
        <RouterView :key="route.fullPath" />
    </main>
</template>
