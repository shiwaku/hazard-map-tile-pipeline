import type { DatasetDef } from './layers'

/** 名称から地域だけを切り出せる場合に限ってまとめる。表示順と地図の重なり順は独立。 */
export function layerLabel(def: DatasetDef) {
  const { indicator, datapng } = def.tilejson
  const numeric = datapng?.tile_type === 'numeric'
  const unit = numeric ? datapng.numeric?.unit : ''
  const name = def.name.trim()
  const displayUnit = unit === 'min' ? '分' : unit
  const inferred = indicator?.unit_status === 'inferred' || (!indicator && name.endsWith('・推定）')) ? '・推定' : ''
  const format = numeric ? '数値' + (displayUnit ? `（${displayUnit}${inferred}）` : '') : '区分'
  const metric = indicator?.name
  const pos = metric ? name.lastIndexOf(metric) : -1
  const split = pos > 0 && /\s/.test(name[pos - 1])
  const area = split ? name.slice(0, pos).trim() : ''
  let title = split ? name.slice(pos) : name
  // 「計画規模」「特定のケース」等、形式以外の括弧書きは消さない。
  for (const suffix of [numeric ? '数値' : '区分', unit && unit + inferred, displayUnit && displayUnit + inferred]) {
    if (suffix && title.endsWith(`（${suffix}）`)) title = title.slice(0, -suffix.length - 2).trim()
  }
  return { area, title: title || name, format, numeric }
}

export function layerGroups(datasets: DatasetDef[]) {
  const groups = new Map<string, DatasetDef[]>()
  for (const def of datasets) {
    const { area } = layerLabel(def)
    if (!groups.has(area)) groups.set(area, [])
    groups.get(area)!.push(def)
  }
  return groups
}

function normalized(s: string): string {
  return s.normalize('NFKC').toLowerCase().trim()
}

export function searchLayers(datasets: DatasetDef[], query: string): DatasetDef[] {
  const terms = normalized(query).split(/\s+/).filter(Boolean)
  if (!terms.length) return datasets
  return datasets.filter(def => {
    const { indicator, datapng } = def.tilejson
    const words = normalized([def.name, def.id, layerLabel(def).format, indicator?.name,
      indicator?.hazard, indicator?.scenario, datapng?.value_field, datapng?.numeric?.unit].join(' '))
    return terms.every(term => words.includes(term))
  })
}

/** 同じ原典の数値・区分だけを移動なしで切り替える。地域名や列名だけでは対応づけない。 */
export function pairedLayer(def: DatasetDef, datasets: DatasetDef[]): DatasetDef | undefined {
  const { indicator, datapng, bounds } = def.tilejson
  if (!indicator || !datapng || !bounds) return
  const kind = datapng.tile_type
  const next = kind === 'numeric' ? 'palette' : 'numeric'
  if (!def.id.endsWith(`-${kind}`)) return
  const id = def.id.slice(0, -kind.length) + next
  return datasets.find(d => {
    const other = d.tilejson
    const info = other.indicator
    return d.id === id && other.datapng?.tile_type === next && other.datapng.value_field === datapng.value_field &&
      other.datapng.value_kind === datapng.value_kind && other.datapng.mesh === datapng.mesh &&
      info?.name === indicator.name && info.hazard === indicator.hazard && info.scenario === indicator.scenario &&
      info.time_reference === indicator.time_reference && info.edition === indicator.edition &&
      info.source === indicator.source && info.unit === indicator.unit && info.unit_status === indicator.unit_status &&
      other.bounds?.length === bounds.length && bounds.every((n, i) => n === other.bounds[i])
  })
}
