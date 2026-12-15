<script setup>
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { account, login, logout, request, post } from './api'
import { useTask } from './shared'
import ReviewsList from './ReviewsList.vue'

const router = useRouter()
const route = useRoute()
const register = route.path === '/register'
const fields = ref({ display_name: '', phone: '', email: '', password: '' })
const { busy, error, run } = useTask()
onMounted(() => {
    if (account.value) run(async () => { account.value = await request('accounts/me') })
})
function submit() {
    run(async () => {
        if (register) await post('accounts', fields.value)
        const { email, password } = fields.value
        await login({ email, password })
        const next = route.query.next
        await router.replace(typeof next === 'string' && /^\/(?![/\\])/.test(next) ? next : '/profile')
    })
}
</script>
<template>
    <section class="narrow stack">
        <template v-if="account">
            <h1>{{ account.display_name }}</h1>
            <p>{{ account.email }} · {{ account.phone }}</p>
            <p v-if="account.status === 'BLOCKED'">Профиль заблокирован. Доступны ранее подтверждённые сделки и жалобы.</p>
            <RouterLink v-else-if="account.is_moderator" class="action" to="/moderation">Модерация</RouterLink>
            <RouterLink to="/bookings" class="action">Мои брони</RouterLink>
            <RouterLink v-if="account.status === 'ACTIVE'" to="/owner" class="action">Моё жильё</RouterLink>
            <RouterLink to="/notifications" class="action">Уведомления</RouterLink>
            <button :disabled="busy" @click="run(async () => { await logout(); router.replace('/') })">Выйти</button>
            <ReviewsList :path="'accounts/' + account.id + '/reviews'" title="Отзывы обо мне" />
        </template>
        <form v-else @submit.prevent="submit">
            <h1>{{ register ? 'Регистрация' : 'Вход' }}</h1>
            <template v-if="register">
                <label>Имя<input v-model.trim="fields.display_name" required maxlength="100" autocomplete="name"></label>
                <label>Телефон<input v-model.trim="fields.phone" type="tel" required minlength="3" maxlength="32" autocomplete="tel"></label>
            </template>
            <label>Электронная почта<input v-model.trim="fields.email" type="email" required autocomplete="email"></label>
            <label>Пароль<input v-model="fields.password" type="password" required :minlength="register ? 12 : 1"
                maxlength="128" :autocomplete="register ? 'new-password' : 'current-password'"></label>
            <p v-if="register">Минимум 12 символов. Для учебных писем используйте адрес на example.net.</p>
            <button class="primary" :disabled="busy">{{ register ? 'Зарегистрироваться' : 'Войти' }}</button>
            <RouterLink :to="{ path: register ? '/login' : '/register', query: route.query }">
                {{ register ? 'Уже есть профиль? Войти' : 'Создать профиль' }}
            </RouterLink>
        </form>
        <TaskState :busy="busy" :error="error" />
    </section>
</template>
