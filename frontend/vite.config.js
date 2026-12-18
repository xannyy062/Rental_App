import { readFileSync } from 'node:fs'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { parse } from 'yaml'

// Keep only reachable response schemas, without request examples or credentials.
const spec = parse(readFileSync(new URL('../docs/api/openapi.yaml', import.meta.url), 'utf8'),
    { maxAliasCount: -1, merge: true })
const schemas = {}
const responses = {}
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
for (const [path, methods] of Object.entries(spec.paths)) {
    for (const [method, operation] of Object.entries(methods)) {
        for (const [code, reply] of Object.entries(operation.responses)) {
            const schema = reply.content?.['application/json']?.schema
            if (code.startsWith('2') && schema) {
                responses[method.toUpperCase() + ' ' + path.replaceAll(/\{[^}]+\}/g, '{}')] = schema
                collect(schema)
            }
        }
    }
}

export default defineConfig({
    plugins: [vue()],
    server: { host: '127.0.0.1', strictPort: true, proxy: { '/v1': 'http://127.0.0.1:8080' } },
    define: { __CONTRACT__: { responses, components: { schemas } } },
    test: { include: ['tests/**/*.test.js'] },
})
