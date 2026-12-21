// Muses-Canvas 插件 v0.3.0 — 独立插件，服务 muses profile 的画布板，只装在 muses profile 里。
// 与 hermes-canvas 并列、互不共享：REST 走 /api/plugins/muses-canvas/*，由 muses 自己的 plugin host
// 提供（网关按请求上的 ?profile=muses 转发），板目录是 profiles/muses/canvas（与 muses 自己的
// canvas_read / canvas_propose / hooks 同目录）。根 home 里不装任何东西。
// 无 CDN 兜底：通道故障直接报错暴露问题，不静默降级。
// 读板：由 muses 的 agent 半边 canvas_read 直读 state.json，画布没有回传按钮。
// 与 hermes-canvas 1.6.1 的 desktop/plugin.js 同源，两边按需各自演进。
// 入口按 profile 显隐（v0.2.1 起）：侧栏行与命令面板只在 muses 的会话里注册，页面路由常驻。
import { host, ROUTES_AREA, SIDEBAR_NAV_AREA, PALETTE_AREA } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { useEffect, useRef, useState } from 'react'

// 本插件的 REST 命名空间（相对路径，跟随 Webapp 的 base path）。固定，不随 profile 变。
const API = 'api/plugins/muses-canvas/'
// 板主必须是这个 profile 的会话：muses 的 hooks 只给本 profile 的会话附带板面摘要，
// 别的 profile 的焦点会话登记上去没人读，还会挡住真正的板主——所以前端就门控。
const BOARD_PROFILE = 'muses'
// 本插件只装在 muses profile 里：REST 由 muses 自己的 plugin host 提供，网关按请求上的
// ?profile=muses 转发过去。作用域写死在这里、不跟着标签页走（不走 ctx.rest：它按当前选中的
// profile 加作用域，页面开着时切到别的会话就会打错地方）。令牌的键是 ct 而不是 token：
// 网关把 token 当自己的凭据名，转发前会剥掉。
const SCOPE = 'profile=' + BOARD_PROFILE
const TOKEN_KEY = 'ct'
// 某条请求的 query：作用域 + 令牌（+ 可选的附加项）
const query = (token, extra) =>
  [SCOPE, TOKEN_KEY + '=' + encodeURIComponent(token || '')].concat(extra ? [extra] : []).join('&')

function CanvasPage({ ctx }) {
  const [state, setState] = useState('loading')
  const [err, setErr] = useState('')
  const [src, setSrc] = useState('')
  // 板主登记状态：'' 未绑定 / 'linked' 已绑定 / 'foreign' 焦点会话属于别的 profile
  const [bound, setBound] = useState('')
  const frameRef = useRef(null)
  const tokenRef = useRef('')
  const linkedRef = useRef('')

  // 焦点会话：优先 focusedSessionId（跟随 tile 焦点），退回 activeSessionId。
  // 第二窗口（停在画布页的那个）两者都可能为空——那是宿主的窗口内存值，不跨标签。
  const focusedSession = () => {
    try {
      const s = (host.state) || {}
      const a = s.focusedSessionId, b = s.activeSessionId
      const v = (a && a.get && a.get()) || (b && b.get && b.get()) || ''
      return typeof v === 'string' ? v : ''
    } catch (e) {
      return ''
    }
  }

  // 焦点会话所属的 profile（宿主 0.2x+ 才有；拿不到就当未知，不门控）
  const focusedProfile = () => {
    try {
      const p = host.state && host.state.profile
      const v = p && p.get ? p.get() : ''
      return typeof v === 'string' ? v : ''
    } catch (e) {
      return ''
    }
  }

  // 登记「哪条会话在跟这块板对话」：muses 的 hooks 据此给该会话自动附带板面摘要。
  // 每次画布 RPC（4s 轮询）都会重试，所以会话晚点出现也能登记上；失败不影响画布。
  const linkIfChanged = () => {
    try {
      const sid = focusedSession()
      const prof = focusedProfile()
      if (prof && prof !== BOARD_PROFILE) {
        setBound(sid ? 'foreign' : '')
        return
      }
      if (!sid) {
        setBound('')
        return
      }
      if (sid === linkedRef.current || !tokenRef.current) return
      linkedRef.current = sid
      setBound('')
      fetch(`${API}link?${query(tokenRef.current)}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sid }),
      })
        .then((r) => (r.ok ? r.json() : null))
        .then((j) => { setBound(j && j.ok ? 'linked' : '') })
        .catch(() => { linkedRef.current = '' })
    } catch (e) { /* 拿不到焦点会话就算了 */ }
  }

  // The Webapp serves the canvas as its own document (GET /api/plugins/muses-canvas/view).
  // An iframe `src` gets that response's CSP; `srcdoc` would inherit the host page's — and the
  // Webapp's page policy has no 'unsafe-inline', so every inline script in the canvas is blocked
  // and the board sits on its boot line. Native Desktop has no such policy, so it keeps srcdoc.
  const isBrowserHost = () => document.documentElement.dataset.hermesDesktopHost === 'browser'

  const applySrc = (token) => {
    if (!frameRef.current) return
    const url = new URL(API + 'view', location.href)
    url.searchParams.set('profile', BOARD_PROFILE)
    url.searchParams.set('t', String(Date.now()))
    // The frame is an opaque origin (sandbox="allow-scripts"), so it cannot ride the session
    // cookie. This token is what lets it POST originals and save board state.
    if (token) url.searchParams.set(TOKEN_KEY, token)
    frameRef.current.removeAttribute('srcdoc')
    frameRef.current.src = url.href
    setSrc('SERVER · ' + new Date().toLocaleTimeString())
    setState('ready')
  }

  const applyHtml = (html) => {
    if (frameRef.current) {
      frameRef.current.srcdoc = html
      setSrc('SERVER · ' + new Date().toLocaleTimeString())
      setState('ready')
    }
  }

  const load = async () => {
    if (!ctx) return
    setState('loading')
    setErr('')
    if (isBrowserHost()) {
      // 同源顶层页自己铸 token（带 cookie），请求自带 muses 作用域：网关把它转发给 muses 的
      // plugin host，本插件的后端只在那里运行。不走 ctx.rest：它按标签页当前选中的 profile 加
      // 作用域，页面开着时切到别的会话就会打错地方。
      try {
        const r = await fetch(`${API}token?${SCOPE}`, { credentials: 'same-origin' })
        if (!r.ok) {
          throw new Error(r.status === 404
            ? '后端未挂载（muses profile 的 plugins.enabled 未含 muses-canvas，或它的 plugin host 不可用）'
            : 'HTTP ' + r.status)
        }
        const j = await r.json()
        tokenRef.current = j && j.token ? j.token : ''
        if (!tokenRef.current) throw new Error('bad token payload')
        applySrc(tokenRef.current)
        linkIfChanged()
      } catch (e) {
        tokenRef.current = ''
        setState('error')
        setErr(((e && e.message) || String(e)) + ' — 点刷新重试')
      }
      return
    }
    try {
      const data = await ctx.rest('/canvas')
      if (data && data.ok === true && typeof data.html === 'string' && data.html.length > 500) {
        applyHtml(data.html)
        return
      }
      if (data && data.ok === false && data.error) throw new Error(data.error)
      throw new Error('bad payload')
    } catch (e) {
      setState('error')
      setErr(((e && e.message) || String(e)) + ' — 服务器通道不可用（agent 半边未启用 / canvas.html 尚未生成），点刷新重试')
    }
  }

  useEffect(() => {
    void load()
    const onMsg = async (ev) => {
      const d = ev.data
      if (!d) return
      // The canvas frame is an opaque origin and its own fetch has no session cookie, so the
      // gateway's auth gate 401s it ("Failed to fetch" before any header is read). This page
      // has the cookie — uploads and board state are proxied through here.
      if (d.__hermesCanvasRpc === true) {
        const reply = (body) => {
          try {
            ev.source && ev.source.postMessage({ __hermesCanvasRpcResult: true, id: d.id, ...body }, '*')
          } catch (e) { /* 窗口已走 */ }
        }
        const q = (extra) => query(tokenRef.current, extra)
        try {
          linkIfChanged()
          if (d.op === 'asset') {
            const payload = d.payload || {}
            if (!payload.file) throw new Error('没有收到图片数据')
            const fd = new FormData()
            fd.append('file', payload.file, payload.name || 'paste.png')
            const r = await fetch(
              `${API}asset?${q('name=' + encodeURIComponent(payload.name || 'paste.png'))}`,
              { method: 'POST', body: fd }
            )
            const j = await r.json().catch(() => null)
            if (!r.ok) throw new Error((j && j.detail) || 'HTTP ' + r.status)
            reply({ ok: true, data: j })
            return
          }
          if (d.op === 'state-save') {
            const r = await fetch(`${API}state?${q()}`, {
              method: 'POST',
              headers: { 'Content-Type': 'text/plain' },
              body: (d.payload && d.payload.json) || '{}',
            })
            const j = await r.json().catch(() => null)
            if (!r.ok) throw new Error((j && j.detail) || 'HTTP ' + r.status)
            reply({ ok: true, data: j })
            return
          }
          if (d.op === 'state-load') {
            const r = await fetch(`${API}state?${q()}`)
            const j = await r.json().catch(() => null)
            if (!r.ok) throw new Error((j && j.detail) || 'HTTP ' + r.status)
            reply({ ok: true, data: j })
            return
          }
          if (d.op === 'asset-get') {
            const name = (d.payload && d.payload.name) || ''
            if (!name) throw new Error('没有文件名')
            const r = await fetch(
              `${API}asset/${encodeURIComponent(name)}?${q()}`
            )
            if (!r.ok) throw new Error('HTTP ' + r.status)
            reply({ ok: true, data: await r.blob() })
            return
          }
          // 提议层：画布轮询 muses agent 的提案，应用后 ack（文件即删，页面是唯一真相）
          if (d.op === 'proposals-list') {
            const r = await fetch(`${API}proposals?${q()}`)
            const j = await r.json().catch(() => null)
            if (!r.ok) throw new Error((j && j.detail) || 'HTTP ' + r.status)
            reply({ ok: true, data: j })
            return
          }
          if (d.op === 'proposals-ack') {
            const id = (d.payload && d.payload.id) || ''
            if (!id) throw new Error('没有提案 id')
            const r = await fetch(`${API}proposals/${encodeURIComponent(id)}/ack?${q()}`, {
              method: 'POST',
            })
            const j = await r.json().catch(() => null)
            if (!r.ok) throw new Error((j && j.detail) || 'HTTP ' + r.status)
            reply({ ok: true, data: j })
            return
          }
          throw new Error('未知操作 ' + d.op)
        } catch (e) {
          reply({ ok: false, error: (e && e.message) || String(e) })
        }
        return
      }
    }
    window.addEventListener('message', onMsg)
    return () => window.removeEventListener('message', onMsg)
  }, [])

  const statStyle = { fontSize: '11px', color: 'var(--ui-text-tertiary)' }
  const bindText = bound === 'linked' ? '已绑定会话' : bound === 'foreign' ? '仅 muses 会话可绑定' : '本窗口无焦点会话'
  const bindTitle = bound === 'linked'
    ? '本窗口的焦点会话已登记为板主，muses 每轮自动读板'
    : bound === 'foreign'
      ? '当前焦点聊天属于别的 profile；在 muses 的聊天里点一下「Muses-Canvas」即可登记'
      : '第二窗口停在画布页时本窗口没有焦点会话——只影响 muses 每轮自动读板，不影响存板；在 muses 的聊天窗口点一下「Muses-Canvas」再切回聊天即可登记板主'

  return jsxs('div', {
    style: { display: 'flex', flexDirection: 'column', height: '100%' },
    children: [
      jsxs('div', {
        style: {
          display: 'flex', alignItems: 'center', gap: '8px',
          padding: '6px 12px', fontSize: '12px',
          borderBottom: '1px solid var(--ui-stroke-secondary)',
          color: 'var(--ui-text-primary)',
          flexShrink: 0,
        },
        children: [
          jsx('span', { children: 'Muses-Canvas' }),
          jsx('button', {
            type: 'button',
            onClick: () => void load(),
            style: {
              border: '1px solid var(--ui-stroke-secondary)', borderRadius: '6px',
              background: 'var(--ui-control-background, transparent)',
              color: 'var(--ui-text-secondary)', padding: '2px 10px',
              fontSize: '11px', cursor: 'pointer', display: 'inline-flex',
              alignItems: 'center', gap: '5px',
            },
            children: [
              jsx('svg', {
                viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: '1.8',
                strokeLinecap: 'round', strokeLinejoin: 'round', style: { width: '12px', height: '12px' },
                children: [
                  jsx('path', { d: 'M21 12a9 9 0 1 1-2.64-6.36' }),
                  jsx('path', { d: 'M21 3v6h-6' }),
                ],
              }),
              jsx('span', { children: '刷新画布' }),
            ],
          }),
          src ? jsx('span', { style: statStyle, children: src }) : null,
          state === 'loading' ? jsx('span', { style: statStyle, children: '加载中…（冷启动约 10s）' }) : null,
          state === 'error'
            ? jsx('span', { style: { fontSize: '11px', color: 'var(--ui-text-error, #f38ba8)' }, children: '加载失败: ' + err + ' — 点刷新重试' })
            : null,
          jsx('span', {
            title: bindTitle,
            style: {
              fontSize: '11px',
              color: bound === 'linked' ? 'var(--ui-text-secondary, inherit)' : 'var(--ui-text-quaternary)',
            },
            children: bindText,
          }),
          jsx('span', {
            style: { marginLeft: 'auto', fontSize: '11px', color: 'var(--ui-text-quaternary)' },
            children: bound === 'linked' ? '画布即上下文 · muses 每轮自动读板' : '编辑自动存盘 · 绑定后 muses 每轮自动读板',
          }),
        ],
      }),
      jsx('iframe', {
        ref: frameRef,
        sandbox: 'allow-scripts',
        title: 'muses-canvas',
        style: {
          flex: '1', width: '100%', border: 'none',
          background: 'var(--ui-editor-background, #1b1d24)',
        },
      }),
    ],
  })
}

let pageCtx = null
const CanvasPageWithCtx = () => jsx(CanvasPage, { ctx: pageCtx })

// 入口（侧栏行 + 命令面板）只在 muses 的会话里出现，做法同 fish-audio：跟着宿主的 profile signal
// 注册 / 撤销。这样打开画布时焦点会话必然是 muses 的，板主登记（CanvasPage 的 linkIfChanged）
// 天然正确；别的 profile 的侧栏里也不会多出一页它用不上的画布。
// 宿主的 host.state.profile：有焦点聊天 = 该聊天的 profile，没有 = 窗口当前选中的 profile，始终非空。
// 旧宿主没有这个 signal（拿到 null / ''）→ 不门控，照常显示。
const entryAllowed = () => {
  try {
    const p = host.state && host.state.profile
    const v = p && p.get ? p.get() : null
    return v == null || v === '' ? true : v === BOARD_PROFILE
  } catch (e) {
    return true
  }
}

const NAV_ENTRY = {
  id: 'nav',
  area: SIDEBAR_NAV_AREA,
  data: { path: '/muses-canvas', label: 'Muses-Canvas', codicon: 'symbol-color' },
}
const PALETTE_ENTRY = {
  id: 'open',
  area: PALETTE_AREA,
  data: {
    id: 'muses-canvas.open',
    label: '打开 Muses 画布',
    keywords: ['muses', 'canvas', '画布'],
    run: () => host.navigate('/muses-canvas'),
  },
}

export default {
  id: 'muses-canvas',
  name: 'Muses-Canvas',
  register(ctx) {
    pageCtx = ctx
    // 页面路由常驻：已经打开的画布窗格、直接输 URL 都照常；只有入口按 profile 显隐。
    ctx.register({
      id: 'page',
      area: ROUTES_AREA,
      data: { path: '/muses-canvas' },
      render: () => jsx(CanvasPageWithCtx, {}),
    })
    let removeEntries = null
    const syncEntries = () => {
      if (entryAllowed()) {
        if (!removeEntries) removeEntries = ctx.registerMany([NAV_ENTRY, PALETTE_ENTRY])
      } else if (removeEntries) {
        removeEntries()
        removeEntries = null
      }
    }
    let stop = null
    try {
      const p = host.state && host.state.profile
      if (p && typeof p.listen === 'function') stop = p.listen(syncEntries)
    } catch (e) { /* 宿主不支持监听：只在注册时判一次 */ }
    syncEntries()
    if (typeof ctx.onDispose === 'function') {
      ctx.onDispose(() => {
        if (stop) stop()
        if (removeEntries) removeEntries()
        removeEntries = null
      })
    }
  },
}
