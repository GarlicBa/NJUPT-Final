import { courses, materials } from '../lib/catalog'
import aliases from '../data/aliases.json'
import { courseUrl, materialUrl } from '../lib/paths'

function index() {
  const subjects = courses.map(c => ({
    href: courseUrl(c.slug), title: c.name, meta: c.category, slug: c.slug,
    terms: [c.name, c.slug, c.pinyin, c.initials, ...c.aliases,
      ...Object.values(aliases).filter(a => a.courseSlug === c.slug)
        .flatMap(a => [a.canonicalName, a.pinyin, a.initials, ...a.aliases])]
  }))
  const files = materials.map(m => ({
    href: materialUrl(m.id), title: m.title, courses: m.courses,
    year: String(m.examYear ?? ''), type: m.type, format: m.format, updated: m.updatedAt,
    meta: [m.type, m.format.toUpperCase(), m.updatedAt].join(' · '),
    terms: [m.publicFilename, m.downloadPath.split('/').pop(), m.title, m.type,
      m.format, String(m.examYear ?? ''), ...m.courseAliases, ...m.keywords,
      ...('pinyin' in m ? [String(m.pinyin)] : []), ...('initials' in m ? [String(m.initials)] : [])]
      .filter((s): s is string => Boolean(s))
  }))
  return { subjects, files }
}
export type SearchIndex = ReturnType<typeof index>
export const GET = () => Response.json(index())
