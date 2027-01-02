import { layerLabel, searchLayers } from './catalog'
import { icon, type Icon } from './icons'
import { esc, type DatasetDef } from './layers'

export function el<T extends HTMLElement = HTMLElement>(id: string): T {
  const target = document.getElementById(id)
  if (!target) throw new Error(`要素が見つかりません。#${id}`)
  return target as T
}

export function initIcons(): void {
  for (const node of document.querySelectorAll<HTMLElement>('[data-icon]')) {
    node.insertAdjacentHTML('afterbegin', icon(node.dataset.icon as Icon))
  }
}

export function searchControl(datasets: DatasetDef[], select: (def: DatasetDef) => void): void {
  const input = el<HTMLInputElement>('search')
  const suggestions = el('suggestions')
  const options = el('hits')
  const clear = el('erase')
  let list: DatasetDef[] = []
  let current = -1

  function close() {
    suggestions.hidden = true
    input.setAttribute('aria-expanded', 'false')
    input.removeAttribute('aria-activedescendant')
    current = -1
    input.value = ''
    clear.hidden = true
  }
  function choose(index: number) {
    const def = list[index]
    if (!def) return
    close()
    input.blur()
    select(def)
  }
  function highlight(index: number) {
    const prev = options.children[current]
    prev?.setAttribute('aria-selected', 'false')
    current = index
    const next = options.children[current]
    if (next) {
      next.setAttribute('aria-selected', 'true')
      input.setAttribute('aria-activedescendant', next.id)
      next.scrollIntoView({ block: 'nearest' })
    } else input.removeAttribute('aria-activedescendant')
  }
  function draw() {
    list = searchLayers(datasets, input.value)
    const rows = list.map((def, i) => {
      const { area, title, format } = layerLabel(def)
      const row = document.createElement('div')
      row.id = `option-${i}`
      row.setAttribute('role', 'option')
      row.setAttribute('aria-selected', 'false')
      row.innerHTML = icon('pin', 17) + `<span>${esc([area, title].filter(Boolean).join(' '))}</span><small>${esc(format)}</small>`
      row.addEventListener('click', () => choose(i))
      return row
    })
    options.replaceChildren(...rows)
    el('search-alert').textContent = list.length ? '' : '該当するレイヤーがありません'
    suggestions.hidden = false
    suggestions.scrollTop = 0
    clear.hidden = false
    input.setAttribute('aria-expanded', 'true')
    highlight(-1)
  }

  input.addEventListener('focus', draw)
  input.addEventListener('input', draw)
  input.addEventListener('click', () => { if (suggestions.hidden) draw() })
  input.addEventListener('keydown', event => {
    if (event.isComposing || event.keyCode === 229) return
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      close()
      input.blur()
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      if (suggestions.hidden) draw()
      if (!list.length) return
      const delta = event.key === 'ArrowDown' ? 1 : -1
      highlight(current === -1 && delta === -1 ? list.length - 1 : (current + delta + list.length) % list.length)
    } else if (event.key === 'Enter' && !suggestions.hidden) {
      event.preventDefault()
      choose(Math.max(0, current))
    }
  })
  clear.addEventListener('click', close)
  document.addEventListener('keydown', event => {
    if (event.key === '/' && !event.isComposing && !event.ctrlKey && !event.altKey && !event.metaKey &&
        !event.shiftKey && !document.querySelector('dialog[open]') &&
        !(event.target instanceof HTMLElement && event.target.closest('input, textarea, select, [contenteditable]'))) {
      event.preventDefault()
      input.focus()
    }
  })
  function outside(event: Event) {
    if (!suggestions.hidden && !el('finder').contains(event.target as Node)) close()
  }
  document.addEventListener('pointerdown', outside)
  document.addEventListener('focusin', outside)
}

export function backgroundControl() {
  const btn = el('bases-btn')
  const pop = el('bases')
  const toggle = (open: boolean) => {
    btn.setAttribute('aria-expanded', String(open))
    pop.hidden = !open
  }
  btn.onclick = () => toggle(pop.hidden)
  function outside(event: Event) {
    if (!pop.hidden && !el('tools').contains(event.target as Node)) toggle(false)
  }
  document.addEventListener('pointerdown', outside)
  document.addEventListener('focusin', outside)
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !pop.hidden) {
      e.preventDefault()
      toggle(false)
      btn.focus()
    }
  })
  return () => { toggle(false); btn.focus() }
}
