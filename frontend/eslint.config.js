import js from '@eslint/js'
import vue from 'eslint-plugin-vue'
import globals from 'globals'

export default [
    js.configs.recommended,
    ...vue.configs['flat/essential'],
    { languageOptions: { globals: {
        ...globals.browser, __CATALOG__: 'readonly', __DETAILS__: 'readonly', __AMENITIES__: 'readonly',
    } } },
]
