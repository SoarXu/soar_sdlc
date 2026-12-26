export function labelById(items, id, key = 'name') {
  if (!id) return '-'
  const item = items.find((entry) => entry.id === id)
  return item ? item[key] || item.full_name || item.username || `#${id}` : `#${id}`
}

export function userLabel(users, id) {
  return labelById(users, id, 'full_name')
}

const priorityLevels = {
  high: { label: '高', level: '1' },
  medium: { label: '中', level: '3' },
  low: { label: '低', level: '5' }
}

export function priorityLevel(value) {
  return priorityLevels[value]?.level || String(value || '-')
}

export function priorityLabel(value) {
  const priority = priorityLevels[value]
  return priority?.label ? `${priority.label}（${priority.level}）` : String(value || '-')
}

export function idOptionsFromCsv(value) {
  return value
    .split(',')
    .map((item) => Number(item.trim()))
    .filter(Boolean)
}
