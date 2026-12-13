const TOKEN_KEY = 'agybot_jwt_token'

export function getToken(): string {
  return localStorage.getItem(TOKEN_KEY) || ''
}

export function setToken(token: string): void {
  if (token) localStorage.setItem(TOKEN_KEY, token)
  else localStorage.removeItem(TOKEN_KEY)
}

let unauthorizedHandler: (() => void) | null = null
export function onUnauthorized(fn: () => void): void {
  unauthorizedHandler = fn
}

export async function apiFetch<T = any>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken()
  const headers = new Headers(init.headers || {})
  if (!headers.has('Content-Type') && init.body && typeof init.body === 'string') {
    headers.set('Content-Type', 'application/json')
  }
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  const res = await fetch(path, { ...init, headers })
  if (res.status === 401) {
    if (path !== '/api/auth/login') {
      setToken('')
      unauthorizedHandler?.()
    }
    const errBody = await res.json().catch(() => ({}))
    throw new Error(errBody.detail || 'Yetkisiz erişim (401)')
  }
  if (!res.ok) {
    const errBody = await res.json().catch(() => ({}))
    throw new Error(errBody.detail || `İstek başarısız (${res.status})`)
  }
  return res.json() as Promise<T>
}

function sleepAbortable(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) {
      resolve()
      return
    }
    const timer = window.setTimeout(() => {
      signal.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    const onAbort = () => {
      window.clearTimeout(timer)
      resolve()
    }
    signal.addEventListener('abort', onAbort, { once: true })
  })
}

export function streamChatEvents(
  chatId: string,
  onEvent: (ev: any) => void,
  onEnd?: () => void,
  onError?: (err: Error) => void,
  onStatusChange?: (state: 'connected' | 'reconnecting') => void,
): AbortController {
  const ctrl = new AbortController()
  const STALE_TIMEOUT_MS = 18000

  ;(async () => {
    let attempt = 0
    let terminalReceived = false

    while (!ctrl.signal.aborted && !terminalReceived) {
      const token = getToken()
      if (!token) {
        onEnd?.()
        return
      }

      const attemptCtrl = new AbortController()
      const forwardAbort = () => attemptCtrl.abort()
      ctrl.signal.addEventListener('abort', forwardAbort, { once: true })

      let staleTimer: number | null = null
      let abortedByWatchdog = false
      const armWatchdog = () => {
        if (staleTimer !== null) window.clearTimeout(staleTimer)
        staleTimer = window.setTimeout(() => {
          abortedByWatchdog = true
          attemptCtrl.abort()
        }, STALE_TIMEOUT_MS)
      }
      const clearWatchdog = () => {
        if (staleTimer !== null) {
          window.clearTimeout(staleTimer)
          staleTimer = null
        }
      }

      try {
        if (attempt > 0) {
          onStatusChange?.('reconnecting')
        }
        armWatchdog()

        const res = await fetch(`/api/chats/${encodeURIComponent(chatId)}/stream`, {
          method: 'GET',
          cache: 'no-store',
          headers: {
            Authorization: `Bearer ${token}`,
            Accept: 'text/event-stream',
            'Cache-Control': 'no-cache',
          },
          signal: attemptCtrl.signal,
        })

        if (res.status === 401) {
          clearWatchdog()
          setToken('')
          unauthorizedHandler?.()
          onError?.(new Error('Oturum süresi doldu'))
          return
        }
        if (res.status === 404) {
          clearWatchdog()
          onEnd?.()
          return
        }
        if (!res.ok || !res.body) {
          throw new Error(`Akış bağlantısı kurulamadı (${res.status})`)
        }

        attempt = 0
        onStatusChange?.('connected')

        const reader = res.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ''

        while (!ctrl.signal.aborted && !terminalReceived) {
          armWatchdog()
          const { done, value } = await reader.read()
          if (done) break
          armWatchdog()

          buffer += decoder.decode(value, { stream: true })
          const chunks = buffer.split(/\r?\n\r?\n/)
          buffer = chunks.pop() || ''

          for (const chunk of chunks) {
            for (const line of chunk.split(/\r?\n/)) {
              if (!line.startsWith('data:')) continue
              const raw = line.slice(5).trim()
              if (!raw) continue
              try {
                const parsed = JSON.parse(raw)
                if (parsed?.type === 'done' || parsed?.type === 'error' || parsed?.type === 'idle') {
                  terminalReceived = true
                }
                onEvent(parsed)
              } catch {
                // ignore malformed keepalive frame
              }
            }
          }
        }

        try {
          reader.releaseLock()
        } catch {
          // ignore
        }
      } catch (err: any) {
        if (ctrl.signal.aborted) {
          clearWatchdog()
          ctrl.signal.removeEventListener('abort', forwardAbort)
          return
        }
        if (!abortedByWatchdog && err?.name === 'AbortError') {
          clearWatchdog()
          ctrl.signal.removeEventListener('abort', forwardAbort)
          return
        }
        // Transient network / HTTP2 / watchdog timeout — auto-reconnect below
      } finally {
        clearWatchdog()
        ctrl.signal.removeEventListener('abort', forwardAbort)
      }

      if (terminalReceived || ctrl.signal.aborted) break

      attempt += 1
      onStatusChange?.('reconnecting')
      const delayMs = abortedByWatchdog ? 350 : Math.min(4000, 600 * attempt)
      await sleepAbortable(delayMs, ctrl.signal)
    }

    if (!ctrl.signal.aborted) {
      onEnd?.()
    }
  })()

  return ctrl
}

export interface UploadProgressInfo {
  loaded: number
  total: number
  percent: number
}

export function uploadTempMedia(
  file: File,
  onProgress?: (info: UploadProgressInfo) => void,
): { promise: Promise<any>; abort: () => void } {
  const xhr = new XMLHttpRequest()
  const promise = new Promise<any>((resolve, reject) => {
    xhr.open('POST', '/api/uploads', true)
    const token = getToken()
    if (token) {
      xhr.setRequestHeader('Authorization', `Bearer ${token}`)
    }

    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable && ev.total > 0) {
        onProgress?.({
          loaded: ev.loaded,
          total: ev.total,
          percent: Math.min(100, Math.round((ev.loaded / ev.total) * 100)),
        })
      }
    }

    xhr.onload = () => {
      let parsed: any = {}
      try {
        parsed = JSON.parse(xhr.responseText || '{}')
      } catch {
        parsed = {}
      }
      if (xhr.status === 401) {
        setToken('')
        unauthorizedHandler?.()
        reject(new Error(parsed.detail || 'Oturum süresi doldu'))
        return
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(parsed.upload)
      } else {
        reject(new Error(parsed.detail || `Yükleme hatası (${xhr.status})`))
      }
    }

    xhr.onerror = () => reject(new Error('Ağ hatası nedeniyle dosya yüklenemedi'))
    xhr.onabort = () => reject(new Error('Yükleme iptal edildi'))

    const form = new FormData()
    form.append('file', file, file.name)
    xhr.send(form)
  })

  return {
    promise,
    abort: () => xhr.abort(),
  }
}

export function streamGlobalEvents(
  onEvent: (ev: any) => void,
  onReconnect?: () => void,
): AbortController {
  const ctrl = new AbortController()
  const STALE_TIMEOUT_MS = 28000

  ;(async () => {
    let attempt = 0
    let connectedOnce = false
    while (!ctrl.signal.aborted) {
      const token = getToken()
      if (!token) break

      const attemptCtrl = new AbortController()
      const forwardAbort = () => attemptCtrl.abort()
      ctrl.signal.addEventListener('abort', forwardAbort, { once: true })

      let staleTimer: number | null = null
      let abortedByWatchdog = false
      const armWatchdog = () => {
        if (staleTimer !== null) window.clearTimeout(staleTimer)
        staleTimer = window.setTimeout(() => {
          abortedByWatchdog = true
          attemptCtrl.abort()
        }, STALE_TIMEOUT_MS)
      }
      const clearWatchdog = () => {
        if (staleTimer !== null) {
          window.clearTimeout(staleTimer)
          staleTimer = null
        }
      }

      try {
        armWatchdog()
        const res = await fetch('/api/events', {
          method: 'GET',
          cache: 'no-store',
          headers: {
            Authorization: `Bearer ${token}`,
            Accept: 'text/event-stream',
            'Cache-Control': 'no-cache',
          },
          signal: attemptCtrl.signal,
        })
        if (res.status === 401) {
          clearWatchdog()
          setToken('')
          unauthorizedHandler?.()
          break
        }
        if (!res.ok || !res.body) {
          throw new Error(`Global stream HTTP ${res.status}`)
        }
        if (connectedOnce) onReconnect?.()
        connectedOnce = true
        attempt = 0

        const reader = res.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ''

        while (!ctrl.signal.aborted) {
          armWatchdog()
          const { done, value } = await reader.read()
          if (done) break
          armWatchdog()
          buffer += decoder.decode(value, { stream: true })
          const chunks = buffer.split(/\r?\n\r?\n/)
          buffer = chunks.pop() || ''
          for (const chunk of chunks) {
            for (const line of chunk.split(/\r?\n/)) {
              if (!line.startsWith('data:')) continue
              const raw = line.slice(5).trim()
              if (!raw) continue
              try {
                onEvent(JSON.parse(raw))
              } catch {
                // ignore malformed frame
              }
            }
          }
        }
        try {
          reader.releaseLock()
        } catch {
          // ignore
        }
      } catch (err: any) {
        if (ctrl.signal.aborted) {
          clearWatchdog()
          ctrl.signal.removeEventListener('abort', forwardAbort)
          break
        }
        if (!abortedByWatchdog && err?.name === 'AbortError') {
          clearWatchdog()
          ctrl.signal.removeEventListener('abort', forwardAbort)
          break
        }
      } finally {
        clearWatchdog()
        ctrl.signal.removeEventListener('abort', forwardAbort)
      }
      if (ctrl.signal.aborted) break
      attempt += 1
      await sleepAbortable(abortedByWatchdog ? 500 : Math.min(5000, 1000 * attempt), ctrl.signal)
    }
  })()

  return ctrl
}
