import { createApp, nextTick } from 'vue'
import { createPinia } from 'pinia'
import { createRouter, createWebHistory } from 'vue-router'
import PrimeVue from 'primevue/config'
import '@fontsource-variable/manrope'
import './style.css'
import './screens.css'
import RentalApp from './RentalApp.vue'
import TaskState from './TaskState.vue'
import { useCatalog } from './catalog'
import { account, restore } from './api'

const pages = import.meta.glob(['./*Page.vue', './CatalogApp.vue', './ListingEditor.vue'])
const routes = [
    ['/', 'CatalogApp', 'Жильё в Омске', 'public'],
    ['/compare', 'ComparePage', 'Мой выбор', 'public'],
    ['/housing/:id', 'AccommodationPage', 'Объявление', 'public'],
    ['/login', 'ProfilePage', 'Вход', 'public'],
    ['/register', 'ProfilePage', 'Регистрация', 'public'],
    ['/profile', 'ProfilePage', 'Профиль'],
    ['/bookings', 'RecordsPage', 'Мои брони'],
    ['/bookings/:id', 'BookingPage', 'Бронь'],
    ['/owner', 'RecordsPage', 'Моё жильё', 'active'],
    ['/owner/new', 'ListingEditor', 'Новое объявление', 'active'],
    ['/owner/:id', 'ListingEditor', 'Редактирование', 'active'],
    ['/moderation', 'ModerationPage', 'Модерация', 'moderator'],
    ['/chat', 'RecordsPage', 'Сообщения'],
    ['/chat/:id', 'ChatPage', 'Переписка'],
    ['/notifications', 'RecordsPage', 'Уведомления'],
    ['/complaints', 'RecordsPage', 'Мои жалобы'],
    ['/complaints/:type/:id', 'ComplaintPage', 'Подать жалобу'],
].map(([path, name, title, access]) => ({
    path, component: pages[`./${name}.vue`], meta: { title, access },
}))
const router = createRouter({
    history: createWebHistory(),
    routes: [...routes, { path: '/:pathMatch(.*)*', redirect: '/' }],
    scrollBehavior(to, from, saved) {
        if (to.path === '/') {
            const catalog = useCatalog()
            if (catalog.origin && catalog.items.length) return { top: catalog.origin.top }
        }
        return saved || { top: 0 }
    },
})
router.beforeEach((to, from) => {
    if (to.params.id && !/^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/i.test(to.params.id)) return '/'
    if (to.params.type && !['listing', 'booking', 'account'].includes(to.params.type)) return '/'
    if (from.path === '/' && from.matched.length) {
        const catalog = useCatalog()
        const link = document.activeElement?.closest('.listing-link')
        catalog.origin = { top: window.scrollY, id: link?.closest('article')?.id }
    }
    const user = account.value
    if (to.meta.access !== 'public' && !user) return { path: '/login', query: { next: to.fullPath } }
    if (to.meta.access === 'moderator' && !user.is_moderator) return '/profile'
    if (['moderator', 'active'].includes(to.meta.access) && user.status !== 'ACTIVE') return '/profile'
})
router.afterEach(async to => {
    document.title = to.meta.title + ' — Заходи'
    await nextTick()
    const id = to.path === '/' && useCatalog().origin?.id
    const target = id && document.getElementById(id)?.querySelector('a')
    ;(target || document.querySelector('main'))?.focus({ preventScroll: true })
})
restore().then(() => createApp(RentalApp).component('TaskState', TaskState)
    .use(createPinia()).use(router).use(PrimeVue, { unstyled: true }).mount('#app'))
