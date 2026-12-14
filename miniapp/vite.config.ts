import path from 'path'
import { createHmac } from 'node:crypto'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import type { Plugin } from 'vite'
import { inspectAttr } from 'kimi-plugin-inspect-react'

const PREVIEW_TOKEN = 'biglion-miniapp-preview-only'

function previewInitData() {
  const fields: Record<string, string> = {
    query_id: 'local-preview',
    auth_date: String(Math.floor(Date.now() / 1000)),
    user: JSON.stringify({ id: 42, first_name: 'Иван', username: 'ivan' }),
  }
  const dataCheck = Object.keys(fields).sort().map((key) => `${key}=${fields[key]}`).join('\n')
  const secret = createHmac('sha256', 'WebAppData').update(PREVIEW_TOKEN).digest()
  fields.hash = createHmac('sha256', secret).update(dataCheck).digest('hex')
  return new URLSearchParams(fields).toString()
}

function telegramPreview(): Plugin {
  return {
    name: 'biglion-telegram-preview',
    apply: 'serve',
    transformIndexHtml(html) {
      const initData = JSON.stringify(previewInitData())
      const script = `<script>(function(){var real=window.Telegram&&window.Telegram.WebApp;window.Telegram=window.Telegram||{};window.Telegram.WebApp=Object.assign({},real,{initData:real&&real.initData?real.initData:${initData},colorScheme:(real&&real.colorScheme)||'light',ready:(real&&real.ready)||function(){},expand:(real&&real.expand)||function(){},onEvent:(real&&real.onEvent)||function(){},offEvent:(real&&real.offEvent)||function(){}});})();</script>`
      return html.replace('</head>', `${script}</head>`)
    },
  }
}

export default defineConfig({
  base: './',
  plugins: [inspectAttr(), react(), telegramPreview()],
  server: {
    host: '0.0.0.0',
    port: 7100,
    proxy: {
      '/api/mini': {
        target: process.env.MINIAPP_API_TARGET || 'http://127.0.0.1:8081',
        changeOrigin: false,
      },
    },
  },
  preview: {
    host: '0.0.0.0',
    port: 7100,
    proxy: {
      '/api/mini': {
        target: process.env.MINIAPP_API_TARGET || 'http://127.0.0.1:8081',
        changeOrigin: false,
      },
    },
  },
  build: {
    outDir: path.resolve(__dirname, '../dashboard/mini'),
    emptyOutDir: true,
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
})
