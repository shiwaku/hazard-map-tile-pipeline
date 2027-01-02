// 道路施設マップのアイコンに、水害と凡例のための記号を追加した（viewer/LICENSE）。
const paths = {
  search: '<circle cx="10.5" cy="10.5" r="6.9"/><path d="m15.6 15.6 5 5"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  panel: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M9 4v16m7-10-2 2 2 2"/>',
  back: '<path d="M20 12H4m7-7-7 7 7 7"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  reset: '<path d="M3 10a9 9 0 1 1 1.6 7.4M3 4.5V10h5.5"/>',
  moon: '<path d="M20.7 14.1A9.1 9.1 0 0 1 9.9 3.3a9.1 9.1 0 1 0 10.8 10.8Z"/>',
  list: '<path d="M9 6h12M9 12h12M9 18h12M3 6h1M3 12h1M3 18h1"/>',
  layers: '<path d="m12 3 9.5 5-9.5 5-9.5-5L12 3Zm-9.5 9 9.5 5 9.5-5m-19 4 9.5 5 9.5-5"/>',
  info: '<circle cx="12" cy="12" r="9.2"/><path d="M11 11.2h1v5m-1 0h2M12 7.7v.1"/>',
  expand:
    '<path d="M3.5 9V5a1.5 1.5 0 0 1 1.5-1.5h4m6 0h4A1.5 1.5 0 0 1 20.5 5v4m0 6v4a1.5 1.5 0 0 1-1.5 1.5h-4m-6 0H5A1.5 1.5 0 0 1 3.5 19v-4"/>',
  locate:
    '<circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2" fill="currentColor"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3"/>',
  pin: '<path d="M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="2.7"/>',
  copy: '<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M15 5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2"/>',
  waves: '<path d="M2 6q2.5-3 5 0t5 0 5 0 5 0M2 12q2.5-3 5 0t5 0 5 0 5 0M2 18q2.5-3 5 0t5 0 5 0 5 0"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 6.7V12l3.7 2.5"/>',
  legend: '<path d="M10 5h11M10 12h11M10 19h11"/><path stroke-width="4.3" d="M4 5h.1M4 12h.1M4 19h.1"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><circle cx="8" cy="9" r="1.5"/><path d="m3 17 4-4 3 3 6-6 5 5"/>',
  map: '<path d="m3 5 6-2 6 3 6-2v15l-6 2-6-3-6 2V5Zm6-2v15m6-12v15"/>',
}
export type Icon = keyof typeof paths

export function icon(name: Icon, size = 20) {
  return `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linejoin="round" stroke-linecap="round">${paths[name]}</svg>`
}
