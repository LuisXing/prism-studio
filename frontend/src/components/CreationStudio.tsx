import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronUp,
  Cpu,
  Download,
  Film,
  Heart,
  Image as ImageIcon,
  Layers,
  Loader2,
  Play,
  Shuffle,
  Sliders,
  Sparkles,
  Square,
  Upload,
  Wand2,
  X,
} from 'lucide-react'
import { api, withAccessUrl } from '../api/client'
import type {
  AccessLinkPermissions,
  AssetItem,
  JobItem,
  ModelSpec,
  ResolutionPreset,
  TaskType,
  WorkerNode,
} from '../types'

interface Props {
  taskType: TaskType
  setTaskType: (t: TaskType) => void
  selectedModelId: string
  setSelectedModelId: (id: string) => void
  selectedWorkerId: string
  setSelectedWorkerId: (id: string) => void
  prompt: string
  setPrompt: (v: string) => void
  negativePrompt: string
  setNegativePrompt: (v: string) => void
  refAssets: AssetItem[]
  setRefAssets: React.Dispatch<React.SetStateAction<AssetItem[]>>
  models: ModelSpec[]
  workers: WorkerNode[]
  permissions?: AccessLinkPermissions
  imageResolutions: Record<string, ResolutionPreset>
  videoResolutions: Record<string, ResolutionPreset>
  jobs: JobItem[]
  galleryItems: AssetItem[]
  onJobCreated: (job: JobItem) => void
  onCancelJob: (jobId: string) => void
  onSendToMode: (mode: 'i2i' | 'i2v', asset: AssetItem) => void
  onToggleFavorite: (assetId: string) => void
  onGoCompute: () => void
  onToast: (msg: string, type?: 'info' | 'success' | 'error') => void
}

const MODE_TABS: { id: TaskType; label: string; sub: string; icon: React.ReactNode }[] = [
  { id: 't2i', label: '文生图', sub: 'T2I', icon: <Sparkles className="h-4 w-4" /> },
  { id: 'i2i', label: '图生图 / 编辑', sub: 'I2I', icon: <Layers className="h-4 w-4" /> },
  { id: 't2v', label: '文生视频', sub: 'T2V', icon: <Film className="h-4 w-4" /> },
  { id: 'i2v', label: '图生视频', sub: 'I2V', icon: <Play className="h-4 w-4" /> },
]

export const CreationStudio: React.FC<Props> = ({
  taskType,
  setTaskType,
  selectedModelId,
  setSelectedModelId,
  selectedWorkerId,
  setSelectedWorkerId,
  prompt,
  setPrompt,
  negativePrompt,
  setNegativePrompt,
  refAssets,
  setRefAssets,
  models,
  workers,
  permissions,
  imageResolutions,
  videoResolutions,
  jobs,
  galleryItems,
  onJobCreated,
  onCancelJob,
  onSendToMode,
  onToggleFavorite,
  onGoCompute,
  onToast,
}) => {
  const allowedTasks = permissions?.allowed_tasks || ['t2i', 'i2i', 't2v', 'i2v']
  const allowComputeTab = permissions?.allow_compute_tab ?? true
  const allowDownload = permissions?.allow_download ?? true
  const visibleModeTabs = useMemo(() => MODE_TABS.filter((m) => allowedTasks.includes(m.id)), [allowedTasks])

  const isVideo = taskType === 't2v' || taskType === 'i2v'
  const needsRef = taskType === 'i2i' || taskType === 'i2v'

  const compatibleModels = useMemo(() => models.filter((m) => m.tasks.includes(taskType)), [models, taskType])
  const activeModel = useMemo(
    () => compatibleModels.find((m) => m.id === selectedModelId) || compatibleModels[0],
    [compatibleModels, selectedModelId],
  )
  const isMiniMaxH3 = activeModel?.id === 'minimax-h3'
  const maxRefAllowed = taskType === 'i2v' ? Math.max(1, activeModel?.max_ref_images || 1) : Math.min(6, activeModel?.max_ref_images || 4)
  const onlineWorkers = useMemo(() => workers.filter((w) => w.status !== 'offline'), [workers])
  const liveReadyCount = useMemo(
    () => onlineWorkers.filter((w) => w.provider !== 'colab_auto' && w.status !== 'error').length,
    [onlineWorkers],
  )

  const resMap = isVideo ? videoResolutions : imageResolutions
  const resKeys = Object.keys(resMap)
  const [aspectKey, setAspectKey] = useState<string>('3:4_1k')
  const effectiveAspectKey = resMap[aspectKey] ? aspectKey : resKeys[0]
  const currentRes = resMap[effectiveAspectKey] || { label: '1:1', platform: '', width: 1024, height: 1024 }

  const [steps, setSteps] = useState<number>(36)
  const [cfgScale, setCfgScale] = useState<number>(4.0)
  const [seed, setSeed] = useState<string>('')
  const [frames, setFrames] = useState<number>(49)
  const [fps, setFps] = useState<number>(16)
  const [transparentRgba, setTransparentRgba] = useState<boolean>(false)
  const [showAdvanced, setShowAdvanced] = useState<boolean>(false)
  const [showNegPrompt, setShowNegPrompt] = useState<boolean>(false)
  const [submitting, setSubmitting] = useState<boolean>(false)
  const [uploading, setUploading] = useState<boolean>(false)
  const [showGalleryPicker, setShowGalleryPicker] = useState<boolean>(false)
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null)
  const [checkerBg, setCheckerBg] = useState<boolean>(false)

  const fileInputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    if (isMiniMaxH3) {
      setFps(24)
      setFrames((prev) => (prev < 124 || prev > 362 ? 124 : prev))
      setSteps((prev) => (prev < 10 || prev > 50 ? 25 : prev))
      if (!aspectKey.includes('_h3') && aspectKey !== '16:9_768p' && videoResolutions['16:9_h3']) {
        setAspectKey('16:9_h3')
      }
    } else if (isVideo) {
      setFrames((prev) => (prev > 81 ? 49 : prev))
    }
  }, [isMiniMaxH3, isVideo])

  const handleModeSwitch = (nextMode: TaskType) => {
    setTaskType(nextMode)
    const nextModels = models.filter((m) => m.tasks.includes(nextMode))
    if (nextModels.length > 0 && !nextModels.some((m) => m.id === selectedModelId)) {
      const preferred =
        nextModels.find((m) => m.is_ready ?? m.drive_ready) || nextModels.find((m) => m.recommended) || nextModels[0]
      setSelectedModelId(preferred.id)
      setSteps(preferred.default_steps)
    }
    if (nextMode === 't2v' || nextMode === 'i2v') {
      setAspectKey('9:16_480p')
    } else if (!imageResolutions[aspectKey]) {
      setAspectKey('3:4_1k')
    }
  }

  const handleModelChange = (mid: string) => {
    setSelectedModelId(mid)
    const m = models.find((x) => x.id === mid)
    if (m) {
      setSteps(m.default_steps)
      if (m.default_frames) setFrames(m.default_frames)
      if (m.default_fps) setFps(m.default_fps)
      if (mid === 'minimax-h3' && videoResolutions['16:9_h3']) {
        setAspectKey('16:9_h3')
      }
    }
  }

  const handleFilesSelected = async (files: FileList | null) => {
    if (!files || files.length === 0) return
    const maxAllowed = maxRefAllowed
    setUploading(true)
    try {
      const uploaded: AssetItem[] = []
      for (const file of Array.from(files).slice(0, maxAllowed)) {
        const asset = await api.uploadReference(file)
        uploaded.push(asset)
      }
      setRefAssets((prev) =>
        taskType === 'i2v' && maxAllowed === 1
          ? uploaded.slice(0, 1)
          : [...prev, ...uploaded].slice(0, maxAllowed),
      )
      onToast(`已上传 ${uploaded.length} 张参考图`, 'success')
    } catch (err: any) {
      onToast(err?.message || '上传失败', 'error')
    } finally {
      setUploading(false)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  const handleSubmit = async () => {
    if (!prompt.trim()) {
      onToast('请先输入画面描述提示词', 'error')
      return
    }
    if (!activeModel) {
      onToast('未找到支持当前模式的模型', 'error')
      return
    }
    if (needsRef && refAssets.length === 0) {
      onToast(taskType === 'i2v' ? '图生视频请先上传或选择首帧图片' : '图生图请先上传或选择参考图', 'error')
      return
    }
    if (onlineWorkers.length === 0) {
      onToast('当前暂无在线 GPU 算力节点，请稍候或联系管理员开启算力', 'error')
      return
    }
    if (!(activeModel.is_ready ?? activeModel.drive_ready)) {
      onToast(`模型「${activeModel.short_name}」尚未在云端部署，请切换到已就绪模型或联系管理员部署`, 'error')
      return
    }

    setSubmitting(true)
    try {
      let finalPrompt = prompt.trim()
      if (transparentRgba && activeModel.supports_rgba && !finalPrompt.toLowerCase().includes('rgba')) {
        finalPrompt = `This is an RGBA image with transparency. ${finalPrompt} The image has alpha channel and the background is transparent.`
      }

      const params: Record<string, any> = {
        width: currentRes.width,
        height: currentRes.height,
        aspect_label: currentRes.label,
        steps,
        cfg_scale: cfgScale,
        seed: seed.trim() ? Number(seed.trim()) : -1,
        rgba: Boolean(transparentRgba && activeModel.supports_rgba),
      }
      if (isVideo) {
        params.num_frames = frames
        params.fps = fps
      }

      const { job } = await api.createJob({
        task_type: taskType,
        model_id: activeModel.id,
        prompt: finalPrompt,
        negative_prompt: negativePrompt,
        target_worker_id: selectedWorkerId === 'auto' ? null : selectedWorkerId,
        input_asset_ids: needsRef ? refAssets.map((a) => a.asset_id) : [],
        params,
        allow_demo_fallback: false,
      })
      onJobCreated(job)
      setSelectedJobId(job.job_id)
      onToast('创作任务已提交至云端算力队列', 'success')
    } catch (err: any) {
      onToast(err?.message || '提交任务失败', 'error')
    } finally {
      setSubmitting(false)
    }
  }

  const visualJobs = useMemo(() => jobs.filter((j) => j.task_type !== 'chat'), [jobs])

  const activeStageJob = useMemo(() => {
    if (selectedJobId) {
      const found = visualJobs.find((j) => j.job_id === selectedJobId)
      if (found) return found
    }
    return visualJobs[0] || null
  }, [visualJobs, selectedJobId])

  const activeStageAsset = useMemo(() => {
    if (activeStageJob?.output_asset_id) {
      return galleryItems.find((a) => a.asset_id === activeStageJob.output_asset_id) || null
    }
    const studioOnly = galleryItems.filter((a) => a.source === 'studio')
    if (!activeStageJob && studioOnly.length > 0) {
      return studioOnly[0]
    }
    return null
  }, [activeStageJob, galleryItems])

  const studioImageItems = useMemo(
    () => galleryItems.filter((a) => a.source === 'studio' && a.media_type === 'image'),
    [galleryItems],
  )

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
      {/* LEFT CONTROL PANEL */}
      <div className="lg:col-span-5 xl:col-span-4 flex flex-col gap-4">
        {/* Mode Selector */}
        <div
          className="studio-glass rounded-2xl p-1.5 grid gap-1"
          style={{ gridTemplateColumns: `repeat(${Math.max(1, visibleModeTabs.length)}, minmax(0, 1fr))` }}
        >
          {visibleModeTabs.map((m) => {
            const active = taskType === m.id
            return (
              <button
                key={m.id}
                type="button"
                onClick={() => handleModeSwitch(m.id)}
                className={`flex flex-col items-center justify-center py-2.5 px-1 rounded-xl text-xs font-medium transition-all cursor-pointer ${
                  active
                    ? 'bg-gradient-to-br from-indigo-500/90 to-sky-500/80 text-white shadow-lg shadow-indigo-500/25'
                    : 'text-slate-400 hover:text-slate-100 hover:bg-white/5'
                }`}
              >
                <div className="flex items-center gap-1.5 whitespace-nowrap">
                  {m.icon}
                  <span>{m.label}</span>
                </div>
                <span className={`text-[10px] mt-0.5 ${active ? 'text-indigo-100' : 'text-slate-500'}`}>{m.sub}</span>
              </button>
            )
          })}
        </div>

        {/* Main Form Card */}
        <div className="studio-glass rounded-2xl p-4 flex flex-col gap-4">
          {/* GPU & Model Selectors */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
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
                <option value="auto">
                  {liveReadyCount > 0
                    ? `智能调度（${liveReadyCount} 张真卡在线）`
                    : onlineWorkers.length > 0
                      ? '智能调度（按需自动开机）'
                      : '暂无可用显卡'}
                </option>
                {onlineWorkers.map((w) => (
                  <option key={w.worker_id} value={w.worker_id}>
                    {w.status === 'error'
                      ? `⚠ ${w.gpu_name} (启动失败·可重试)`
                      : w.provider === 'colab_auto'
                        ? w.status === 'loading'
                          ? `⟳ ${w.gpu_name} (开机中 ${w.boot_info?.progress ?? 15}%)`
                          : `○ ${w.gpu_name} (待命·自动开机)`
                        : `● ${w.gpu_name} (${Math.round(w.vram_total_mb / 1024)}GB · 在线)`}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <div className="flex items-center justify-between mb-1.5">
                <label className="text-xs font-medium text-slate-300 flex items-center gap-1.5">
                  <Wand2 className="h-3.5 w-3.5 text-indigo-400" />
                  创作模型
                </label>
                {activeModel && (
                  <span
                    className={`text-[10px] px-1.5 py-0.5 rounded-full font-medium whitespace-nowrap ${
                      (activeModel.is_ready ?? activeModel.drive_ready)
                        ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
                        : 'bg-white/5 text-slate-400 border border-white/10'
                    }`}
                  >
                    {(activeModel.is_ready ?? activeModel.drive_ready) ? '已就绪' : '未部署'}
                  </span>
                )}
              </div>
              <select
                value={activeModel?.id || ''}
                onChange={(e) => handleModelChange(e.target.value)}
                className="w-full bg-[#0d111b] border border-white/10 rounded-xl px-2.5 py-2 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
              >
                {compatibleModels.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.short_name} {(m.is_ready ?? m.drive_ready) ? '✓' : '(未部署)'}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {isMiniMaxH3 && (
            <div className="rounded-xl bg-amber-500/[0.08] border border-amber-400/25 px-3 py-2 text-[11px] text-amber-100/90 leading-relaxed">
              <span className="font-semibold text-amber-300">🔊 MiniMax-H3 去审查音画模式</span>：已内置完整 64 层去审查 Qwen3-VL-32B 文本编码器，单次同步生成 24fps 画面 + 原生 32kHz 立体声对白/音效。需选择 <span className="font-medium text-white">A100</span> 显卡，首次拉取约 134 GB（约 5–7 分钟，会自动清理旧临时缓存防爆盘）。
            </div>
          )}

          {/* Reference Image Area for I2I / I2V */}
          {needsRef && (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <label className="text-xs font-medium text-slate-300">
                  {taskType === 'i2v'
                    ? isMiniMaxH3
                      ? '首帧 / 可选尾帧参考图（1~2 张：第1张首帧，第2张尾帧）'
                      : '首帧驱动图片（必填）'
                    : `参考图 / 待编辑原图（最多 ${maxRefAllowed} 张）`}
                </label>
                <button
                  type="button"
                  onClick={() => setShowGalleryPicker(true)}
                  className="text-[11px] text-indigo-400 hover:text-indigo-300 flex items-center gap-1 cursor-pointer"
                >
                  <ImageIcon className="h-3 w-3" />
                  从云端作品库挑图
                </button>
              </div>

              <div className="grid grid-cols-3 gap-2">
                {refAssets.map((asset) => (
                  <div
                    key={asset.asset_id}
                    className="relative group aspect-square rounded-xl overflow-hidden border border-white/10 bg-black/40"
                  >
                    <img src={withAccessUrl(asset.url)} alt={asset.filename} className="w-full h-full object-cover" />
                    <button
                      type="button"
                      onClick={() => setRefAssets((prev) => prev.filter((x) => x.asset_id !== asset.asset_id))}
                      className="absolute top-1.5 right-1.5 p-1 rounded-full bg-black/75 text-slate-200 hover:bg-rose-500 transition cursor-pointer"
                      title="移除参考图"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                ))}

                {refAssets.length < maxRefAllowed && (
                  <button
                    type="button"
                    onClick={() => fileInputRef.current?.click()}
                    disabled={uploading}
                    className="aspect-square rounded-xl border border-dashed border-white/15 hover:border-indigo-400/70 bg-white/[0.02] hover:bg-indigo-500/5 flex flex-col items-center justify-center gap-1.5 text-slate-400 hover:text-indigo-300 transition cursor-pointer"
                  >
                    {uploading ? <Loader2 className="h-5 w-5 animate-spin" /> : <Upload className="h-5 w-5" />}
                    <span className="text-[11px]">{uploading ? '上传中...' : '上传图片'}</span>
                  </button>
                )}
              </div>
              <input
                ref={fileInputRef}
                type="file"
                accept="image/png,image/jpeg,image/webp"
                multiple={maxRefAllowed > 1}
                className="hidden"
                onChange={(e) => handleFilesSelected(e.target.files)}
              />
            </div>
          )}

          {/* Prompt Editor */}
          <div>
            <div className="flex items-center justify-between mb-1.5">
              <label className="text-xs font-medium text-slate-200">画面描述（支持中英文混合）</label>
              <div className="flex items-center gap-2">
                {activeModel?.supports_rgba && !isVideo && (
                  <label className="flex items-center gap-1.5 text-[11px] text-sky-300 cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={transparentRgba}
                      onChange={(e) => setTransparentRgba(e.target.checked)}
                      className="accent-sky-400 rounded"
                    />
                    透明底 PNG (RGBA)
                  </label>
                )}
                <button
                  type="button"
                  onClick={() => setShowNegPrompt((v) => !v)}
                  className="text-[11px] text-slate-400 hover:text-slate-200 cursor-pointer"
                >
                  {showNegPrompt ? '收起负向词' : '+ 负向提示词'}
                </button>
              </div>
            </div>
            <textarea
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              rows={5}
              placeholder={
                isVideo
                  ? '描述主体动作、镜头运镜（如慢推/环绕/跟随）、光线与氛围...'
                  : taskType === 'i2i'
                    ? '描述如何编辑参考图（例如：保留人物与服装，替换背景为落日海滩，胶片光影）...'
                    : '描述画面主体、构图、光线、风格或需要渲染的文字...'
              }
              className="w-full bg-[#0b0f18] border border-white/10 rounded-xl p-3 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-indigo-500 resize-y leading-relaxed"
            />

            {showNegPrompt && (
              <textarea
                value={negativePrompt}
                onChange={(e) => setNegativePrompt(e.target.value)}
                rows={2}
                placeholder="不想出现的元素（例如：低画质、模糊、畸形手指、水印、文字乱码）"
                className="mt-2 w-full bg-[#0b0f18] border border-white/10 rounded-xl p-2.5 text-xs text-slate-300 placeholder:text-slate-500 focus:outline-none focus:border-indigo-500"
              />
            )}
          </div>

          {/* Clean Aspect Ratio Picker (No platform subtitle text) */}
          <div>
            <div className="flex items-center justify-between mb-1.5">
              <label className="text-xs font-medium text-slate-300">画幅尺寸</label>
              <span className="text-[11px] text-slate-400 tabular-nums">
                {currentRes.width} × {currentRes.height}
              </span>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5">
              {resKeys.map((key) => {
                const item = resMap[key]
                const selected = key === effectiveAspectKey
                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setAspectKey(key)}
                    className={`text-center px-2.5 py-2 rounded-xl border text-xs font-medium transition cursor-pointer ${
                      selected
                        ? 'bg-indigo-500/20 border-indigo-400/60 text-white'
                        : 'bg-white/[0.02] border-white/[0.07] text-slate-300 hover:bg-white/[0.05]'
                    }`}
                  >
                    {item.label}
                  </button>
                )
              })}
            </div>
          </div>

          {/* Advanced Parameters Accordion */}
          <div className="border-t border-white/[0.07] pt-3">
            <button
              type="button"
              onClick={() => setShowAdvanced((v) => !v)}
              className="w-full flex items-center justify-between text-xs text-slate-300 hover:text-white cursor-pointer"
            >
              <span className="flex items-center gap-1.5">
                <Sliders className="h-3.5 w-3.5 text-slate-400" />
                高级推理参数（步数 {steps} · CFG {cfgScale} {isVideo ? `· ${frames}帧/${fps}fps` : ''}）
              </span>
              {showAdvanced ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
            </button>

            {showAdvanced && (
              <div className="mt-3 space-y-3 bg-[#0b0f18]/80 rounded-xl p-3 border border-white/[0.06]">
                <div>
                  <div className="flex justify-between text-[11px] text-slate-400 mb-1">
                    <span>采样步数 (Steps)</span>
                    <span className="text-slate-200 tabular-nums">{steps}</span>
                  </div>
                  <input
                    type="range"
                    min={activeModel?.min_steps || 4}
                    max={activeModel?.max_steps || 60}
                    value={steps}
                    onChange={(e) => setSteps(Number(e.target.value))}
                    className="w-full accent-indigo-500"
                  />
                </div>

                <div>
                  <div className="flex justify-between text-[11px] text-slate-400 mb-1">
                    <span>提示词引导强度 (CFG / True CFG)</span>
                    <span className="text-slate-200 tabular-nums">{cfgScale.toFixed(1)}</span>
                  </div>
                  <input
                    type="range"
                    min={1}
                    max={10}
                    step={0.5}
                    value={cfgScale}
                    onChange={(e) => setCfgScale(Number(e.target.value))}
                    className="w-full accent-indigo-500"
                  />
                </div>

                {isVideo && (
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <div className="flex justify-between text-[11px] text-slate-400 mb-1">
                        <span>{isMiniMaxH3 ? '音画时长 / 帧数 (5–15s)' : '视频帧数'}</span>
                        <span className="text-slate-200 tabular-nums">
                          {frames} 帧 (≈{(frames / Math.max(1, fps)).toFixed(1)}s)
                        </span>
                      </div>
                      <input
                        type="range"
                        min={isMiniMaxH3 ? 124 : 17}
                        max={isMiniMaxH3 ? 362 : 81}
                        step={isMiniMaxH3 ? 17 : 8}
                        value={frames}
                        onChange={(e) => setFrames(Number(e.target.value))}
                        className="w-full accent-sky-400"
                      />
                    </div>
                    <div>
                      <div className="flex justify-between text-[11px] text-slate-400 mb-1">
                        <span>帧率 (FPS)</span>
                        <span className="text-slate-200 tabular-nums">
                          {isMiniMaxH3 ? '24 fps (H3 固定)' : `${fps} fps`}
                        </span>
                      </div>
                      <select
                        value={isMiniMaxH3 ? 24 : fps}
                        disabled={isMiniMaxH3}
                        onChange={(e) => setFps(Number(e.target.value))}
                        className="w-full bg-[#101522] border border-white/10 rounded-lg px-2 py-1 text-xs text-slate-200 disabled:opacity-60"
                      >
                        <option value={12}>12 fps</option>
                        <option value={16}>16 fps</option>
                        <option value={24}>24 fps</option>
                      </select>
                    </div>
                  </div>
                )}

                <div>
                  <div className="flex justify-between text-[11px] text-slate-400 mb-1">
                    <span>随机种子 (Seed，留空则每次随机)</span>
                  </div>
                  <div className="flex gap-2">
                    <input
                      type="number"
                      value={seed}
                      onChange={(e) => setSeed(e.target.value)}
                      placeholder="留空自动随机"
                      className="flex-1 bg-[#101522] border border-white/10 rounded-lg px-2.5 py-1.5 text-xs text-slate-100 tabular-nums"
                    />
                    <button
                      type="button"
                      onClick={() => setSeed(String(Math.floor(Math.random() * 99999999)))}
                      className="px-2.5 py-1.5 rounded-lg bg-white/5 hover:bg-white/10 text-slate-300 text-xs flex items-center gap-1 cursor-pointer"
                    >
                      <Shuffle className="h-3.5 w-3.5" /> 随机
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>

          {/* Offline Notice (Client-facing, zero internal Colab wording) */}
          {onlineWorkers.length === 0 && (
            <div className="rounded-xl border border-amber-500/25 bg-amber-500/10 px-3 py-2.5 text-xs flex items-center gap-2 text-amber-200">
              <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
              <span>云端 GPU 算力节点当前离线，请等待算力上线后开始生成。</span>
            </div>
          )}

          {/* Primary Generate Button */}
          <button
            type="button"
            disabled={submitting || onlineWorkers.length === 0}
            onClick={handleSubmit}
            className="w-full py-3.5 px-4 rounded-xl bg-gradient-to-r from-indigo-500 via-violet-500 to-sky-500 hover:brightness-110 disabled:opacity-45 disabled:cursor-not-allowed text-white font-semibold text-sm shadow-lg shadow-indigo-500/25 flex items-center justify-center gap-2 transition cursor-pointer"
          >
            {submitting ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                正在提交创作任务...
              </>
            ) : (
              <>
                <Sparkles className="h-4 w-4" />
                {onlineWorkers.length > 0
                  ? `立即生成 · ${MODE_TABS.find((m) => m.id === taskType)?.label}`
                  : '等待云端 GPU 算力上线'}
              </>
            )}
          </button>
        </div>
      </div>

      {/* RIGHT LIVE STAGE & FILMSTRIP */}
      <div className="lg:col-span-7 xl:col-span-8 flex flex-col gap-4 min-h-[540px] lg:sticky lg:top-20">
        {/* Stage Viewport */}
        <div className="studio-glass rounded-2xl p-4 flex-1 flex flex-col min-h-[460px]">
          <div className="flex items-center justify-between mb-3">
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold text-white">实时创作画布</span>
              {activeStageJob && (
                <span
                  className={`text-[11px] px-2 py-0.5 rounded-full border ${
                    activeStageJob.status === 'completed'
                      ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                      : activeStageJob.status === 'failed'
                        ? 'bg-rose-500/15 text-rose-300 border-rose-500/30'
                        : 'bg-sky-500/15 text-sky-300 border-sky-500/30'
                  }`}
                >
                  {activeStageJob.status === 'completed'
                    ? '已完成 · 已保存云端'
                    : activeStageJob.status === 'failed'
                      ? '执行失败'
                      : activeStageJob.stage_text}
                </span>
              )}
            </div>

            {activeStageAsset && (
              <div className="flex items-center gap-1.5">
                {activeStageAsset.media_type === 'image' && (
                  <>
                    <button
                      type="button"
                      onClick={() => setCheckerBg((v) => !v)}
                      className={`px-2.5 py-1 rounded-lg text-[11px] border transition cursor-pointer ${
                        checkerBg
                          ? 'bg-white/15 border-white/25 text-white'
                          : 'bg-white/5 border-white/10 text-slate-300 hover:bg-white/10'
                      }`}
                    >
                      透明网格
                    </button>
                    {allowedTasks.includes('i2i') && (
                      <button
                        type="button"
                        onClick={() => onSendToMode('i2i', activeStageAsset)}
                        className="px-2.5 py-1 rounded-lg text-[11px] bg-indigo-500/20 hover:bg-indigo-500/35 text-indigo-200 border border-indigo-400/30 transition cursor-pointer"
                      >
                        发往图生图
                      </button>
                    )}
                    {allowedTasks.includes('i2v') && (
                      <button
                        type="button"
                        onClick={() => onSendToMode('i2v', activeStageAsset)}
                        className="px-2.5 py-1 rounded-lg text-[11px] bg-sky-500/20 hover:bg-sky-500/35 text-sky-200 border border-sky-400/30 transition cursor-pointer"
                      >
                        图生视频
                      </button>
                    )}
                  </>
                )}
                <button
                  type="button"
                  onClick={() => onToggleFavorite(activeStageAsset.asset_id)}
                  className={`p-1.5 rounded-lg border transition cursor-pointer ${
                    activeStageAsset.favorite
                      ? 'bg-rose-500/20 border-rose-500/40 text-rose-400'
                      : 'bg-white/5 border-white/10 text-slate-300 hover:text-white'
                  }`}
                  title="收藏作品"
                >
                  <Heart className={`h-3.5 w-3.5 ${activeStageAsset.favorite ? 'fill-rose-400' : ''}`} />
                </button>
                {allowDownload && (
                  <a
                    href={withAccessUrl(activeStageAsset.url)}
                    download={activeStageAsset.filename}
                    className="px-2.5 py-1 rounded-lg text-[11px] bg-white/10 hover:bg-white/20 text-white flex items-center gap-1 transition"
                  >
                    <Download className="h-3.5 w-3.5" /> 下载
                  </a>
                )}
              </div>
            )}
          </div>

          {/* Canvas Body */}
          <div
            className={`flex-1 rounded-xl border border-white/[0.07] flex items-center justify-center overflow-hidden relative min-h-[360px] ${
              checkerBg ? 'checkerboard-bg' : 'bg-[#07090e]'
            }`}
          >
            {activeStageJob && ['queued', 'claimed', 'loading_model', 'running', 'uploading'].includes(activeStageJob.status) ? (() => {
              const loadingWorker = onlineWorkers.find((w) => w.status === 'loading')
              const failedWorker = onlineWorkers.find((w) => w.status === 'error')
              const liveStageText =
                activeStageJob.status === 'queued' && loadingWorker?.status_message
                  ? loadingWorker.status_message
                  : activeStageJob.stage_text
              const livePct =
                activeStageJob.status === 'queued' && loadingWorker?.boot_info?.progress
                  ? Math.max(activeStageJob.progress, Math.round(loadingWorker.boot_info.progress * 0.65))
                  : activeStageJob.progress
              return (
              <div className="max-w-md w-full px-6 text-center space-y-4">
                <div className={`mx-auto w-14 h-14 rounded-2xl border flex items-center justify-center ${
                  failedWorker && activeStageJob.status === 'queued'
                    ? 'bg-rose-500/15 border-rose-400/35'
                    : 'bg-indigo-500/15 border-indigo-400/30'
                }`}>
                  {failedWorker && activeStageJob.status === 'queued' ? (
                    <AlertTriangle className="h-7 w-7 text-rose-400" />
                  ) : (
                    <Loader2 className="h-7 w-7 text-indigo-400 animate-spin" />
                  )}
                </div>
                <div>
                  <div className="text-base font-semibold text-white">{liveStageText}</div>
                  <div className="text-xs text-slate-400 mt-1">
                    模型：{activeStageJob.model_id} · 进度 <span className="tabular-nums text-sky-300">{livePct}%</span>
                  </div>
                  {activeStageJob.status === 'queued' && loadingWorker?.boot_info?.log_tail && (
                    <div className="text-[11px] text-sky-300/90 mt-1.5 font-mono truncate">
                      {loadingWorker.boot_info.log_tail}
                    </div>
                  )}
                  {activeStageJob.status === 'queued' && failedWorker && (
                    <div className="text-xs text-rose-300 mt-2 bg-rose-500/10 border border-rose-500/30 rounded-lg p-2">
                      {failedWorker.boot_info?.error || failedWorker.status_message}
                    </div>
                  )}
                </div>
                <div className="w-full h-2 rounded-full bg-white/10 overflow-hidden">
                  <div
                    className="h-full bg-gradient-to-r from-indigo-500 to-sky-400 transition-all duration-300"
                    style={{ width: `${Math.max(4, livePct)}%` }}
                  />
                </div>
                <button
                  type="button"
                  onClick={() => onCancelJob(activeStageJob.job_id)}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white/5 hover:bg-rose-500/20 text-xs text-slate-300 hover:text-rose-200 border border-white/10 transition cursor-pointer"
                >
                  <Square className="h-3 w-3" /> 取消任务
                </button>
              </div>
              )
            })() : activeStageJob?.status === 'failed' ? (
              <div className="max-w-md text-center px-6 space-y-2">
                <AlertTriangle className="h-10 w-10 text-rose-400 mx-auto" />
                <div className="text-sm font-semibold text-rose-200">生成任务失败</div>
                <p className="text-xs text-slate-400 break-words">{activeStageJob.error_message || '请稍后重试或切换模型/尺寸'}</p>
              </div>
            ) : activeStageAsset ? (
              activeStageAsset.media_type === 'video' ? (
                <video
                  key={activeStageAsset.asset_id}
                  src={withAccessUrl(activeStageAsset.url)}
                  controls
                  autoPlay
                  loop
                  className="max-h-[560px] max-w-full rounded-lg shadow-2xl"
                />
              ) : (
                <img
                  key={activeStageAsset.asset_id}
                  src={withAccessUrl(activeStageAsset.url)}
                  alt={activeStageAsset.prompt || activeStageAsset.filename}
                  className="max-h-[560px] max-w-full object-contain rounded-lg shadow-2xl"
                />
              )
            ) : (
              <div className="text-center px-6 py-12 space-y-3">
                <div className="mx-auto w-14 h-14 rounded-2xl bg-gradient-to-br from-indigo-500/20 to-sky-500/15 border border-white/10 flex items-center justify-center">
                  <Sparkles className="h-6 w-6 text-indigo-300" />
                </div>
                <div className="text-base font-medium text-slate-200">选择创作模式与模型，立即开始创作</div>
                <p className="text-xs text-slate-400 max-w-sm mx-auto leading-relaxed">
                  支持文生图、多图编辑、文生视频与图生视频，所有成品自动保存至云端作品库。
                </p>
              </div>
            )}
          </div>

          {activeStageAsset && (
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
              <div className="truncate max-w-2xl">
                <span className="text-slate-300">Prompt：</span>
                {activeStageAsset.prompt || activeStageAsset.filename}
              </div>
              <div className="shrink-0 tabular-nums">
                {activeStageAsset.width && activeStageAsset.height ? `${activeStageAsset.width}×${activeStageAsset.height}` : ''}
                {' · 已存云端'}
              </div>
            </div>
          )}
        </div>

        {/* Bottom Session Queue & Filmstrip */}
        <div className="studio-glass rounded-2xl p-3.5">
          <div className="flex items-center justify-between mb-2.5">
            <span className="text-xs font-semibold text-slate-200">
              任务队列与最近作品（{visualJobs.length} 条任务）
            </span>
            <span className="text-[11px] text-slate-400">点击卡片切换画布预览</span>
          </div>
          {visualJobs.length === 0 ? (
            <div className="text-xs text-slate-500 py-4 text-center">
              暂无生成任务，在左侧输入描述即可开始创作。
            </div>
          ) : (
            <div className="flex gap-2.5 overflow-x-auto pb-1">
              {visualJobs.slice(0, 16).map((j) => {
                const active = activeStageJob?.job_id === j.job_id
                const running = ['queued', 'claimed', 'loading_model', 'running', 'uploading'].includes(j.status)
                return (
                  <button
                    key={j.job_id}
                    type="button"
                    onClick={() => setSelectedJobId(j.job_id)}
                    className={`shrink-0 w-36 rounded-xl overflow-hidden border text-left transition cursor-pointer ${
                      active ? 'border-indigo-400 ring-1 ring-indigo-400/50 bg-indigo-500/10' : 'border-white/10 bg-[#0c101a] hover:border-white/25'
                    }`}
                  >
                    <div className="h-24 bg-black/50 flex items-center justify-center relative overflow-hidden">
                      {j.output_url ? (
                        j.task_type === 't2v' || j.task_type === 'i2v' ? (
                          <video src={withAccessUrl(j.output_url)} muted className="w-full h-full object-cover" />
                        ) : (
                          <img src={withAccessUrl(j.output_url)} alt="" className="w-full h-full object-cover" />
                        )
                      ) : running ? (
                        <div className="flex flex-col items-center gap-1">
                          <Loader2 className="h-5 w-5 text-indigo-400 animate-spin" />
                          <span className="text-[10px] text-sky-300 tabular-nums">{j.progress}%</span>
                        </div>
                      ) : (
                        <AlertTriangle className="h-5 w-5 text-rose-400" />
                      )}
                      <span className="absolute top-1 left-1 px-1.5 py-0.5 rounded bg-black/70 text-[9px] uppercase text-slate-200">
                        {j.task_type}
                      </span>
                    </div>
                    <div className="p-2">
                      <div className="text-[11px] text-slate-200 truncate">{j.prompt}</div>
                      <div className="text-[10px] text-slate-500 truncate mt-0.5">{j.stage_text}</div>
                    </div>
                  </button>
                )
              })}
            </div>
          )}
        </div>
      </div>

      {/* Gallery Reference Picker Modal (Studio assets only) */}
      {showGalleryPicker && (
        <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="studio-glass rounded-2xl max-w-4xl w-full max-h-[82vh] flex flex-col overflow-hidden">
            <div className="px-5 py-3.5 border-b border-white/10 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-semibold text-white">从云端作品库选择参考图</h3>
                <p className="text-xs text-slate-400">选取工作站已生成的图片作为参考图或首帧</p>
              </div>
              <button
                type="button"
                onClick={() => setShowGalleryPicker(false)}
                className="p-1.5 rounded-lg hover:bg-white/10 text-slate-400 hover:text-white cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="p-4 overflow-y-auto grid grid-cols-2 sm:grid-cols-4 gap-3">
              {studioImageItems.length === 0 ? (
                <div className="col-span-full text-center py-12 text-xs text-slate-400">暂无云端作品，请直接点击「上传图片」</div>
              ) : (
                studioImageItems.map((img) => {
                  const chosen = refAssets.some((r) => r.asset_id === img.asset_id)
                  return (
                    <button
                      key={img.asset_id}
                      type="button"
                      onClick={() => {
                        if (taskType === 'i2v' && maxRefAllowed === 1) {
                          setRefAssets([img])
                          setShowGalleryPicker(false)
                        } else {
                          setRefAssets((prev) =>
                            chosen
                              ? prev.filter((x) => x.asset_id !== img.asset_id)
                              : [...prev, img].slice(0, maxRefAllowed),
                          )
                        }
                      }}
                      className={`group relative aspect-square rounded-xl overflow-hidden border text-left cursor-pointer ${
                        chosen ? 'border-indigo-400 ring-2 ring-indigo-500/60' : 'border-white/10 hover:border-white/30'
                      }`}
                    >
                      <img src={withAccessUrl(img.url)} alt={img.filename} className="w-full h-full object-cover" />
                      {chosen && (
                        <div className="absolute top-2 right-2 w-6 h-6 rounded-full bg-indigo-500 flex items-center justify-center text-white">
                          <Check className="h-3.5 w-3.5" />
                        </div>
                      )}
                      <div className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/85 to-transparent p-2">
                        <div className="text-[10px] text-slate-200 truncate">{img.prompt || img.filename}</div>
                      </div>
                    </button>
                  )
                })
              )}
            </div>
            <div className="px-5 py-3 border-t border-white/10 flex justify-end">
              <button
                type="button"
                onClick={() => setShowGalleryPicker(false)}
                className="px-4 py-1.5 rounded-xl bg-indigo-500 hover:bg-indigo-400 text-xs font-medium text-white cursor-pointer"
              >
                确认选择（已选 {refAssets.length} 张）
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
