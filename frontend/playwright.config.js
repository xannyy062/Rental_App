import { defineConfig } from '@playwright/test'

export default defineConfig({
    testDir: 'tests',
    testMatch: '**/*.spec.js',
    outputDir: '../tmp/playwright',
    use: { baseURL: 'http://127.0.0.1:5173', locale: 'ru-RU', channel: process.env.BROWSER_CHANNEL },
    projects: [
        { name: 'desktop', use: { viewport: { width: 1440, height: 960 } } },
        { name: 'mobile', use: { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true } },
    ],
})
