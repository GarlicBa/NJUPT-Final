import courses from '../data/courses.json'
import materials from '../data/materials.json'
import news from '../data/updates.json'
export { courses, materials }
export type Course = typeof courses[number]
export type Material = typeof materials[number]
export const updates = news.slice().sort((a, b) => b.date.localeCompare(a.date))
export const categories = ['公共基础课', '计算机类', '通信与电子类', '其他专业课']
export const types = ['历年公开试卷', '复习重点', '知识点总结', '习题及答案', '课程笔记', '课程课件', '其他资料']
export const categoryId = (name: string) => 'category-' + categories.indexOf(name)
export const forCourse = (slug: string) => materials.filter(m => m.courses.includes(slug))
  .sort((a,b) => b.updatedAt.localeCompare(a.updatedAt))
export const canPreview = (m: Material) => m.previewable !== false && ['pdf','png','jpg','svg'].includes(m.format)
export const size = (bytes: number) => bytes < 1024 ? bytes + ' B'
  : bytes < 1048576 ? (bytes / 1024).toFixed(1) + ' KB' : (bytes / 1048576).toFixed(1) + ' MB'
