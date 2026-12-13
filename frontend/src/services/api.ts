import axios from 'axios'
import type { PodcastRunResponse } from './api-types.generated'
import type {
  BookList,
  Book,
  Research,
  CreateResearchRequest,
} from '../types'

export type PodcastRun = PodcastRunResponse

export type ThemeSearch = {
  id: number; theme: string; status: 'queued' | 'running' | 'completed' | 'failed';
  current_step: string | null; error_message: string | null;
  books: Array<{ id: number; title: string; author: string; isbn: string | null; catalog_url: string; reasoning: string; evidence_excerpt: string; evidence_url: string; author_country: string; author_evidence_excerpt: string; author_evidence_url: string }>;
}

const api = axios.create({
  baseURL: '/api',
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
})

export const authApi = {
  me: async (): Promise<{ id: number; username: string }> => (await api.get('/auth/me')).data,
  register: async (username: string, password: string, registration_code: string): Promise<{ id: number; username: string }> =>
    (await api.post('/auth/register', { username, password, registration_code })).data,
  login: async (username: string, password: string): Promise<{ id: number; username: string }> =>
    (await api.post('/auth/login', { username, password })).data,
  logout: async (): Promise<void> => { await api.post('/auth/logout') },
}

export type SavedVoice = { id: number; name: string; voice_id: string; language: 'zh' | 'en' }
export type PronunciationRule = { id: number; original: string; spoken: string }
export const voiceApi = {
  list: async (): Promise<SavedVoice[]> => (await api.get('/voices')).data,
  restore: async (voice_id: string): Promise<SavedVoice> => (await api.post('/voices/restore', { voice_id })).data,
  remove: async (id: number): Promise<void> => { await api.delete('/voices/saved/' + id) },
  rules: async (): Promise<PronunciationRule[]> => (await api.get('/voices/pronunciations')).data,
  saveRule: async (original: string, spoken: string): Promise<PronunciationRule> =>
    (await api.post('/voices/pronunciations', { original, spoken })).data,
  removeRule: async (id: number): Promise<void> => { await api.delete('/voices/pronunciations/' + id) },
}

export const healthApi = {
  checkQueue: async (queue: 'research' | 'podcast' | 'audio'): Promise<string | null> => {
    try {
      const response = await api.get('/health/deep', { timeout: 5000, validateStatus: () => true })
      const checks = response.data?.checks
      if (!checks) return '后端不可用，请检查 API 服务。'
      if (!checks.database?.ok) return '数据库不可用，请检查数据库服务。'
      if (!checks.redis?.ok) return '任务队列不可用，请检查 Redis。'
      if (checks.workers?.missing?.includes(queue)) return `任务队列不可用，请启动 ${queue} Worker。`
      return null
    } catch {
      return '后端不可用，请检查 API 服务。'
    }
  },
}

export type VoiceDefaults = { 主持人: string; 嘉宾: string }
export const configApi = {
  get: async (): Promise<{ default_voices: VoiceDefaults; douyin_voice?: string }> => (await api.get('/config')).data,
}

export type StoryboardRow = { index: number; start: number; end: number; duration_seconds: number; line: string; shot: string; visual: string; image_prompt: string }
export type Performance = { views: number; likes: number; completion_rate: number | null; like_rate: number | null; recorded_at: string | null }
export type PerformanceSummary = { total: number; items: Array<{ id: number; book_title: string; theme: string; format: string; scores: Record<string, number>; avg_score: number | null; performance: Performance }>; correlations: Record<string, number | null> }
export type HistoryItem = {
  id: number; research_id: number; book_title: string; theme: string; format: string; status: string
  favorite: boolean; batch_id: string | null; batch_index: number | null; title: string
  has_draft: boolean; excerpt: string; scores: Record<string, number>; created_at: string; performance: Performance | null
}
export type PodcastBatch = {
  batch_id: string; total: number; counts: Record<string, number>; progress_percent: number
  episodes: Array<{ run_id: number; batch_index: number; theme: string; hook: string; status: string; current_step: string | null; error_message: string | null; has_draft: boolean; title: string }>
}
export const downloadBlob = async (url: string, filename: string) => {
  const response = await api.get(url, { responseType: 'blob' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(response.data)
  a.download = filename
  a.click()
  URL.revokeObjectURL(a.href)
}

export const podcastApi = {
  createBatch: async (data: { research_id: number; episodes: Array<{ theme: string; hook?: string }>; format: 'podcast' | 'douyin'; language: 'zh' | 'en'; duration: number; style: string; audience: string }): Promise<PodcastBatch> => (await api.post('/podcasts/batch', data)).data,
  getBatch: async (batchId: string): Promise<PodcastBatch> => (await api.get(`/podcasts/batch/${batchId}`)).data,
  exportBatch: async (batchId: string) => downloadBlob(`/podcasts/batch/${batchId}/export`, `合集-${batchId.slice(0, 8)}.zip`),
  history: async (params: { q?: string; favorite_only?: boolean; format?: string }): Promise<{ total: number; items: HistoryItem[] }> => (await api.get('/podcasts/history', { params })).data,
  recordPerformance: async (id: number, data: { views: number; likes: number; completion_rate: number }): Promise<PodcastRun> => (await api.post(`/podcasts/${id}/performance`, data)).data,
  performanceSummary: async (): Promise<PerformanceSummary> => (await api.get('/podcasts/performance-summary')).data,
  setFavorite: async (id: number, favorite: boolean): Promise<PodcastRun> => (await api.post(`/podcasts/${id}/favorite`, { favorite })).data,
  regenerate: async (id: number): Promise<PodcastRun> => (await api.post(`/podcasts/${id}/regenerate`)).data,
  exportRun: async (id: number, theme: string) => downloadBlob(`/podcasts/${id}/export`, `${theme || `podcast-${id}`}.zip`),
  storyboard: async (id: number): Promise<{ theme: string; total_duration: number; rows: StoryboardRow[] }> => (await api.get(`/podcasts/${id}/storyboard`)).data,
  exportStoryboard: async (id: number, theme: string, fmt: 'md' | 'csv') => downloadBlob(`/podcasts/${id}/storyboard/export?fmt=${fmt}`, `分镜表-${theme || id}.${fmt}`),
  create: async (data: { research_id: number; format: 'podcast' | 'douyin'; speaker_count: number; language: 'zh' | 'en'; theme: string; duration: number; style: string; audience: string; reference_text: string }): Promise<PodcastRun> => (await api.post('/podcasts/', data)).data,
  get: async (id: number): Promise<PodcastRun> => (await api.get(`/podcasts/${id}`)).data,
  retry: async (id: number): Promise<PodcastRun> => (await api.post(`/podcasts/${id}/retry`)).data,
  revise: async (id: number, reviewIteration: number, issueIndices: number[]): Promise<PodcastRun> => (await api.post(`/podcasts/${id}/revise`, { review_iteration: reviewIteration, issue_indices: issueIndices })).data,
  latest: async (researchId: number): Promise<PodcastRun | null> => (await api.get(`/podcasts/research/${researchId}`)).data,
  createAudio: async (id: number, voices: Record<string, string>, accept_review_issues: boolean): Promise<PodcastRun> => (await api.post(`/podcasts/${id}/audio`, { voices, accept_review_issues })).data,
  uploadVoice: async (sample: File, transcript: string, name: string, language: 'zh' | 'en'): Promise<{ voice_id: string }> => {
    const form = new FormData()
    form.append('sample', sample)
    form.append('transcript', transcript)
    form.append('name', name)
    form.append('consent', 'true')
    form.append('language', language)
    return (await api.post('/podcasts/voices', form, { headers: { 'Content-Type': undefined }, timeout: 120000 })).data
  },
}

export type UsageTotals = { calls: number; prompt_tokens: number; completion_tokens: number; total_tokens: number; units: number; est_cost_cny: number }
export type UsageSummary = { total: UsageTotals; by_kind: Array<{ kind: string } & UsageTotals>; by_model: Array<{ kind: string; model: string } & UsageTotals>; by_run: Array<{ run_id: number; theme: string } & UsageTotals>; pricing_cny: Record<string, number> }
export const usageApi = {
  summary: async (): Promise<UsageSummary> => (await api.get('/usage/summary')).data,
  runCost: async (runId: number): Promise<{ run_id: number; theme: string; total: UsageTotals; by_kind: Array<{ kind: string } & UsageTotals> }> => (await api.get(`/usage/run/${runId}`)).data,
}

export type Metrics = { podcasts: { total: number; by_status: Record<string, number>; success_rate: number | null; duration: { count: number; p50_seconds: number | null; p90_seconds: number | null; p99_seconds: number | null }; audio: { by_status: Record<string, number>; success_rate: number | null } }; research: { total: number; by_status: Record<string, number>; success_rate: number | null }; review_scores: Record<string, { count: number; average: number; histogram: Record<string, number> }> }
export const metricsApi = {
  get: async (): Promise<Metrics> => (await api.get('/metrics')).data,
}

export const themeSearchApi = {
  create: async (theme: string, limit: number): Promise<ThemeSearch> => (await api.post('/theme-search/', { theme, limit })).data,
  get: async (id: number): Promise<ThemeSearch> => (await api.get(`/theme-search/${id}`)).data,
  latest: async (): Promise<ThemeSearch | null> => (await api.get('/theme-search/latest')).data,
}

// Books API
export const booksApi = {
  searchSingle: async (title: string, author = ''): Promise<{ books: Array<{ title: string; author: string; work_key: string | null; first_published: number | null; catalog_url: string | null; source: 'open_library' | 'web'; evidence_url?: string; evidence_excerpt?: string; identity_note?: string }>; references?: Array<{ title: string; url: string }> }> =>
    (await api.get('/books/search', { params: { title, author } })).data,
  addSingle: async (book: { title: string; author: string; work_key?: string }): Promise<Book> =>
    (await api.post('/books/single', book)).data,
  fetchAmazonList: async (listName: string, listUrl?: string): Promise<BookList> => {
    const response = await api.post('/books/lists/amazon', {
      list_name: listName,
      list_url: listUrl,
    })
    return response.data
  },

  uploadCSV: async (file: File, listName: string): Promise<BookList> => {
    const response = await api.post('/books/lists/csv', {
      csv_content: (await file.text()).replace(/^\uFEFF/, ''),
      list_name: listName,
    })
    return response.data
  },

  classifyTopics: async (listId: number): Promise<Record<string, string[]>> => {
    const response = await api.post(`/books/lists/${listId}/topics`)
    return response.data
  },

  getBookLists: async (): Promise<BookList[]> => {
    const response = await api.get('/books/lists')
    return response.data
  },

  getBookList: async (listId: number): Promise<BookList> => {
    const response = await api.get(`/books/lists/${listId}`)
    return response.data
  },

  getBook: async (bookId: number): Promise<Book> => {
    const response = await api.get(`/books/${bookId}`)
    return response.data
  },
}

// Research API
export const researchApi = {
  createResearch: async (data: CreateResearchRequest): Promise<{
    research_id: number
    job_id: string
    status: string
    message: string
  }> => {
    const response = await api.post('/research/', data)
    return response.data
  },

  createReviewArticle: async (researchId: number): Promise<{ title: string; incomplete: boolean; warnings: string[]; source_review: { considered: number; selected: number; findings: Array<{ kind: string; text: string; source_ids: number[] }>; gaps: string[] }; paragraphs: Array<{ text: string; source_ids: number[]; section: string }>; sources: Array<{ source_id: number; title: string; url: string; basis: 'page' | 'search_snippet' }> }> => {
    const response = await api.post(`/research/${researchId}/review-article`)
    return response.data
  },

  getReviewDigest: async (researchId: number): Promise<{ reviews: Array<{ source_id: number; title: string; url: string; basis: 'page' | 'search_snippet'; summary: string; points: string[] }>; incomplete: boolean }> => {
    const response = await api.get(`/research/${researchId}/reviews`)
    return response.data
  },

  getResearch: async (researchId: number): Promise<Research> => {
    const response = await api.get(`/research/${researchId}`)
    return response.data
  },

  getResearchForBook: async (bookId: number): Promise<Research[]> => {
    const response = await api.get(`/research/book/${bookId}`)
    return response.data
  },

  getJobStatus: async (jobId: string): Promise<{
    job_id: string
    status: string
    created_at: string | null
    started_at: string | null
    ended_at: string | null
    result: any
    exc_info: string | null
  }> => {
    const response = await api.get(`/research/job/${jobId}`)
    return response.data
  },
}

export default api
