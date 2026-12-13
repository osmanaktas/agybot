import { createApp } from 'vue'
import App from './App.vue'
import './style.css'
import { initUiScale } from './fontScale'

initUiScale()
createApp(App).mount('#app')
