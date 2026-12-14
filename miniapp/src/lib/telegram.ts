interface TelegramWebApp {
  initData: string
  colorScheme: 'light' | 'dark'
  ready: () => void
  expand: () => void
  onEvent: (event: string, handler: () => void) => void
  offEvent: (event: string, handler: () => void) => void
}

declare global {
  interface Window {
    Telegram?: { WebApp?: TelegramWebApp }
  }
}

export function getInitData() {
  return window.Telegram?.WebApp?.initData || ''
}

export function initializeTelegram() {
  const app = window.Telegram?.WebApp
  const applyTheme = () => {
    document.documentElement.dataset.theme = app?.colorScheme === 'dark' ? 'dark' : 'light'
  }
  applyTheme()
  app?.onEvent('themeChanged', applyTheme)
  app?.ready()
  app?.expand()
  return () => app?.offEvent('themeChanged', applyTheme)
}
