import { expect, test, vi } from 'vitest'
import { request } from '../src/api'

test('OpenAPI rejects a successful account response missing a required field', async () => {
    const profile = {
        id: '98b48652-5b58-4c45-982b-216b71cd8e30',
        email: 'tenant@example.net', phone: '00000000000',
        display_name: 'Tenant', status: 'ACTIVE', is_moderator: false,
    }
    vi.stubGlobal('fetch', async () => Response.json(profile))
    try {
        await expect(request('accounts/me')).resolves.toEqual(profile)
        delete profile.is_moderator
        await expect(request('accounts/me')).rejects.toThrow('Ответ сервера не соответствует формату API')
    } finally {
        vi.unstubAllGlobals()
    }
})
