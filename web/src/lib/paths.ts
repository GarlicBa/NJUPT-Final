export const repo = 'https://github.com/GarlicBa/NJUPT-Final'
export const profile = 'https://github.com/GarlicBa'
export const homepage = 'https://garlicba.github.io/'
export const issues = repo + '/issues/new'
export function url(path = '') {
  if (/^https?:\/\//i.test(path)) return path
  return import.meta.env.BASE_URL.replace(/\/$/, '') + '/' + path.replace(/^\/+/, '')
}
export const courseUrl = (slug: string) => url(`courses/${slug}/`)
export const materialUrl = (id: string) => url(`materials/${id}/`)
