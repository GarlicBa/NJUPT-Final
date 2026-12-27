import type { APIRoute } from 'astro'
import { courseUrl, materialUrl, url } from '../lib/paths'
import { courses, materials } from '../lib/catalog'

export const GET: APIRoute = ({site}) => {
  const links = [
    ...['', 'about/', 'contribute/', 'updates/', 'favorites/'].map(url),
    ...courses.map(c => courseUrl(c.slug)), ...materials.map(m => materialUrl(m.id))
  ]
  return new Response(`<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
${links.map(path => '<url><loc>' + new URL(path, site).href + '</loc></url>').join('\n')}
</urlset>`, {headers:{'Content-Type':'application/xml'}})
}
