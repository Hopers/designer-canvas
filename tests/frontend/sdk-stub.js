// Stand-in for '@hermes/plugin-sdk' with just what the canvas plugins import.
// Atoms read from window.__test so a test can move the "focused chat" and its profile.
export const ROUTES_AREA = 'routes'
export const SIDEBAR_NAV_AREA = 'sidebar.nav'
export const PALETTE_AREA = 'palette'

// The host's atoms are listenable: listeners go into one set, and a test fires them all with
// window.__testNotify() after moving window.__test (moving the value alone notifies nobody).
window.__testListeners = new Set()
window.__testNotify = () => { for (const fn of [...window.__testListeners]) fn() }

const atom = (read) => ({
  get: read,
  listen: (fn) => {
    window.__testListeners.add(fn)
    return () => window.__testListeners.delete(fn)
  },
})

export const host = {
  state: {
    focusedSessionId: atom(() => window.__test.focusedSessionId || null),
    activeSessionId: atom(() => window.__test.activeSessionId || null),
    profile: atom(() => window.__test.profile || ''),
  },
  navigate: (path) => { (window.__test.navigated = window.__test.navigated || []).push(path) },
}
