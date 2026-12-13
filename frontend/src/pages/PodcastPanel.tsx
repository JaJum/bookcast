import { useEffect, useRef, useState } from 'react'
import { configApi, healthApi, metricsApi, podcastApi, usageApi, voiceApi } from '../services/api'
import type { PodcastRun, PodcastBatch, HistoryItem, PerformanceSummary, Metrics, StoryboardRow, UsageSummary, VoiceDefaults, SavedVoice, PronunciationRule } from '../services/api'
import VoiceRecorder from './VoiceRecorder'

const voiceKey = (userId: number, role: string) => `podcast_voice_${userId}_${role}`
const presetVoice = (role: string, defaults: VoiceDefaults | null) =>
  role === '主持人' ? defaults?.['主持人'] || '' : ['嘉宾', '嘉宾1'].includes(role) ? defaults?.['嘉宾'] || '' : ''

export default function PodcastPanel({ researchId, userId }: { researchId: number; userId: number }) {
  const [theme, setTheme] = useState('')
  const [format, setFormat] = useState<'podcast' | 'douyin'>('podcast')
  const [speakerCount, setSpeakerCount] = useState<number | null>(null)
  const [language, setLanguage] = useState<'zh' | 'en'>('zh')
  const [duration, setDuration] = useState(5)
  const [style, setStyle] = useState('自然口语')
  const [audience, setAudience] = useState('普通读者')
  const [reference, setReference] = useState('')
  const [voices, setVoices] = useState<Record<string, string>>({})
  const [defaultVoices, setDefaultVoices] = useState<VoiceDefaults | null>(null)
  const [savedVoices, setSavedVoices] = useState<SavedVoice[]>([])
  const [rules, setRules] = useState<PronunciationRule[]>([])
  const [originalWord, setOriginalWord] = useState('')
  const [spokenWord, setSpokenWord] = useState('')
  const [acceptReviewIssues, setAcceptReviewIssues] = useState(false)
  const [selectedIssues, setSelectedIssues] = useState<number[]>([])
  const [run, setRun] = useState<PodcastRun | null>(null)
  const [loading, setLoading] = useState(false)
  const creating = useRef(false)
  const audioCreating = useRef(false)
  const [audioSubmitting, setAudioSubmitting] = useState(false)
  const [audioError, setAudioError] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [batch, setBatch] = useState<PodcastBatch | null>(null)
  const [batchSubmitting, setBatchSubmitting] = useState(false)
  const [history, setHistory] = useState<HistoryItem[]>([])
  const [historyQuery, setHistoryQuery] = useState('')
  const [favoriteOnly, setFavoriteOnly] = useState(false)
  const loadHistory = () => { podcastApi.history({ q: historyQuery || undefined, favorite_only: favoriteOnly || undefined }).then((r) => setHistory(r.items)).catch(() => {}) }
  useEffect(loadHistory, [favoriteOnly, run?.status])
  const [storyboard, setStoryboard] = useState<StoryboardRow[] | null>(null)
  const [perfInputs, setPerfInputs] = useState<Record<number, { views: string; likes: string; completion: string }>>({})
  const [perfSummary, setPerfSummary] = useState<PerformanceSummary | null>(null)
  const loadPerfSummary = () => { podcastApi.performanceSummary().then(setPerfSummary).catch(() => {}) }
  useEffect(loadPerfSummary, [history.length])
  const [usage, setUsage] = useState<UsageSummary | null>(null)
  useEffect(() => { usageApi.summary().then(setUsage).catch(() => {}) }, [history.length, run?.status, run?.audio_status])
  const [metrics, setMetrics] = useState<Metrics | null>(null)
  useEffect(() => { metricsApi.get().then(setMetrics).catch(() => {}) }, [history.length, run?.status, run?.audio_status])

  useEffect(() => {
    let active = true
    const refreshVoices = () => { voiceApi.list().then(items => { if (active) setSavedVoices(items) }).catch(() => {}) }
    refreshVoices()
    voiceApi.rules().then(items => { if (active) setRules(items) }).catch(() => {})
    window.addEventListener('focus', refreshVoices)
    return () => { active = false; window.removeEventListener('focus', refreshVoices) }
  }, [])

  useEffect(() => {
    let active = true
    const load = () => configApi.get().then(({ default_voices, douyin_voice }) => {
      if (!active) return
      setDefaultVoices(douyin_voice ? { ...default_voices, '抖音旁白·低沉男声': douyin_voice } as VoiceDefaults : default_voices)
    }).catch(() => { if (active) setError('无法获取默认音色，请检查后端服务。') })
    load()
    window.addEventListener('focus', load)
    return () => { active = false; window.removeEventListener('focus', load) }
  }, [])

  const updateVoice = (role: string, value: string) => {
    const key = voiceKey(userId, role)
    if (value && value !== presetVoice(role, defaultVoices)) localStorage.setItem(key, value)
    else localStorage.removeItem(key)
    setVoices((previous) => ({ ...previous, [role]: value }))
  }

  useEffect(() => {
    let active = true
    setRun(null)
    setVoices({})
    setError(null)
    setAudioError(null)
    setAcceptReviewIssues(false)
    setSelectedIssues([])
    setStoryboard(null)
    podcastApi.latest(researchId).then((result) => { if (active) setRun(result) }).catch(() => { if (active) setError('无法加载播客任务。') })
    return () => { active = false }
  }, [researchId])

  const activeSpeakers = run?.speakers?.length ? run.speakers : ['主持人', '嘉宾']
  const speakerKey = activeSpeakers.join('|')
  useEffect(() => {
    if (!run || !defaultVoices) return
    setVoices((previous) => {
      const next = { ...previous }
      for (const role of activeSpeakers) {
        if (!(role in next)) {
          const legacyKey = role === '主持人' ? 'podcast_host_voice' : role === '嘉宾' ? 'podcast_guest_voice' : `podcast_voice_${role}`
          const legacy = localStorage.getItem(legacyKey)
          if (legacy && legacy !== presetVoice(role, defaultVoices)) {
            voiceApi.restore(legacy).then(() => {
              localStorage.removeItem(legacyKey)
              voiceApi.list().then(setSavedVoices).catch(() => {})
            }).catch(() => {})
          }
          next[role] = localStorage.getItem(voiceKey(userId, role)) || presetVoice(role, defaultVoices)
        }
      }
      return next
    })
  }, [run?.id, speakerKey, defaultVoices, userId])

  useEffect(() => {
    if (!run || !(['queued', 'running'].includes(run.status) || ['queued', 'running'].includes(run.audio_status || ''))) return
    let active = true
    let timer: number
    const poll = async () => {
      try {
        const result = await podcastApi.get(run.id)
        if (active) setRun(result)
      } catch {
        // The health check below explains which dependency is unavailable.
      } finally {
        const issue = await healthApi.checkQueue(['queued', 'running'].includes(run.audio_status || '') ? 'audio' : 'podcast')
        if (active) setError(issue)
        if (active) timer = window.setTimeout(poll, 3000)
      }
    }
    timer = window.setTimeout(poll, 3000)
    return () => { active = false; window.clearTimeout(timer) }
  }, [run?.id, run?.status, run?.audio_status])

  const busy = loading || !!run && ['queued', 'running'].includes(run.status)
  const submit = async () => {
    if (creating.current) return
    if (format === 'podcast' && !speakerCount) { setError('请先选择播客人数。'); return }
    creating.current = true
    setLoading(true)
    setError(null)
    setAcceptReviewIssues(false)
    setSelectedIssues([])
    try {
      setRun(await podcastApi.create({ research_id: researchId, format, speaker_count: format === 'douyin' ? 1 : speakerCount!, language, theme: theme.trim(), duration: format === 'douyin' ? 2 : duration, style, audience, reference_text: reference }))
    } catch (err: any) {
      const detail = err.response?.data?.detail
      setError(typeof detail === 'object' ? `${detail.message}（任务 #${detail.run_id}）` : detail || '创建播客任务失败，请重试。')
      if (err.response?.status === 409) podcastApi.latest(researchId).then(setRun).catch(() => {})
    } finally { creating.current = false; setLoading(false) }
  }
  const createAudio = async () => {
    if (!run || audioCreating.current) return
    audioCreating.current = true
    setAudioSubmitting(true)
    setAudioError(null)
    const selectedVoices = Object.fromEntries(activeSpeakers.map((role) => [role, (voices[role] || '').trim()]))
    try { setRun(await podcastApi.createAudio(run.id, selectedVoices, acceptReviewIssues)) }
    catch (err: any) { setAudioError(typeof err.response?.data?.detail === 'string' ? err.response.data.detail : '创建配音任务失败，请重试。') }
    finally { audioCreating.current = false; setAudioSubmitting(false) }
  }
  const retry = async () => {
    if (!run || loading) return
    setLoading(true)
    setError(null)
    try { setRun(await podcastApi.retry(run.id)) }
    catch (err: any) { setError(err.response?.data?.detail?.message || err.response?.data?.detail || '续跑失败，请检查任务队列。') }
    finally { setLoading(false) }
  }
  const revise = async () => {
    const reviews = run?.result?.reviews
    const review = reviews?.[reviews.length - 1]
    if (!run || !review || !selectedIssues.length || loading) return
    setLoading(true)
    setError(null)
    try {
      setRun(await podcastApi.revise(run.id, review.iteration, selectedIssues))
      setSelectedIssues([])
      setAcceptReviewIssues(false)
    } catch (err: any) {
      const detail = err.response?.data?.detail
      setError(typeof detail === 'object' ? detail.message : detail || '按所选意见修改失败，请重试。')
    } finally { setLoading(false) }
  }

  const createBatch = async (episodes: Array<{ theme: string; hook?: string }>) => {
    if (batchSubmitting || !episodes.length) return
    setBatchSubmitting(true)
    setError(null)
    try {
      setBatch(await podcastApi.createBatch({ research_id: researchId, episodes, format: 'douyin', language, duration: 2, style, audience }))
    } catch (err: any) {
      const detail = err.response?.data?.detail
      setError(typeof detail === 'object' ? detail.message : detail || '批量排队失败，请重试。')
    } finally { setBatchSubmitting(false) }
  }
  useEffect(() => {
    if (!batch || !batch.episodes.some((ep) => ['queued', 'running'].includes(ep.status))) return
    const timer = window.setTimeout(() => { podcastApi.getBatch(batch.batch_id).then(setBatch).catch(() => {}) }, 3000)
    return () => window.clearTimeout(timer)
  }, [batch])

  const result = run?.result
  const pack = result?.publish_pack
  const lastDraft = result?.drafts?.[result.drafts.length - 1]
  const lastReview = result?.reviews?.[result.reviews.length - 1]
  return <div className={format === 'douyin' ? 'bg-zinc-950 text-zinc-100 shadow-2xl rounded-2xl p-6 mb-6 border border-rose-900/50 [&_input]:bg-zinc-900 [&_input]:text-zinc-100 [&_input]:border-zinc-700 [&_select]:bg-zinc-900 [&_select]:text-zinc-100 [&_select]:border-zinc-700 [&_textarea]:bg-zinc-900 [&_textarea]:text-zinc-100 [&_textarea]:border-zinc-700 [&_.bg-rose-50]:bg-zinc-900 [&_.bg-amber-50]:bg-zinc-900 [&_.bg-gray-50]:bg-zinc-900 [&_.text-gray-800]:text-zinc-100 [&_.text-gray-600]:text-zinc-400 [&_.text-gray-500]:text-zinc-400 [&_.text-amber-700]:text-amber-300 [&_.text-amber-800]:text-amber-300 [&_.text-red-700]:text-red-400 [&_.text-green-700]:text-green-400 [&_.text-rose-700]:text-rose-300 [&_.text-blue-700]:text-blue-400 [&_.text-blue-600]:text-blue-400' : 'bg-white shadow rounded-lg p-6 mb-6'}>
    <h2 className={format === 'douyin' ? 'text-2xl font-black tracking-tight bg-gradient-to-r from-rose-500 via-fuchsia-400 to-cyan-300 bg-clip-text text-transparent' : 'text-lg font-semibold text-gray-900'}>{format === 'douyin' ? '抖音爆款 · 人物传工厂' : '播客文稿'}</h2>
    <div className="flex gap-2 mt-3">
      <button onClick={() => setFormat('podcast')} className={`px-4 py-2 rounded-full font-medium transition ${format === 'podcast' ? 'bg-blue-600 text-white' : 'border border-gray-300 text-gray-500'}`}>播客</button>
      <button onClick={() => setFormat('douyin')} className={`px-4 py-2 rounded-full font-bold transition ${format === 'douyin' ? 'bg-gradient-to-r from-rose-600 to-fuchsia-600 text-white shadow-lg shadow-rose-900/50' : 'border border-rose-300 text-rose-600'}`}>抖音爆款</button>
    </div>
    <p className={format === 'douyin' ? 'text-sm text-zinc-400 mt-2' : 'text-sm text-gray-500 mt-2'}>{format === 'douyin' ? '2 分钟讲完一个人的一生：命运反差、名场面锚点、弹幕金句，生成完附发布包，复制就能发。' : '选择人数后，由策划、资料研究、撰稿和评审 Agent 生成文稿；未通过时最多修改两轮。评审后可单独配音。'}</p>
    <div className="grid gap-3 md:grid-cols-2 mt-4">
      {format === 'podcast' && <label className="text-sm">播客人数（必选）<select value={speakerCount ?? ''} onChange={(e) => setSpeakerCount(e.target.value ? Number(e.target.value) : null)} className="mt-1 w-full rounded border px-3 py-2"><option value="">请选择人数</option><option value="1">单人讲述</option><option value="2">双人对谈</option><option value="3">三人圆桌</option><option value="4">四人圆桌</option></select></label>}
      <label className="text-sm">文稿语言<select value={language} onChange={(e) => setLanguage(e.target.value as 'zh' | 'en')} className="mt-1 w-full rounded border px-3 py-2"><option value="zh">中文</option><option value="en">English</option></select></label>
      <label className="text-sm">{format === 'douyin' ? '人物 / 事件（必填，越聚焦越爆）' : '播客主题（可留空）'}<input value={theme} onChange={(e) => setTheme(e.target.value)} maxLength={200} className="mt-1 w-full rounded border px-3 py-2" placeholder={format === 'douyin' ? '例如：罗辑人物传 / 古筝行动 / 宋江' : '例如：这本书如何描写友情'} /></label>
      {format === 'douyin' && <div className="flex flex-wrap gap-2 md:col-span-2">{['罗辑人物传', '章北海人物传', '维德人物传', '宋江人物传', '古筝行动', '面壁计划'].map((preset) => <button key={preset} type="button" onClick={() => setTheme(preset)} className="px-3 py-1 rounded-full border border-rose-800 text-rose-300 text-sm hover:bg-rose-950">{preset}</button>)}</div>}
      <label className="text-sm">目标时长（分钟）<input type="number" value={duration} onChange={(e) => setDuration(Number(e.target.value))} min={2} max={20} className="mt-1 w-full rounded border px-3 py-2" /></label>
      <label className="text-sm">表达风格<select value={style} onChange={(e) => setStyle(e.target.value)} className="mt-1 w-full rounded border px-3 py-2"><option>自然口语</option><option>专业深入</option><option>轻松活泼</option><option>毒舌犀利</option><option>温情治愈</option><option>悬疑钩子</option><option>热血燃向</option></select></label>
      <label className="text-sm">目标听众<input value={audience} onChange={(e) => setAudience(e.target.value)} maxLength={100} className="mt-1 w-full rounded border px-3 py-2" /></label>
    </div>
    <label className="block text-sm mt-4">参考文章或笔记（可选，最多 2 万字）<textarea value={reference} onChange={(e) => setReference(e.target.value)} maxLength={20000} rows={3} className="mt-1 w-full rounded border px-3 py-2" placeholder="粘贴你有权使用的文字" /></label>
    <label className="block text-sm text-gray-600 mt-2">或导入 TXT / Markdown：<input type="file" accept=".txt,.md,text/plain,text/markdown" className="ml-2" onChange={async (event) => { const file = event.target.files?.[0]; if (!file) return; const text = await file.text(); if (text.length > 20000) { setError('参考文章超过 2 万字，请精简后再导入。'); return }; setReference(text); setError(null) }} /></label>
    <button onClick={submit} disabled={busy || (format === 'podcast' && !speakerCount) || duration < 2 || duration > 20 || !Number.isInteger(duration)} className="mt-4 px-4 py-2 rounded bg-blue-600 text-white disabled:bg-gray-400">{busy ? '正在生成…' : format === 'douyin' ? '生成抖音爆款文案' : '生成播客稿'}</button>
    {run && <p className="text-sm mt-3 text-gray-600">语言：{run.language === 'en' ? 'English' : '中文'} · 角色：{activeSpeakers.join('、')} · 任务状态：{run.current_step || (run.status === 'queued' ? '等待队列' : run.status)}</p>}
    {run?.status === 'needs_revision' && <p className="text-sm mt-2 text-amber-700">稿件已生成，但未通过事实与格式评审。请选择下方意见修改；确认问题后也可生成试听音频。</p>}
    {(error || run?.error_message) && <p className="text-sm mt-2 text-red-700">{error || run?.error_message}</p>}
    {run?.status === 'failed' && <button onClick={retry} disabled={loading} className="mt-3 px-4 py-2 rounded border border-blue-600 text-blue-700 disabled:opacity-50">{loading ? '正在续跑…' : '从最近检查点续跑'}</button>}
    {result && lastDraft && <div className="mt-5 space-y-4">
      <div className={lastReview?.approved ? 'text-green-700' : 'text-amber-700'}>{lastReview?.approved ? 'AI 评审通过，事实仍需人工核查' : '未通过评审，请根据意见人工修改'} · 共 {result.drafts.length} 版 · 预计 {lastReview?.estimated_minutes ?? '—'} 分钟</div>
      {lastReview?.scores && Object.keys(lastReview.scores).length > 0 && <div className="grid grid-cols-2 md:grid-cols-4 gap-2">{([['hook','钩子'],['specificity','具体细节'],['dynamics','交锋/代入'],['pacing','节奏']] as const).filter(([k]) => lastReview.scores?.[k] != null).map(([k, label]) => <div key={k} className="rounded-lg bg-zinc-900 text-zinc-100 p-3"><div className="text-xs text-zinc-400">{label}</div><div className="text-2xl font-black">{lastReview.scores?.[k]}<span className="text-sm text-zinc-500">/5</span></div><div className="h-1.5 rounded bg-zinc-800 mt-1"><div className="h-1.5 rounded bg-gradient-to-r from-rose-500 to-cyan-300" style={{ width: `${(lastReview.scores?.[k] || 0) * 20}%` }} /></div></div>)}</div>}
      {!!result.warnings?.length && <p className="text-sm text-amber-700">{result.warnings.join(' ')}</p>}
      {lastReview?.issues?.length ? <div className="bg-amber-50 p-3 rounded text-sm"><strong>评审意见</strong>{run.status === 'needs_revision' && <button type="button" onClick={() => setSelectedIssues(selectedIssues.length === lastReview.issues.length ? [] : lastReview.issues.map((_, i) => i))} className="ml-3 px-3 py-1 rounded-full border border-amber-400 text-amber-700 text-xs hover:bg-amber-100">{selectedIssues.length === lastReview.issues.length ? '取消全选' : '一键全选'}</button>}<ul className="space-y-2 mt-2">{lastReview.issues.map((item, i) => <li key={i}>{run.status === 'needs_revision' ? <label className="flex items-start gap-2"><input type="checkbox" checked={selectedIssues.includes(i)} onChange={() => setSelectedIssues((previous) => previous.includes(i) ? previous.filter((index) => index !== i) : [...previous, i])} className="mt-1" /><span>{item}</span></label> : item}</li>)}</ul>{run.status === 'needs_revision' && <><button type="button" onClick={revise} disabled={loading || !selectedIssues.length} className="mt-3 px-4 py-2 rounded bg-blue-600 text-white disabled:bg-gray-400">{loading ? '正在提交修改…' : '按所选意见修改文稿'}</button><p className="text-gray-600 mt-2">保留当前版本，新稿会再次经过评审。</p></>}</div> : null}
      <details className="text-sm border rounded p-3"><summary className="cursor-pointer">策划大纲与证据缺口</summary><p className="mt-2">{result.plan?.premise}</p><ul className="list-disc ml-5 mt-2">{result.plan?.outline?.map((part, i) => <li key={i}>{part.title}（{part.minutes} 分钟）：{part.focus}</li>)}</ul>{result.evidence?.gaps?.map((gap, i) => <p className="text-amber-700 mt-1" key={i}>资料缺口：{gap}</p>)}</details>
      <div className="flex items-center gap-2"><span className="text-xs px-2 py-1 rounded-full bg-zinc-900 text-zinc-200">正文 {lastDraft.content.replace(/主持人：/g, '').length} 字 · 约 {lastReview?.estimated_minutes ?? '—'} 分钟</span>
      <button type="button" onClick={() => navigator.clipboard?.writeText(lastDraft.content.replace(/^主持人：/gm, ''))} className="px-3 py-1 rounded-full bg-gradient-to-r from-rose-600 to-fuchsia-600 text-white text-xs font-bold">一键复制口播稿（去角色标签）</button></div>
      <div className="whitespace-pre-wrap text-gray-800 leading-7 border rounded p-4">{lastDraft.content}</div>
      <div className="border rounded p-4">
        <div className="flex flex-wrap items-center gap-2">
          <strong>逐句分镜表</strong>
          <button type="button" className="px-3 py-1 rounded bg-blue-600 text-white text-sm" onClick={() => podcastApi.storyboard(run.id).then((r) => setStoryboard(r.rows)).catch(() => setError('生成分镜表失败。'))}>生成分镜表</button>
          {storyboard && <>
            <button type="button" className="px-3 py-1 rounded border text-sm" onClick={() => podcastApi.exportStoryboard(run.id, run.theme, 'md').catch(() => setError('导出分镜表失败。'))}>导出 Markdown</button>
            <button type="button" className="px-3 py-1 rounded border text-sm" onClick={() => podcastApi.exportStoryboard(run.id, run.theme, 'csv').catch(() => setError('导出分镜表失败。'))}>导出 CSV</button>
            <button type="button" className="px-3 py-1 rounded border text-sm" onClick={() => navigator.clipboard?.writeText(storyboard.map((r) => r.image_prompt).join('\n'))}>复制全部生图提示词</button>
          </>}
        </div>
        {storyboard && <div className="overflow-x-auto mt-3"><table className="text-sm w-full">
          <thead><tr className="text-left"><th className="pr-2">#</th><th className="pr-2">时间</th><th className="pr-2">口播句</th><th className="pr-2">景别</th><th className="pr-2">画面描述</th><th>生图提示词</th></tr></thead>
          <tbody>{storyboard.map((row) => <tr key={row.index} className="border-t align-top">
            <td className="pr-2 py-1">{row.index}</td>
            <td className="pr-2 py-1 whitespace-nowrap">{row.start.toFixed(1)}–{row.end.toFixed(1)}s</td>
            <td className="pr-2 py-1">{row.line}</td><td className="pr-2 py-1 whitespace-nowrap">{row.shot}</td>
            <td className="pr-2 py-1">{row.visual}</td><td className="py-1">{row.image_prompt}</td>
          </tr>)}</tbody>
        </table></div>}
      </div>
      {pack && <div className="border border-rose-200 bg-rose-50 rounded p-4 text-sm space-y-2">
        <div className="flex items-center justify-between"><div className="font-semibold text-rose-700">抖音发布包（直接复制发布）</div>
        <button type="button" onClick={() => navigator.clipboard?.writeText(`${pack.title}\n${pack.description}\n${(pack.hashtags || []).map((tag: string) => tag.startsWith('#') ? tag : `#${tag}`).join(' ')}`)} className="px-3 py-1 rounded-full bg-rose-600 text-white text-xs font-bold">一键复制标题+简介+话题</button></div>
        <p><strong>标题：</strong>{pack.title}</p>
        <p><strong>封面大字：</strong>{pack.cover_text}</p>
        <p><strong>简介：</strong>{pack.description}</p>
        <p><strong>话题：</strong>{(pack.hashtags || []).map((tag: string) => tag.startsWith('#') ? tag : `#${tag}`).join(' ')}</p>
        <p><strong>置顶评论：</strong>{pack.pinned_comment}</p>
        {pack.cover_prompt && <p><strong>封面图提示词：</strong>{pack.cover_prompt}</p>}
        {pack.next_episode && <p><strong>下一期推荐：</strong>{pack.next_episode}</p>}
        {!!pack.voice_notes?.length && <p><strong>配音情绪：</strong>{pack.voice_notes.map((v: any) => `「${v.line}」${v.note}`).join('；')}</p>}
        {!!pack.series_plan?.length && <div><strong>合集连载规划（点主题直接填入）：</strong><div className="flex flex-wrap gap-2 mt-1">{pack.series_plan.map((ep: any, i: number) => <button key={i} type="button" title={ep.hook} onClick={() => setTheme(ep.theme)} className="px-3 py-1 rounded-full border border-rose-400 text-rose-700 hover:bg-rose-950">{ep.theme}</button>)}</div><ul className="list-disc ml-5 mt-1">{pack.series_plan.map((ep: any, i: number) => <li key={i}>{ep.theme}：{ep.hook}</li>)}</ul>
        <button type="button" disabled={batchSubmitting} onClick={() => createBatch(pack.series_plan.map((ep: any) => ({ theme: ep.theme, hook: ep.hook })))} className="mt-2 px-4 py-2 rounded bg-gradient-to-r from-rose-600 to-fuchsia-600 text-white font-bold disabled:opacity-50">{batchSubmitting ? '正在排队…' : `一键批量生成合集（${pack.series_plan.length} 集）`}</button></div>}
        {batch && <div className="border border-rose-800 rounded p-3 mt-2">
          <div className="flex items-center justify-between"><strong>合集进度 {batch.progress_percent}%</strong>
          <button type="button" onClick={() => podcastApi.exportBatch(batch.batch_id).catch(() => setError('导出合集失败，请重试。'))} className="px-3 py-1 rounded bg-rose-600 text-white text-xs font-bold">导出整包 zip（文案/字幕/发布包）</button></div>
          <div className="h-1.5 rounded bg-zinc-800 mt-2"><div className="h-1.5 rounded bg-gradient-to-r from-rose-500 to-cyan-300" style={{ width: `${batch.progress_percent}%` }} /></div>
          <ul className="mt-2 space-y-1">{batch.episodes.map((ep) => <li key={ep.run_id}>{ep.batch_index + 1}. {ep.theme} — {ep.status === 'completed' ? '✅ 已完成' : ep.status === 'needs_revision' ? '⚠️ 待评审确认' : ep.status === 'failed' ? `❌ 失败：${ep.error_message || ''}` : ep.current_step || '排队中…'}{ep.title ? `《${ep.title}》` : ''}</li>)}</ul>
        </div>}
        <button type="button" className="mt-2 px-3 py-1 rounded bg-rose-600 text-white" onClick={() => {
          const lines = lastDraft.content.replace(/^[^：\n]{1,6}：/gm, '').split(/(?<=[。！？…])|\n+/).map((s: string) => s.trim()).filter(Boolean)
          let t = 0; const fmt = (s: number) => { const m = Math.floor(s / 60), sec = (s % 60).toFixed(1); return `00:${String(m).padStart(2, '0')}:${sec.padStart(4, '0')}`.replace('.', ',') }
          const srt = lines.map((line: string, i: number) => { const dur = Math.max(1.2, line.length / 4.2); const block = `${i + 1}\n${fmt(t)} --> ${fmt(t + dur)}\n${line}\n`; t += dur; return block }).join('\n')
          const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([srt], { type: 'text/plain' })); a.download = 'douyin-subtitles.srt'; a.click()
        }}>下载字幕 SRT</button>
      </div>}
      {lastReview && <div className="border rounded p-4 space-y-3">
        <strong>分角色配音</strong>
        <p className="text-sm text-gray-500">每位角色单独设置音色；录制后的音色保存在账号中，下次可直接选择。配音会调用 SiliconFlow 语音接口。</p>
        {!lastReview.approved && <label className="flex items-start gap-2 text-sm text-amber-800"><input type="checkbox" checked={acceptReviewIssues} onChange={(e) => setAcceptReviewIssues(e.target.checked)} className="mt-1" /><span>这份文稿未通过 AI 评审。我已查看上方问题，仍要生成试听音频。</span></label>}
        <div className="grid gap-3 md:grid-cols-2">
          {activeSpeakers.map((role) => <label className="text-sm" key={role}>{role}音色<select value={voices[role] || ''} onChange={(e) => updateVoice(role, e.target.value)} className="mt-1 w-full rounded border px-3 py-2"><option value="">请选择音色</option>{defaultVoices && Object.entries(defaultVoices).map(([name, id]) => <option key={id} value={id}>预设：{name}</option>)}{savedVoices.filter(item => item.language === run.language).map(item => <option key={item.id} value={item.voice_id}>我的音色：{item.name}</option>)}</select></label>)}
        </div>
        <VoiceRecorder key={run.language} roles={activeSpeakers} language={run.language} onVoice={(role, id) => { updateVoice(role, id); voiceApi.list().then(setSavedVoices).catch(() => {}) }} />
        <div className="border rounded p-3 text-sm space-y-2"><strong>发音替换</strong><p className="text-gray-600">试听发现读错时，填写文稿原词和希望听到的读法。保存后重新配音；文稿文字不变。</p><div className="flex gap-2"><input aria-label="文稿原词" value={originalWord} onChange={e => setOriginalWord(e.target.value)} placeholder="例如 Cixin Liu" className="border rounded px-2 py-1" /><input aria-label="替代读法" value={spokenWord} onChange={e => setSpokenWord(e.target.value)} placeholder="例如 Tsee shin Lyoo" className="border rounded px-2 py-1" /><button className="bg-blue-600 text-white rounded px-3" onClick={async () => { try { await voiceApi.saveRule(originalWord, spokenWord); setRules(await voiceApi.rules()); setOriginalWord(''); setSpokenWord(''); setError(null) } catch (err: any) { setError(err.response?.data?.detail || '保存读法失败。') } }}>保存读法</button></div>{rules.map(item => <div key={item.id}>{item.original} → {item.spoken} <button className="text-red-700 underline" onClick={async () => { await voiceApi.removeRule(item.id); setRules(await voiceApi.rules()) }}>删除</button></div>)}</div>
        <button onClick={createAudio} disabled={audioSubmitting || !activeSpeakers.every((role) => voices[role]?.trim()) || (!lastReview.approved && !acceptReviewIssues) || ['queued', 'running'].includes(run.audio_status || '')} className="px-4 py-2 rounded bg-blue-600 text-white disabled:bg-gray-400">{audioSubmitting ? '正在提交…' : ['queued', 'running'].includes(run.audio_status || '') ? '正在配音…' : lastReview.approved ? '生成播客音频' : '生成试听音频'}</button>
        {!activeSpeakers.every((role) => voices[role]?.trim()) && <p className="text-sm text-amber-700">请先为每位角色选择音色。</p>}
        {!lastReview.approved && !acceptReviewIssues && <p className="text-sm text-amber-700">请先勾选上方的评审问题确认框，或按评审意见修改文稿。</p>}
        {audioError && <p className="text-sm text-red-700">{audioError}</p>}
        {run.audio_step && <p className="text-sm text-gray-600">{run.audio_step}</p>}
        {run.audio_error && <p className="text-sm text-red-700">{run.audio_error}</p>}
        {run.audio_url && <><audio key={run.audio_url} controls src={run.audio_url} className="w-full" /><a href={run.audio_url} download className="text-sm text-blue-600 underline">下载 WAV 音频</a></>}
      </div>}
      {result.drafts.length > 1 && <details className="text-sm border rounded p-3"><summary className="cursor-pointer">查看之前的脚本版本</summary>{result.drafts.slice(0, -1).map((draft) => <div key={draft.iteration} className="mt-3"><strong>第 {draft.iteration} 版</strong><p className="whitespace-pre-wrap mt-2">{draft.content}</p></div>)}</details>}
      <details className="text-sm border rounded p-3"><summary className="cursor-pointer">查看资料来源和各版评审</summary><ul className="mt-2 space-y-1">{result.sources.map((source) => <li key={source.source_id}>[{source.source_id}] {/^https?:\/\//i.test(source.url) ? <a className="text-blue-600 underline" href={source.url} target="_blank" rel="noopener noreferrer">{source.title}</a> : source.title}（{source.source_type}）</li>)}</ul>{result.reviews.map((review) => <p key={review.iteration} className="mt-2">第 {review.iteration} 版：{review.approved ? '通过' : '未通过'}；{review.summary} {review.issues.join('；')}</p>)}</details>
    </div>}
    <div className="mt-6 border-t pt-4">
      <strong>稿件历史库</strong>
      <div className="flex flex-wrap items-center gap-2 mt-2">
        <input value={historyQuery} onChange={(e) => setHistoryQuery(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') loadHistory() }} placeholder="搜索主题 / 书名 / 正文" className="rounded border px-3 py-1 text-sm" />
        <button type="button" onClick={loadHistory} className="px-3 py-1 rounded border text-sm">搜索</button>
        <label className="text-sm flex items-center gap-1"><input type="checkbox" checked={favoriteOnly} onChange={(e) => setFavoriteOnly(e.target.checked)} />只看收藏</label>
      </div>
      {perfSummary && perfSummary.total > 0 && <div className="border rounded p-3 mt-2 text-sm bg-gray-50">
        <strong>评审分 vs 真实数据</strong>（已录入 {perfSummary.total} 集）
        <p className="text-gray-600 mt-1">相关性（-1~1，≥3 集才计算）：均分↔完播率 {perfSummary.correlations.avg_score_vs_completion ?? '数据不足'} · 均分↔点赞率 {perfSummary.correlations.avg_score_vs_like_rate ?? '数据不足'} · 钩子分↔播放 {perfSummary.correlations.hook_vs_views ?? '数据不足'} · 钩子分↔完播率 {perfSummary.correlations.hook_vs_completion ?? '数据不足'}</p>
        <ul className="mt-1 space-y-1">{perfSummary.items.map((i) => <li key={i.id}>{i.theme || i.book_title}：评审均分 {i.avg_score ?? '—'}/5（钩子 {i.scores?.hook ?? '—'}）→ 播放 {i.performance.views} · 点赞 {i.performance.likes}（{i.performance.like_rate ?? '—'}%）· 完播 {i.performance.completion_rate ?? '—'}%</li>)}</ul>
      </div>}
      {usage && usage.total.calls > 0 && <div className="border rounded p-3 mt-2 text-sm bg-gray-50">
        <strong>成本核算</strong>（估算，单价可在后端 .env 调整）：累计 ¥{usage.total.est_cost_cny.toFixed(4)} · {usage.total.calls} 次调用 · {usage.total.total_tokens} tokens
        <p className="text-gray-600 mt-1">{usage.by_kind.map((k) => `${k.kind === 'llm' ? 'LLM' : k.kind === 'tts' ? 'TTS 配音' : '搜索'} ¥${k.est_cost_cny.toFixed(4)}（${k.calls} 次${k.kind === 'llm' ? `，${k.total_tokens} tokens` : k.kind === 'tts' ? `，${k.units} 字` : `，${k.units} 次查询`}）`).join(' · ')}</p>
        {!!usage.by_run.length && <ul className="mt-1 space-y-1">{usage.by_run.slice(0, 10).map((r) => <li key={r.run_id}>单集成本：{r.theme || `稿件 #${r.run_id}`} ¥{r.est_cost_cny.toFixed(4)}（{r.calls} 次调用，{r.total_tokens} tokens）</li>)}</ul>}
      </div>}
      {metrics && metrics.podcasts.total > 0 && <div className="border rounded p-3 mt-2 text-sm bg-gray-50">
        <strong>运行指标</strong>：稿件 {metrics.podcasts.total} 集 · 成功率 {metrics.podcasts.success_rate != null ? `${Math.round(metrics.podcasts.success_rate * 100)}%` : '—'} · 耗时 p50 {metrics.podcasts.duration.p50_seconds ?? '—'}s / p90 {metrics.podcasts.duration.p90_seconds ?? '—'}s · 配音成功率 {metrics.podcasts.audio.success_rate != null ? `${Math.round(metrics.podcasts.audio.success_rate * 100)}%` : '—'} · 研究成功率 {metrics.research.success_rate != null ? `${Math.round(metrics.research.success_rate * 100)}%` : '—'}
        {!!Object.keys(metrics.review_scores).length && <p className="text-gray-600 mt-1">评审分分布：{Object.entries(metrics.review_scores).map(([name, d]) => `${name} 均分 ${d.average}/5（${Object.entries(d.histogram).filter(([, n]) => n > 0).map(([score, n]) => `${score}分×${n}`).join('、')}）`).join(' · ')}</p>}
      </div>}
      {!history.length && <p className="text-sm text-gray-500 mt-2">暂无稿件，生成后会自动归档到这里，刷新不丢失。</p>}
      <ul className="mt-2 space-y-2 text-sm">{history.map((item) => <li key={item.id} className="border rounded p-3">
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" title={item.favorite ? '取消收藏' : '收藏'} onClick={async () => { await podcastApi.setFavorite(item.id, !item.favorite).catch(() => {}); loadHistory() }} className="text-lg">{item.favorite ? '⭐' : '☆'}</button>
          <strong>{item.theme || item.book_title}</strong>
          <span className="text-gray-500">{item.book_title} · {item.format === 'douyin' ? '抖音' : '播客'} · {item.status}{item.batch_id ? ` · 合集第${(item.batch_index ?? 0) + 1}集` : ''} · {new Date(item.created_at).toLocaleString()}</span>
          {item.scores?.hook != null && <span>钩子 {item.scores.hook}/5</span>}
        </div>
        {item.title && <p>《{item.title}》</p>}
        {item.excerpt && <p className="text-gray-500">{item.excerpt}…</p>}
        {item.performance && <p className="text-green-700">📊 播放 {item.performance.views} · 点赞 {item.performance.likes}（点赞率 {item.performance.like_rate ?? '—'}%）· 完播率 {item.performance.completion_rate ?? '—'}%</p>}
        <div className="flex flex-wrap gap-2 mt-1 items-center">
          <span className="text-gray-500">录入数据：</span>
          {(['views', 'likes', 'completion'] as const).map((field) => <input key={field} type="number" min="0" placeholder={field === 'views' ? '播放量' : field === 'likes' ? '点赞' : '完播率%'} className="w-24 rounded border px-2 py-1" value={perfInputs[item.id]?.[field] ?? ''} onChange={(e) => setPerfInputs((prev) => ({ ...prev, [item.id]: { ...(prev[item.id] || { views: '', likes: '', completion: '' }), [field]: e.target.value } }))} />)}
          <button type="button" className="px-2 py-1 rounded border" onClick={async () => { const v = perfInputs[item.id]; if (!v?.views) { setError('请先填播放量。'); return } try { await podcastApi.recordPerformance(item.id, { views: Number(v.views), likes: Number(v.likes || 0), completion_rate: Number(v.completion || 0) }); loadHistory(); loadPerfSummary() } catch (err: any) { setError(err.response?.data?.detail || '录入失败，请检查数字（完播率 0-100、点赞≤播放）。') } }}>保存</button>
        </div>
        <div className="flex gap-2 mt-1">
          <button type="button" className="px-2 py-1 rounded border" onClick={() => podcastApi.get(item.id).then(setRun).catch(() => setError('加载稿件失败。'))}>查看</button>
          <button type="button" className="px-2 py-1 rounded border" onClick={async () => { try { setRun(await podcastApi.regenerate(item.id)); loadHistory() } catch (err: any) { setError(err.response?.data?.detail?.message || err.response?.data?.detail || '再生成失败。') } }}>再生成一版</button>
          {item.has_draft && <button type="button" className="px-2 py-1 rounded border" onClick={() => podcastApi.exportRun(item.id, item.theme).catch(() => setError('导出失败。'))}>导出 zip</button>}
        </div>
      </li>)}</ul>
    </div>
  </div>
}
