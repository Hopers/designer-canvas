// Stand-in for '@hermes/plugin-sdk' with just what the canvas plugins import.
// Atoms read from window.__test so a test can move the "focused chat" and its profile.
export const ROUTES_AREA = 'routes'
export const SIDEBAR_NAV_AREA = 'sidebar.nav'
export const PALETTE_AREA = 'palette'

const atom = (read) => ({ get: read })

export const host = {
  state: {
    focusedSessionId: atom(() => window.__test.focusedSessionId || null),
    activeSessionId: atom(() => window.__test.activeSessionId || null),
    profile: atom(() => window.__test.profile || ''),
  },
  navigate: (path) => { (window.__test.navigated = window.__test.navigated || []).push(path) },
}
