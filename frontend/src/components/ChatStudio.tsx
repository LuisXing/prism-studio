import React, { useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Bot,
  Brain,
  ChevronDown,
  ChevronUp,
  Copy,
  Cpu,
  Loader2,
  Send,
  Sliders,
  Sparkles,
  Square,
  Trash2,
  User,
  Wand2,
} from 'lucide-react'
import { api } from '../api/client'
import { copyTextToClipboard } from '../utils/clipboard'
import type {
  JobItem,
  ModelSpec,
  WorkerNode,
} from '../types'

interface Props {
  models: ModelSpec[]
  workers: WorkerNode[]
  jobs: JobItem[]
  selectedWorkerId: string
  setSelectedWorkerId: (id: string) => void
  onJobCreated: (job: JobItem) => void
  onCancelJob: (jobId: string) => void
  onSendPromptToStudio: (promptText: string) => void
  onGoCompute: () => void
  allowComputeTab?: boolean
  onToast: (msg: string, type?: 'info' | 'success' | 'error') => void
}

interface ChatTurn {
  id: string
  role: 'user' | 'assistant'
  content: string
  thinking?: string
  modelId?: string
  jobId?: string
  meta?: string
}

const SYSTEM_PRESETS: { id: string; label: string; prompt: string }[] = [
  {
    id: 'free',
    label: '自由无限制对话',
    prompt: '你是一个坦率、专业、无多余说教的中文 AI 创作与问答助手。直接、清晰、高质量地满足用户需求。',
  },
  {
    id: 'prompt_master',
    label: '生图/视频提示词大师',
    prompt:
      '你是顶级 AI 视觉提示词工程师。根据用户简短想法，直接输出一段高质量、画面感极强、可直接喂给 Qwen-Image 2.1 或视频模型的中文/中英混合画面描述提示词（包含主体、光影、构图、景别、材质和氛围），不要废话解释。',
  },
  {
    id: 'copywriter',
    label: '自媒体爆款文案',
    prompt:
      '你是资深小红书/抖音/公众号爆款内容策划。根据用户主题输出强吸引力的标题备选、开头钩子与自然口语化正文，杜绝空洞套话和 AI 腔。',
  },
  {
    id: 'story',
    label: '小说与短剧脚本',
    prompt:
      '你是擅长高张力叙事与画面分镜的编剧与小说作者。按用户设定直接展开生动细腻、人物立体的剧情或短剧分镜脚本。',
  },
]

export const ChatStudio: React.FC<Props> = ({
  models,
  workers,
  jobs,
  selectedWorkerId,
  setSelectedWorkerId,
  onJobCreated,
  onCancelJob,
  onSendPromptToStudio,
  onGoCompute,
  allowComputeTab = true,
  onToast,
}) => {
  const llmModels = useMemo(() => models.filter((m) => m.tasks.includes('chat')), [models])
  const onlineWorkers = useMemo(() => workers.filter((w) => w.status !== 'offline'), [workers])

  // Determine the active GPU that will serve chat & auto-match the best LLM tier!
  const matchedGpu = useMemo(() => {
    if (selectedWorkerId !== 'auto') {
      const exact = onlineWorkers.find((w) => w.worker_id === selectedWorkerId)
      if (exact) return exact
    }
    return (
      onlineWorkers.find((w) => w.provider !== 'colab_auto' && w.provider !== 'modal' && w.status !== 'error') ||
      onlineWorkers.find((w) => w.status !== 'error') ||
      null
    )
  }, [onlineWorkers, selectedWorkerId])

  const autoMatchedModel = useMemo(() => {
    const vramGb = matchedGpu ? matchedGpu.vram_total_mb / 1024 : 24
    const targetId = vramGb >= 36 ? 'qwen3.8-27b-uncensored' : 'qwen3-8b-uncensored'
    return llmModels.find((m) => m.id === targetId) || llmModels[0] || null
  }, [matchedGpu, llmModels])

  const [modelChoice, setModelChoice] = useState<string>('auto')
  const [presetId, setPresetId] = useState<string>('free')
  const [systemPrompt, setSystemPrompt] = useState<string>(SYSTEM_PRESETS[0].prompt)
  const [enableThinking, setEnableThinking] = useState<boolean>(false)
  const [temperature, setTemperature] = useState<number>(0.7)
  const [maxTokens, setMaxTokens] = useState<number>(1024)
  const [showAdvanced, setShowAdvanced] = useState<boolean>(false)
  const [input, setInput] = useState<string>('')
  const [submitting, setSubmitting] = useState<boolean>(false)
  const [sessionJobIds, setSessionJobIds] = useState<string[]>([])
  const [expandedThink, setExpandedThink] = useState<Record<string, boolean>>({})

  const bottomRef = useRef<HTMLDivElement | null>(null)

  // Reconstruct conversation turns cleanly from workspace's chat jobs (or current session)
  const chatJobs = useMemo(() => {
    const allChat = jobs.filter((j) => j.task_type === 'chat').slice().reverse()
    if (sessionJobIds.length === 0) return allChat.slice(-20)
    return allChat.filter((j) => sessionJobIds.includes(j.job_id))
  }, [jobs, sessionJobIds])

  const activeChatJob = useMemo(
    () =>
      jobs.find(
        (j) =>
          j.task_type === 'chat' &&
          ['queued', 'claimed', 'loading_model', 'running', 'uploading'].includes(j.status),
      ) || null,
    [jobs],
  )

  const turns = useMemo<ChatTurn[]>(() => {
    const out: ChatTurn[] = []
    for (const j of chatJobs) {
      out.push({
        id: `u_${j.job_id}`,
        role: 'user',
        content: j.prompt,
        jobId: j.job_id,
      })
      const p = j.params || {}
      if (j.status === 'completed' && p.response_text) {
        const metaParts: string[] = []
        if (p.precision_mode) metaParts.push(String(p.precision_mode))
        if (p.tokens_per_sec) metaParts.push(`${p.tokens_per_sec} tok/s`)
        if (p.tokens_generated) metaParts.push(`${p.tokens_generated} tokens`)
        out.push({
          id: `a_${j.job_id}`,
          role: 'assistant',
          content: String(p.response_text),
          thinking: p.thinking_text ? String(p.thinking_text) : undefined,
          modelId: j.model_id,
          jobId: j.job_id,
          meta: metaParts.join(' · '),
        })
      }
    }
    return out
  }, [chatJobs])

  const handlePresetClick = (p: (typeof SYSTEM_PRESETS)[number]) => {
    setPresetId(p.id)
    setSystemPrompt(p.prompt)
  }

  const handleSend = async () => {
    const text = input.trim()
    if (!text) return
    if (activeChatJob) {
      onToast('上一条对话仍在生成中，请稍候或先取消', 'info')
      return
    }
    if (onlineWorkers.length === 0) {
      onToast('当前暂无可用云端显卡，请先开启或等待算力待命', 'error')
      return
    }

    const historyMessages = turns.slice(-14).map((t) => ({ role: t.role, content: t.content }))
    historyMessages.push({ role: 'user', content: text })

    setSubmitting(true)
    try {
      const { job } = await api.createJob({
        task_type: 'chat',
        model_id: modelChoice,
        prompt: text,
        negative_prompt: '',
        target_worker_id: selectedWorkerId === 'auto' ? null : selectedWorkerId,
        input_asset_ids: [],
        params: {
          messages: historyMessages,
          system_prompt: systemPrompt,
          temperature,
          top_p: 0.9,
          max_new_tokens: maxTokens,
          enable_thinking: enableThinking,
        },
        allow_demo_fallback: false,
      })
      onJobCreated(job)
      setSessionJobIds((prev) => [...prev, job.job_id])
      setInput('')
      window.setTimeout(() => bottomRef.current?.scrollIntoView({ behavior: 'smooth' }), 100)
    } catch (err: any) {
      onToast(err?.message || '发送失败', 'error')
    } finally {
      setSubmitting(false)
    }
  }

  const handleNewChat = () => {
    setSessionJobIds(['__new_empty__'])
    onToast('已开启全新空白对话上下文', 'info')
  }

  const copyText = (text: string) => {
    void copyTextToClipboard(text).then((ok) => {
      if (ok) {
        onToast('已复制回复内容', 'success')
      } else {
        onToast('复制失败，请手动选中复制', 'error')
      }
    })
  }

  const effectiveDisplayModel =
    modelChoice === 'auto'
      ? autoMatchedModel
      : llmModels.find((m) => m.id === modelChoice) || autoMatchedModel

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
      {/* LEFT SETTINGS PANEL */}
      <div className="lg:col-span-4 xl:col-span-3 flex flex-col gap-4">
        <div className="studio-glass rounded-2xl p-4 space-y-4">
          <div className="flex items-center justify-between">
            <div className="text-sm font-semibold text-white flex items-center gap-2">
              <Bot className="h-4 w-4 text-fuchsia-400" />
              无审查文字大模型
            </div>
            <button
              type="button"
              onClick={handleNewChat}
              className="text-[11px] text-slate-400 hover:text-white flex items-center gap-1 cursor-pointer"
              title="开启新对话上下文"
            >
              <Trash2 className="h-3.5 w-3.5" /> 新对话
            </button>
          </div>

          {/* Two-Tier GPU Auto-Matched Selector */}
          <div className="space-y-2">
            <label className="text-xs font-medium text-slate-300 flex items-center gap-1.5">
              <Sparkles className="h-3.5 w-3.5 text-indigo-400" />
              两档模型选择（支持按卡自动匹配）
            </label>
            <select
              value={modelChoice}
              onChange={(e) => setModelChoice(e.target.value)}
              className="w-full bg-[#0d111b] border border-white/10 rounded-xl px-2.5 py-2 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
            >
              <option value="auto">
                ⚡ 按当前显卡智能匹配（{autoMatchedModel?.llm_tier === 'flagship' ? '旗舰 27B' : '标准 8B'}）
              </option>
              {llmModels.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.llm_tier === 'flagship' ? '🏆 旗舰档 · ' : '🚀 标准档 · '}
                  {m.short_name}
                </option>
              ))}
            </select>

            {/* Live Match Indicator Box */}
            <div className="rounded-xl bg-indigo-500/[0.08] border border-indigo-400/25 p-2.5 text-[11px] space-y-1">
              <div className="text-indigo-200 font-medium">
                当前将使用：{effectiveDisplayModel?.short_name || 'Qwen3-8B'}
              </div>
              <div className="text-slate-400 leading-relaxed">
                {matchedGpu ? (
                  <>
                    检测显卡 <span className="text-slate-200">{matchedGpu.gpu_name}</span>（
                    {Math.round(matchedGpu.vram_total_mb / 1024)}GB）→{' '}
                    {matchedGpu.vram_total_mb / 1024 >= 36
                      ? '自动匹配 27B 旗舰档（A100 80G 满血 BF16 / 40G 8-bit）'
                      : '自动匹配 8B 标准档（L4 24G 8-bit / T4 16G 4-bit，拉取快）'}
                  </>
                ) : (
                  'T4/L4 自动匹配 8B 标准档 · A100 自动匹配 27B 旗舰档'
                )}
              </div>
            </div>
          </div>

          {/* GPU Selector */}
          <div>
            <div className="flex items-center justify-between mb-1.5">
              <label className="text-xs font-medium text-slate-300 flex items-center gap-1.5">
                <Cpu className="h-3.5 w-3.5 text-sky-400" />
                算力显卡
              </label>
              {allowComputeTab && (
                <button
                  type="button"
                  onClick={onGoCompute}
                  className="text-[11px] text-sky-400 hover:text-sky-300 cursor-pointer"
                >
                  显卡状态 →
                </button>
              )}
            </div>
            <select
              value={selectedWorkerId}
              onChange={(e) => setSelectedWorkerId(e.target.value)}
              className="w-full bg-[#0d111b] border border-white/10 rounded-xl px-2.5 py-2 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
            >
              <option value="auto">智能调度（优先在线真卡）</option>
              {onlineWorkers.map((w) => (
                <option key={w.worker_id} value={w.worker_id}>
                  {w.provider === 'colab_auto'
                    ? `○ ${w.gpu_name} (待命·自动开机)`
                    : `● ${w.gpu_name} (${Math.round(w.vram_total_mb / 1024)}GB · 在线)`}
                </option>
              ))}
            </select>
          </div>

          {/* Role Presets */}
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-slate-300">创作场景角色</label>
            <div className="grid grid-cols-2 gap-1.5">
              {SYSTEM_PRESETS.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => handlePresetClick(p)}
                  className={`px-2 py-1.5 rounded-lg border text-[11px] font-medium transition cursor-pointer ${
                    presetId === p.id
                      ? 'bg-fuchsia-500/20 border-fuchsia-400/50 text-fuchsia-100'
                      : 'bg-white/[0.03] border-white/[0.08] text-slate-300 hover:bg-white/[0.07]'
                  }`}
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>

          {/* Deep Thinking Toggle */}
          <label className="flex items-center justify-between rounded-xl bg-white/[0.03] border border-white/[0.07] px-3 py-2 text-xs text-slate-200 cursor-pointer select-none">
            <span className="flex items-center gap-1.5">
              <Brain className="h-3.5 w-3.5 text-sky-400" />
              开启深度思考模式（&lt;think&gt;）
            </span>
            <input
              type="checkbox"
              checked={enableThinking}
              onChange={(e) => setEnableThinking(e.target.checked)}
              className="accent-sky-400"
            />
          </label>

          {/* Advanced Parameters */}
          <div className="border-t border-white/[0.07] pt-3">
            <button
              type="button"
              onClick={() => setShowAdvanced((v) => !v)}
              className="w-full flex items-center justify-between text-xs text-slate-300 hover:text-white cursor-pointer"
            >
              <span className="flex items-center gap-1.5">
                <Sliders className="h-3.5 w-3.5 text-slate-400" />
                高级参数（温度 {temperature} · 最长 {maxTokens}）
              </span>
              {showAdvanced ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
            </button>

            {showAdvanced && (
              <div className="mt-3 space-y-3 bg-[#0b0f18] rounded-xl p-3 border border-white/[0.06]">
                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">系统设定（System Prompt）</label>
                  <textarea
                    rows={3}
                    value={systemPrompt}
                    onChange={(e) => setSystemPrompt(e.target.value)}
                    className="w-full bg-black/50 border border-white/10 rounded-lg p-2 text-xs text-slate-200"
                  />
                </div>
                <div>
                  <div className="flex justify-between text-[11px] text-slate-400 mb-1">
                    <span>创意随机度 (Temperature)</span>
                    <span className="text-slate-200 tabular-nums">{temperature.toFixed(2)}</span>
                  </div>
                  <input
                    type="range"
                    min={0.1}
                    max={1.3}
                    step={0.05}
                    value={temperature}
                    onChange={(e) => setTemperature(Number(e.target.value))}
                    className="w-full accent-indigo-500"
                  />
                </div>
                <div>
                  <div className="flex justify-between text-[11px] text-slate-400 mb-1">
                    <span>单次最大输出长度 (Tokens)</span>
                    <span className="text-slate-200 tabular-nums">{maxTokens}</span>
                  </div>
                  <input
                    type="range"
                    min={256}
                    max={4096}
                    step={256}
                    value={maxTokens}
                    onChange={(e) => setMaxTokens(Number(e.target.value))}
                    className="w-full accent-sky-400"
                  />
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* RIGHT CHAT CANVAS */}
      <div className="lg:col-span-8 xl:col-span-9 studio-glass rounded-2xl flex flex-col h-[calc(100vh-132px)] min-h-[540px] overflow-hidden">
        {/* Messages Area */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {turns.length === 0 && !activeChatJob ? (
            <div className="h-full flex flex-col items-center justify-center text-center px-6 space-y-3">
              <div className="w-14 h-14 rounded-2xl bg-gradient-to-br from-fuchsia-500/20 to-indigo-500/20 border border-fuchsia-400/25 flex items-center justify-center">
                <Bot className="h-7 w-7 text-fuchsia-300" />
              </div>
              <div className="text-base font-semibold text-white">无审查文字大模型对话空间</div>
              <p className="text-xs text-slate-400 max-w-md leading-relaxed">
                内置两档开源去审查中文大模型（T4/L4 匹配 Qwen3-8B · A100 匹配 Qwen3.8-27B），支持多轮长文案、故事脚本与生图提示词扩写，生成的画面描述可一键发往视觉工作台直接出图。
              </p>
            </div>
          ) : (
            <>
              {turns.map((t) => (
                <div
                  key={t.id}
                  className={`flex gap-3 ${t.role === 'user' ? 'justify-end' : 'justify-start'}`}
                >
                  {t.role === 'assistant' && (
                    <div className="w-8 h-8 rounded-xl bg-fuchsia-500/20 border border-fuchsia-400/30 flex items-center justify-center shrink-0 mt-0.5">
                      <Bot className="h-4 w-4 text-fuchsia-300" />
                    </div>
                  )}

                  <div
                    className={`max-w-[85%] rounded-2xl px-4 py-3 text-sm leading-relaxed space-y-2 ${
                      t.role === 'user'
                        ? 'bg-indigo-500/25 border border-indigo-400/35 text-white whitespace-pre-wrap'
                        : 'bg-[#0e1422] border border-white/10 text-slate-100'
                    }`}
                  >
                    {t.thinking && (
                      <div className="rounded-xl bg-black/35 border border-white/[0.07] p-2.5 text-xs">
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedThink((prev) => ({ ...prev, [t.id]: !prev[t.id] }))
                          }
                          className="flex items-center gap-1.5 text-sky-300 hover:text-sky-200 cursor-pointer"
                        >
                          <Brain className="h-3.5 w-3.5" />
                          {expandedThink[t.id] ? '收起深度思考过程' : '展开深度思考过程'}
                        </button>
                        {expandedThink[t.id] && (
                          <div className="mt-2 text-slate-400 whitespace-pre-wrap leading-relaxed">
                            {t.thinking}
                          </div>
                        )}
                      </div>
                    )}

                    <div className="whitespace-pre-wrap break-words">{t.content}</div>

                    {t.role === 'assistant' && (
                      <div className="pt-2 border-t border-white/[0.06] flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
                        <span className="truncate">
                          {t.modelId} {t.meta ? `· ${t.meta}` : ''}
                        </span>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => copyText(t.content)}
                            className="px-2 py-1 rounded-lg bg-white/5 hover:bg-white/10 text-slate-200 flex items-center gap-1 cursor-pointer"
                          >
                            <Copy className="h-3 w-3" /> 复制
                          </button>
                          <button
                            type="button"
                            onClick={() => onSendPromptToStudio(t.content)}
                            className="px-2 py-1 rounded-lg bg-indigo-500/20 hover:bg-indigo-500/35 text-indigo-200 border border-indigo-400/30 flex items-center gap-1 cursor-pointer"
                          >
                            <Wand2 className="h-3 w-3" /> 发往生图提示词
                          </button>
                        </div>
                      </div>
                    )}
                  </div>

                  {t.role === 'user' && (
                    <div className="w-8 h-8 rounded-xl bg-indigo-500/20 border border-indigo-400/30 flex items-center justify-center shrink-0 mt-0.5">
                      <User className="h-4 w-4 text-indigo-300" />
                    </div>
                  )}
                </div>
              ))}

              {/* Active Streaming / Loading Chat Bubble */}
              {activeChatJob && (
                <div className="flex gap-3 justify-start">
                  <div className="w-8 h-8 rounded-xl bg-fuchsia-500/20 border border-fuchsia-400/30 flex items-center justify-center shrink-0 mt-0.5">
                    <Loader2 className="h-4 w-4 text-fuchsia-300 animate-spin" />
                  </div>
                  <div className="max-w-[85%] rounded-2xl px-4 py-3 bg-[#0e1422] border border-sky-400/35 space-y-2 text-xs">
                    <div className="flex items-center justify-between gap-3">
                      <span className="text-sky-200 font-medium">
                        {activeChatJob.model_id} · {activeChatJob.progress}%
                      </span>
                      <button
                        type="button"
                        onClick={() => onCancelJob(activeChatJob.job_id)}
                        className="px-2 py-0.5 rounded bg-white/5 hover:bg-rose-500/20 text-slate-300 hover:text-rose-200 flex items-center gap-1 cursor-pointer"
                      >
                        <Square className="h-2.5 w-2.5" /> 停止
                      </button>
                    </div>
                    <div className="text-slate-200 whitespace-pre-wrap leading-relaxed">
                      {activeChatJob.stage_text}
                    </div>
                    <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
                      <div
                        className="h-full bg-gradient-to-r from-fuchsia-500 to-sky-400 transition-all duration-300"
                        style={{ width: `${Math.max(6, activeChatJob.progress)}%` }}
                      />
                    </div>
                  </div>
                </div>
              )}

              {/* Show latest failed chat job clearly if any */}
              {chatJobs.length > 0 && chatJobs[chatJobs.length - 1].status === 'failed' && (
                <div className="rounded-xl bg-rose-500/10 border border-rose-500/30 px-3.5 py-2.5 text-xs text-rose-200 flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4 text-rose-400 shrink-0" />
                  <span>生成失败：{chatJobs[chatJobs.length - 1].error_message || '请重试或切换显卡/模型档位'}</span>
                </div>
              )}
            </>
          )}
          <div ref={bottomRef} />
        </div>

        {/* Input Composer */}
        <div className="border-t border-white/10 bg-[#090d16]/90 p-3.5">
          <div className="flex items-end gap-2.5">
            <textarea
              rows={2}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault()
                  handleSend()
                }
              }}
              placeholder="输入任何问题、文案需求或画面构思（Enter 发送，Shift+Enter 换行）..."
              className="flex-1 bg-[#0e1422] border border-white/10 rounded-xl px-3.5 py-2.5 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-indigo-500 resize-none"
            />
            <button
              type="button"
              disabled={submitting || Boolean(activeChatJob) || !input.trim()}
              onClick={handleSend}
              className="px-4 py-3 rounded-xl bg-gradient-to-r from-fuchsia-500 via-indigo-500 to-sky-500 hover:brightness-110 disabled:opacity-45 text-white text-xs font-semibold flex items-center gap-1.5 shrink-0 cursor-pointer"
            >
              {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
              发送
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
