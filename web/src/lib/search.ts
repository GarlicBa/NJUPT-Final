import type { SearchIndex } from '../pages/search-index.json'

export type Filters = { query: string; year: string; type: string; format: string }
const normalize = (s: string) => s.normalize('NFKC').toLowerCase().replace(/[\s_-]+/g, '')

// One insertion, deletion or substitution. Never correct years or short acronyms.
function similar(a: string, b: string) {
  if (a.length < 3 || /\d/.test(a) || Math.abs(a.length - b.length) > 1) return false
  if (a.length > b.length) [a, b] = [b, a]
  let i = 0
  while (i < a.length && a[i] === b[i]) i++
  return a.slice(i + Number(a.length === b.length)) === b.slice(i + 1)
}

function score(words: string[], terms: string[]) {
  let sum = 0
  for (const word of words) {
    let best = 0
    for (const term of terms) {
      if (term === word) { best = 10; break }
      best = Math.max(best, term.startsWith(word) ? 7 : term.includes(word) ? 5 : similar(word, term) ? 1 : 0)
    }
    if (!best) return 0
    sum += best
  }
  return sum
}

export function createSearch(index: SearchIndex) {
  const subjects = index.subjects.map(c => ({ ...c, terms: [...new Set(c.terms.map(normalize))] }))
  const files = index.files.map(m => ({
    ...m, terms: [...new Set([...m.terms.map(normalize),
      ...subjects.filter(c => m.courses.includes(c.slug)).flatMap(c => c.terms)])]
  }))
  return ({ query, year, type, format }: Filters) => {
    const words = query.split(/\s+/).map(normalize).filter(Boolean)
    const courses = year || type || format || !words.length ? [] :
      subjects.map(c => ({ ...c, score: score(words, c.terms) })).filter(c => c.score)
        .sort((a, b) => b.score - a.score)
    const materials = files.filter(m => (!year || year === m.year) && (!type || type === m.type) && (!format || format === m.format))
      .map(m => ({ ...m, score: words.length ? score(words, m.terms) : 1 }))
      .filter(m => m.score).sort((a, b) => b.score - a.score || b.updated.localeCompare(a.updated))
    return { courses, materials }
  }
}
