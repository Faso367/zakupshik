const internalOrigin = 'https://goulash.invalid'

export function sessionReturnTo(value: unknown): string {
  if (typeof value !== 'string' || !value.startsWith('/') || value.startsWith('//')
    || /[\u0000-\u0020\u007f]/.test(value)) return '/'

  const path = value.split(/[?#]/, 1)[0]!
  if (path.includes('\\') || /%2f|%5c/i.test(path)) return '/'

  const url = new URL(value, internalOrigin)
  let pathname: string
  try {
    pathname = decodeURIComponent(url.pathname)
  } catch {
    return '/'
  }
  if (url.origin !== internalOrigin || /^(?:\/login\/?$|\/api(?:\/|$))/i.test(pathname)
    || pathname.startsWith('//') || /[\u0000-\u001f\u007f]/.test(pathname)) return '/'

  return `${url.pathname}${url.search}${url.hash}`
}

export function sessionLoginLocation(returnTo: string) {
  return { path: '/login', query: { returnTo: sessionReturnTo(returnTo) } }
}
