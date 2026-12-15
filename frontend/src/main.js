import { createApp } from 'vue'
import { createPinia } from 'pinia'
import PrimeVue from 'primevue/config'
import '@fontsource-variable/manrope'
import './style.css'
import CatalogApp from './CatalogApp.vue'

createApp(CatalogApp).use(createPinia()).use(PrimeVue, { unstyled: true }).mount('#app')
