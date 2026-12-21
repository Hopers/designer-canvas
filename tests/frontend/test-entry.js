// Bundled by build.sh with `--alias:@test/plugin=<plugin.js under test>`: one React copy for
// the plugin and the harness, plus the bits the harness needs to mount it.
export { default as plugin } from '@test/plugin'
export { createRoot } from 'react-dom/client'
export { createElement, act } from 'react'
