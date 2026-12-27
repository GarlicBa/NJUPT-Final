import { defineConfig } from 'astro/config'
import { writeFile } from 'node:fs/promises'

const site = process.env.SITE_URL || 'https://garlicba.github.io'
const base = process.env.BASE_PATH || '/NJUPT-Final'

export default defineConfig({
  site,
  base,
  trailingSlash: 'always',
  integrations: [{
    name: 'robots-sitemap-url',
    hooks: {
      'astro:build:done': async ({ dir }) => {
        const sitemap = new URL(base.replace(/\/$/, '') + '/sitemap.xml', site)
        await writeFile(new URL('robots.txt', dir), `User-agent: *\nAllow: /\nSitemap: ${sitemap}\n`)
      }
    }
  }]
})
