<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { price } from './catalog'

const props = defineProps({ kind: String, points: { type: Array, required: true } })
const emit = defineEmits(['select'])
const container = ref(null)
const failed = ref(false)
let map

onMounted(() => {
    const motion = !window.matchMedia('(prefers-reduced-motion: reduce)').matches
    map = L.map(container.value, {
        zoomControl: false, zoomAnimation: motion, fadeAnimation: motion, markerZoomAnimation: motion,
    })
    L.control.zoom({ zoomInTitle: 'Приблизить', zoomOutTitle: 'Отдалить' }).addTo(map)
    const groups = new Map()
    for (const item of props.points) {
        const coords = [item.latitude, item.longitude]
        const key = coords.join(',')
        if (!groups.has(key)) groups.set(key, { coords, items: [] })
        groups.get(key).items.push(item)
    }
    const bounds = L.latLngBounds([])
    const pins = []
    for (const { coords, items } of groups.values()) {
        bounds.extend(coords)
        const popup = document.createElement('div')
        for (const item of items) {
            const button = document.createElement('button')
            button.textContent = item.address + ' · ' + price(item, props.kind)
            button.onclick = () => emit('select', item.id)
            popup.append(button)
        }
        const label = items.length > 1 ? String(items.length) : price(items[0], props.kind) || '•'
        const icon = L.divIcon({ className: 'pin', html: label, iconSize: [88, 44] })
        const marker = L.marker(coords, { icon, title: items[0].address }).addTo(map)
            .bindPopup(popup, { maxHeight: 180 })
        const line = L.polyline([], { color: '#533aca', weight: 2, interactive: false }).addTo(map)
        pins.push({ marker, line, coords })
    }
    map.fitBounds(bounds, { padding: [55, 55], maxZoom: 15 })
    // Offset overlapping price labels, keeping the exact point at the end of the leader.
    function arrange() {
        const used = []
        for (const { marker, line, coords } of pins) {
            const point = map.latLngToLayerPoint(coords)
            let label = point
            let i = 0
            while (used.some(p => Math.abs(label.x - p.x) < 92 && Math.abs(label.y - p.y) < 48)) {
                i++
                const offset = Math.ceil(i / 2) * (i % 2 ? -50 : 50)
                label = point.add([0, offset])
            }
            used.push(label)
            const position = i ? map.layerPointToLatLng(label) : coords
            marker.setLatLng(position)
            line.setLatLngs(i ? [coords, position] : [])
        }
    }
    arrange()
    map.on('zoomend', arrange)
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 19,
        attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    }).on('tileerror', () => { failed.value = true }).addTo(map)
})
onUnmounted(() => map?.remove())
</script>

<template>
    <p v-if="failed" role="status">Карта загрузилась не полностью. Объявления доступны в списке.</p>
    <div ref="container" class="map" aria-label="Объявления на карте Омска"></div>
</template>
