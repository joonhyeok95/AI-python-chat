import { createApp } from 'vue'
import App from './App.vue'
import './style.css'

document.title = import.meta.env.VITE_APP_TITLE ?? 'GSRE'
createApp(App).mount('#app')
