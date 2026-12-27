import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync, statSync, readdirSync } from 'node:fs'
import { parse } from 'parse5'
import Ajv from 'ajv/dist/2020.js'

const root = new URL('../', import.meta.url)
const read = path => readFileSync(new URL(path, root), 'utf8')
const json = path => JSON.parse(read(path))
const base = (process.env.BASE_PATH || '/NJUPT-Final').replace(/\/$/, '') + '/'
const site = new URL(process.env.SITE_URL || 'https://garlicba.github.io').origin
const ajv = new Ajv({ allowUnionTypes: true })
function validate(name) {
  const data = json(`src/data/${name}.json`)
  const schema = json(`../schemas/${name}.schema.json`)
  assert(ajv.validate(schema, data), ajv.errorsText())
  return data
}
const courses = validate('courses')
const materials = validate('materials')
const updates = validate('updates')
const aliases = validate('aliases')
const slugs = new Set(courses.map(c => c.slug))
const ids = new Set(materials.map(m => m.id))
assert.equal(slugs.size, courses.length)
assert.equal(ids.size, materials.length)
for (const a of Object.values(aliases)) assert(slugs.has(a.courseSlug), a.courseSlug)
for (const u of updates) {
  for (const slug of u.courseSlugs) assert(slugs.has(slug), slug)
  for (const id of u.materialIds) assert(ids.has(id), id)
}
const files = new Set()
for (const m of materials) {
  for (const slug of m.courses) assert(slugs.has(slug), slug)
  if (m.isSample || m.licenseStatus === 'sample-demo' || m.downloadPath.includes('sample-files/')) {
    assert(m.isSample && m.licenseStatus === 'sample-demo' && m.title.includes('[示例]'), m.id)
    assert.match(m.downloadPath, /^\/?sample-files\/[\w.-]+$/)
    const file = readFileSync(new URL('dist/' + m.downloadPath.replace(/^\//, ''), root))
    assert.equal(file.length, m.sizeBytes)
    assert.equal(createHash('sha256').update(file).digest('hex'), m.sha256)
    files.add(m.downloadPath)
  }
}
console.log(`4 schemas OK · ${courses.length} courses · ${materials.length} materials · ${updates.length} updates · ${files.size} unique sample files verified by SHA-256 and byte size`)

const paths = ['', 'about/', 'contribute/', 'favorites/', 'updates/', '404.html',
  ...courses.map(c => 'courses/' + c.slug + '/'), ...materials.map(m => 'materials/' + m.id + '/')]
const html = readdirSync(new URL('dist/',root), {recursive:true}).filter(f => f.endsWith('.html'))
assert.deepEqual(html.sort(), paths.map(p => p.endsWith('.html') ? p : p + 'index.html').sort())
const index = json('dist/search-index.json')
assert.equal(index.subjects.length, courses.length)
assert.equal(index.files.length, materials.length)
const anchors = new Map()
const links = [...index.subjects, ...index.files].map(row => row.href)
function* elements(node) {
  if (node.tagName) yield Object.fromEntries(node.attrs.map(a => [a.name, a.value]))
  for (const child of node.childNodes ?? []) yield* elements(child)
}
for (const path of html) {
  const attrs = [...elements(parse(read('dist/' + path)))]
  const route = base + path.replace(/index\.html$/, '')
  anchors.set(route, new Set(attrs.map(a => a.id)))
  assert.equal(attrs.find(a => a.rel === 'canonical')?.href, site + route)
  assert.equal(attrs.find(a => a.property === 'og:url')?.content, site + route)
  assert(attrs.some(a => a.name === 'description' && a.content))
  for (const a of attrs) {
    for (const field of ['href', 'src', 'data-preview', 'data-index']) {
      const link = a[field]
      if (link === undefined || link === 'https://garlicba.github.io/') continue
      if (link.startsWith('https://') && new URL(link).origin !== site) continue
      links.push(link.startsWith(site + '/') ? link.slice(site.length) : link)
    }
  }
}
for (const link of links) {
  assert(link.startsWith(base), 'Invalid path: ' + link)
  const {pathname, hash} = new URL(link, site)
  const file = pathname.slice(base.length) + (pathname.endsWith('/') ? 'index.html' : '')
  assert(statSync(new URL('dist/' + file, root)).isFile(), link)
  if (hash) assert(anchors.get(pathname)?.has(decodeURIComponent(hash.slice(1))), link)
}
const sitemap = read('dist/sitemap.xml')
const urls = [...sitemap.matchAll(/<loc>(.*?)<\/loc>/g)].map(m => m[1])
assert.deepEqual(urls.sort(), paths.filter(p => p !== '404.html').map(p => site + base + p).sort())
assert(read('dist/robots.txt').includes('Sitemap: ' + site + base + 'sitemap.xml'))
console.log(`${html.length} HTML pages · ${links.length} internal links/assets · ${urls.length} sitemap URLs · canonical, OG, robots and anchors OK under ${base}`)
