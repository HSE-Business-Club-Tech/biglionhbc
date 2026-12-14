interface TelegramWebApp {
  initData: string
  colorScheme: 'light' | 'dark'
  ready: () => void
  expand: () => void
  setHeaderColor?: (color: string) => void
  setBackgroundColor?: (color: string) => void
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
    app?.setHeaderColor?.('#0d1321')
    app?.setBackgroundColor?.('#0d1321')
  }
  applyTheme()
  app?.onEvent('themeChanged', applyTheme)
  app?.ready()
  app?.expand()
  return () => app?.offEvent('themeChanged', applyTheme)
}
