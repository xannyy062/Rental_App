import { readFileSync } from 'node:fs'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { parse } from 'yaml'

// Only bundle schemas reachable from the three successful JSON responses.
const spec = parse(readFileSync(new URL('../docs/api/openapi.yaml', import.meta.url), 'utf8'),
    { maxAliasCount: -1 })

function responseSchema(path) {
    const schemas = {}
    function collect(node) {
        if (!node || typeof node !== 'object') return
        if (node.$ref) {
            const name = node.$ref.split('/').pop()
            if (!(name in schemas)) {
                schemas[name] = spec.components.schemas[name]
                collect(schemas[name])
            }
        }
        Object.values(node).forEach(collect)
    }
    const schema = spec.paths[path].get.responses[200].content['application/json'].schema
    collect(schema)
    return { ...schema, components: { schemas } }
}

export default defineConfig({
    plugins: [vue()],
    server: { host: '127.0.0.1', strictPort: true, proxy: { '/v1': 'http://127.0.0.1:8080' } },
    define: {
        __CATALOG__: responseSchema('/v1/listings'),
        __DETAILS__: responseSchema('/v1/listings/{id}'),
        __AMENITIES__: responseSchema('/v1/amenities'),
    },
    test: { include: ['tests/**/*.test.js'] },
})
