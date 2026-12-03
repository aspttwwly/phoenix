// Presentation follows the information hierarchy; decorative changes never read
// draft text, fetch data, or move the page's existing controls between views.
const frames = ['full', 'upper-left', 'lower-left', 'upper-right', 'lower-right']
const layouts = Object.freeze({
  '/tasks': { layout: 'header-end', width: 132, ratio: 1, frame: 'full', reserve: 202, heading: 186, chrome: 'bare' },
  '/chat': { layout: 'rail-left', width: 204, ratio: 1 / 3, frame: 'full', rail: 268, offset: 176, chrome: 'full', zoom: 3, fit: 'contain' },
  '/patch': { layout: 'header-start', width: 236, ratio: 1.65, frame: 'upper-right', reserve: 278, heading: 208, chrome: 'bare' },
  '/autopilot': { layout: 'rail-right', width: 164, ratio: .8, frame: 'lower-left', rail: 220, offset: 226, chrome: 'full' },
  '/reports': { layout: 'footer-end', width: 316, ratio: 1.7, frame: 'full', chrome: 'bare', zoom: 3, fit: 'contain' },
  '/metrics': { layout: 'background', width: 760, ratio: 1, frame: 'full', chrome: 'bare', fit: 'cover' },
  '/research': { layout: 'background', width: 420, ratio: 1, frame: 'full', chrome: 'bare', wander: true },
  '/settings': { layout: 'header-start', width: 132, ratio: 1, frame: 'full', reserve: 208, heading: 208, chrome: 'bare' },
  '/operations': { layout: 'footer-start', width: 252, ratio: 1.45, frame: 'upper-right', chrome: 'bare' },
})
const boundedHash = value => [...value.slice(0, 256)].reduce((hash, char) => Math.imul(hash ^ char.codePointAt(0), 16777619) >>> 0, 2166136261)

export function routeGeometryPresentation(path, optionKey = '') {
  const base = typeof path === 'string' && Object.prototype.hasOwnProperty.call(layouts, path) ? layouts[path] : layouts['/tasks']
  const choice = typeof optionKey === 'string' ? optionKey.slice(0, 256) : ''
  const result = { ...base }
  if (choice) result.frame = frames[(frames.indexOf(base.frame) + 1 + boundedHash(choice) % 4) % frames.length]
  // Discussion mode is a meaningful, bounded change of emphasis. The rail
  // reservation stays fixed, so choosing a mode does not shift the form.
  if (path === '/chat') {
    const modes = [
      { width: 204, frame: 'full' },
      { width: 236, frame: 'full' },
      { width: 164, frame: 'full' },
    ]
    const match = /^mode-switch:([012])$/.exec(choice)
    if (match) Object.assign(result, modes[Number(match[1])])
  }
  if (path === '/settings') {
    const match = /^settings-tabs:([012])$/.exec(choice)
    if (match) Object.assign(result, [
      { width: 132, frame: 'full' },
      { width: 168, frame: 'lower-right' },
      { width: 148, frame: 'upper-left' },
    ][Number(match[1])])
  }
  if (path === '/chat' || path === '/reports') result.frame = 'full'
  return Object.freeze(result)
}

export function geometryPresentationStyle(presentation) {
  return {
    '--geometry-width': `${presentation.width}px`,
    '--geometry-canvas-ratio': String(presentation.ratio),
    '--geometry-rail': `${presentation.rail || 0}px`,
    '--geometry-offset': `${presentation.offset || 0}px`,
    '--geometry-reserve': `${presentation.reserve || 0}px`,
    '--geometry-heading-height': `${presentation.heading || 0}px`,
  }
}
