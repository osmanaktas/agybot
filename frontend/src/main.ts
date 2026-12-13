import { createApp } from 'vue'
import App from './App.vue'
import './style.css'
import { initUiScale } from './fontScale'
import { initLocale } from './i18n'

initLocale()
initUiScale()
createApp(App).mount('#app')
