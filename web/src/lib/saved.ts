export type Collection = 'courses' | 'materials' | 'recent'
const prefix = 'njupt-final:'
export function read(key: Collection): string[] {
  try {
    const value = JSON.parse(localStorage.getItem(prefix + key) ?? '[]')
    return Array.isArray(value) ? value.filter(id => typeof id === 'string') : []
  } catch { return [] }
}
export function save(key: Collection, ids: string[]) {
  try {
    localStorage.setItem(prefix + key, JSON.stringify(ids))
    window.dispatchEvent(new Event('saved-change'))
  } catch {
    const error = document.getElementById('storage-error')
    if (error) error.hidden = false
  }
}
export function toggle(key: Collection, id: string) {
  const items = read(key)
  save(key, items.includes(id) ? items.filter(i => i !== id) : [id, ...items])
}
