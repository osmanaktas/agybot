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

export function streamChatEvents(
  chatId: string,
  onEvent: (ev: any) => void,
  onEnd?: () => void,
  onError?: (err: Error) => void,
): AbortController {
  const ctrl = new AbortController()
  const token = getToken()

  ;(async () => {
    try {
      const res = await fetch(`/api/chats/${encodeURIComponent(chatId)}/stream`, {
        method: 'GET',
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: 'text/event-stream',
        },
        signal: ctrl.signal,
      })
      if (res.status === 401) {
        setToken('')
        unauthorizedHandler?.()
        throw new Error('Oturum süresi doldu')
      }
      if (!res.ok || !res.body) {
        throw new Error(`Akış bağlantısı kurulamadı (${res.status})`)
      }

      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''

      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        const chunks = buffer.split('\n\n')
        buffer = chunks.pop() || ''

        for (const chunk of chunks) {
          for (const line of chunk.split('\n')) {
            if (!line.startsWith('data:')) continue
            const raw = line.slice(5).trim()
            if (!raw) continue
            try {
              const parsed = JSON.parse(raw)
              onEvent(parsed)
            } catch {
              // ignore malformed keepalive
            }
          }
        }
      }
      onEnd?.()
    } catch (err: any) {
      if (err?.name === 'AbortError') return
      onError?.(err instanceof Error ? err : new Error(String(err)))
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

  ;(async () => {
    let attempt = 0
    while (!ctrl.signal.aborted) {
      const token = getToken()
      if (!token) break
      try {
        const res = await fetch('/api/events', {
          method: 'GET',
          headers: {
            Authorization: `Bearer ${token}`,
            Accept: 'text/event-stream',
          },
          signal: ctrl.signal,
        })
        if (res.status === 401) {
          setToken('')
          unauthorizedHandler?.()
          break
        }
        if (!res.ok || !res.body) {
          throw new Error(`Global stream HTTP ${res.status}`)
        }
        if (attempt > 0) onReconnect?.()
        attempt = 0

        const reader = res.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ''

        while (!ctrl.signal.aborted) {
          const { done, value } = await reader.read()
          if (done) break
          buffer += decoder.decode(value, { stream: true })
          const chunks = buffer.split('\n\n')
          buffer = chunks.pop() || ''
          for (const chunk of chunks) {
            for (const line of chunk.split('\n')) {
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
      } catch (err: any) {
        if (err?.name === 'AbortError' || ctrl.signal.aborted) break
      }
      attempt += 1
      await new Promise((r) => setTimeout(r, Math.min(5000, 1000 * attempt)))
    }
  })()

  return ctrl
}
