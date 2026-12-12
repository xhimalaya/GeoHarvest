import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { RouterView } from 'vue-router'
import router from './router'
import './style.css'

const app = createApp(location.pathname.startsWith('/maps/') ? RouterView : App)
app.use(createPinia())
app.use(router)
app.mount('#app')
