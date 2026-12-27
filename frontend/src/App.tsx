import React, { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  Bot,
  CheckCircle2,
  Cpu,
  Image as ImageIcon,
  KeyRound,
  Layers,
  Loader2,
  Lock,
  Sparkles,
  XCircle,
} from 'lucide-react'
import { api, setActiveAccessToken } from './api/client'
import { AdminConsole } from './components/AdminConsole'
import { ChatStudio } from './components/ChatStudio'
import { CloudGallery } from './components/CloudGallery'
import { ComputeHub } from './components/ComputeHub'
import { CreationStudio } from './components/CreationStudio'
import type {
  AccessProfile,
  AssetItem,
  BootstrapResponse,
  ColabApiStatus,
  JobItem,
  ModalStatus,
  ModelSpec,
  TaskType,
  WorkerCommand,
  WorkerNode,
} from './types'

type NavTab = 'studio' | 'chat' | 'gallery' | 'compute'

interface ToastItem {
  id: number
  msg: string
  type: 'info' | 'success' | 'error'
}

export default function App() {
  const isAdminRoute = window.location.pathname.startsWith('/admin')

  const [nav, setNav] = useState<NavTab>('studio')
  const [boot, setBoot] = useState<BootstrapResponse | null>(null)
  const [workers, setWorkers] = useState<WorkerNode[]>([])
  const [models, setModels] = useState<ModelSpec[]>([])
  const [modalStatus, setModalStatus] = useState<ModalStatus | null>(null)
  const [colabApiStatus, setColabApiStatus] = useState<ColabApiStatus | null>(null)
  const [accessProfile, setAccessProfile] = useState<AccessProfile | null>(null)
  const [accessBlockedMsg, setAccessBlockedMsg] = useState<string | null>(null)
  const [manualAccessInput, setManualAccessInput] = useState<string>('')
  const [jobs, setJobs] = useState<JobItem[]>([])
  const [commands, setCommands] = useState<WorkerCommand[]>([])
  const [galleryItems, setGalleryItems] = useState<AssetItem[]>([])
  const [loading, setLoading] = useState(true)
  const [toasts, setToasts] = useState<ToastItem[]>([])

  // Shared Studio State
  const [taskType, setTaskType] = useState<TaskType>('t2i')
  const [selectedModelId, setSelectedModelId] = useState<string>('qwen-image-2.1-uncensored')
  const [selectedWorkerId, setSelectedWorkerId] = useState<string>('auto')
  const [prompt, setPrompt] = useState<string>('')
  const [negativePrompt, setNegativePrompt] = useState<string>('')
  const [refAssets, setRefAssets] = useState<AssetItem[]>([])
  const [stageFocusAsset, setStageFocusAsset] = useState<AssetItem | null>(null)

  const addToast = useCallback((msg: string, type: 'info' | 'success' | 'error' = 'info') => {
    const id = Date.now() + Math.random()
    setToasts((prev) => [...prev.slice(-3), { id, msg, type }])
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id))
    }, 4200)
  }, [])

  const fetchAll = useCallback(async (isInitial = false) => {
    try {
      const [b, g] = await Promise.all([api.bootstrap(), api.listGallery({})])
      setAccessBlockedMsg(null)
      setBoot(b)
      setWorkers(b.workers)
      setModels(b.models)
      setModalStatus(b.modal)
      setColabApiStatus(b.colab_api)
      if (b.access_profile) {
        setAccessProfile(b.access_profile)
        const allowedVisualTasks: TaskType[] = (
          b.access_profile.permissions?.allowed_tasks || ['t2i', 'i2i', 't2v', 'i2v', 'chat']
        ).filter((t) => t !== 'chat')
        if (allowedVisualTasks.length > 0) {
          setTaskType((prev) => (allowedVisualTasks.includes(prev) ? prev : allowedVisualTasks[0]))
        }
      }
      setJobs(b.recent_jobs)
      setCommands(b.recent_commands)
      setGalleryItems(g.items)
    } catch (err: any) {
      if (err?.status === 403 && !isAdminRoute) {
        setAccessBlockedMsg(String(err.message || '当前工作站需要专属访问链接才能进入').replace(/^ACCESS_LINK_[A-Z_]+:\s*/, ''))
      } else if (isInitial) {
        addToast(err?.message || '连接服务失败', 'error')
      }
    } finally {
      if (isInitial) setLoading(false)
    }
  }, [addToast, isAdminRoute])

  useEffect(() => {
    fetchAll(true)
  }, [fetchAll])

  const hasRunningJob = useMemo(
    () => jobs.some((j) => ['queued', 'claimed', 'loading_model', 'running', 'uploading'].includes(j.status)),
    [jobs],
  )
  const hasBootingGpu = useMemo(
    () =>
      workers.some((w) => w.status === 'loading') ||
      Boolean(colabApiStatus?.booting && colabApiStatus.booting.length > 0),
    [workers, colabApiStatus],
  )
  const hasActiveWork = useMemo(() => {
    const cmdActive = commands.some((c) => ['pending', 'running'].includes(c.status))
    return hasRunningJob || cmdActive || hasBootingGpu
  }, [hasRunningJob, commands, hasBootingGpu])

  useEffect(() => {
    if (accessBlockedMsg) return
    const interval = window.setInterval(async () => {
      try {
        const [wRes, jRes] = await Promise.all([api.getWorkers(), api.listJobs(40)])
        setWorkers(wRes.workers)
        setModels(wRes.models)
        if (wRes.modal) setModalStatus(wRes.modal)
        if (wRes.colab_api) setColabApiStatus((prev) => ({ ...(prev || {}), ...wRes.colab_api }))
        if (wRes.access_profile) setAccessProfile(wRes.access_profile)
        setCommands(wRes.commands)
        setJobs((prev) => {
          const hadRunning = prev.some((x) => !['completed', 'failed', 'cancelled'].includes(x.status))
          const nowCompleted = jRes.jobs.some(
            (x) => x.status === 'completed' && !prev.some((p) => p.job_id === x.job_id && p.status === 'completed'),
          )
          if (hadRunning && nowCompleted) {
            api.listGallery({}).then((g) => setGalleryItems(g.items)).catch(() => {})
          }
          return jRes.jobs
        })
      } catch {
        // silent poll
      }
    }, hasActiveWork ? 2000 : 5000)
    return () => window.clearInterval(interval)
  }, [hasActiveWork, accessBlockedMsg])

  const onlineWorkers = useMemo(() => workers.filter((w) => w.status !== 'offline'), [workers])

  // Seamless handover: if user selected standby colab-auto-A100 and real A100 just came online, auto-switch selection to it!
  useEffect(() => {
    if (selectedWorkerId === 'auto') return
    if (onlineWorkers.some((w) => w.worker_id === selectedWorkerId)) return
    if (selectedWorkerId.startsWith('colab-auto-')) {
      const acc = selectedWorkerId.replace('colab-auto-', '').toUpperCase()
      const matchedReal = onlineWorkers.find(
        (w) => w.provider !== 'colab_auto' && w.provider !== 'modal' && w.gpu_name.toUpperCase().includes(acc),
      )
      if (matchedReal) {
        setSelectedWorkerId(matchedReal.worker_id)
        return
      }
    }
    setSelectedWorkerId('auto')
  }, [onlineWorkers, selectedWorkerId])
  const liveRealWorker = useMemo(
    () => onlineWorkers.find((w) => w.provider !== 'colab_auto' && w.provider !== 'modal' && w.status !== 'error') || null,
    [onlineWorkers],
  )
  const bootingWorker = useMemo(() => onlineWorkers.find((w) => w.status === 'loading') || null, [onlineWorkers])
  const failedWorker = useMemo(() => onlineWorkers.find((w) => w.status === 'error') || null, [onlineWorkers])
  const standbyWorker = useMemo(() => onlineWorkers.find((w) => w.status === 'standby') || null, [onlineWorkers])
  const studioCount = useMemo(() => galleryItems.filter((a) => a.source === 'studio').length, [galleryItems])
  const allowComputeTab = accessProfile?.permissions?.allow_compute_tab ?? true
  const allowChatTab = (accessProfile?.permissions?.allowed_tasks || ['t2i', 'i2i', 't2v', 'i2v', 'chat']).includes('chat')

  const handleSendToMode = (mode: 'i2i' | 'i2v', asset: AssetItem) => {
    setTaskType(mode)
    setRefAssets([asset])
    if (mode === 'i2i') {
      setStageFocusAsset(asset)
    }
    const compatible = models.filter((m) => m.tasks.includes(mode))
    const best =
      compatible.find((m) => m.is_ready ?? m.drive_ready) || compatible.find((m) => m.recommended) || compatible[0]
    if (best) setSelectedModelId(best.id)
    setNav('studio')
    addToast(
      mode === 'i2i'
        ? '已载入画布「持续优化」模式，可直接输入修改指令连续精修'
        : '已载入至「图生视频」',
      'info',
    )
  }

  const handleReusePrompt = (asset: AssetItem) => {
    if (asset.prompt) setPrompt(asset.prompt)
    if (asset.task_type && ['t2i', 'i2i', 't2v', 'i2v'].includes(asset.task_type)) {
      setTaskType(asset.task_type as TaskType)
    }
    if (asset.model_id && models.some((m) => m.id === asset.model_id)) {
      setSelectedModelId(asset.model_id)
    }
    setNav('studio')
    addToast('已复用历史作品提示词与模型设置', 'info')
  }

  const handleUseModelInStudio = (model: ModelSpec, task: TaskType) => {
    if (task === 'chat') {
      setNav('chat')
      addToast(`已前往 AI 对话台使用：${model.short_name}`, 'info')
      return
    }
    setTaskType(task)
    setSelectedModelId(model.id)
    setNav('studio')
    addToast(`已切换工作台模型：${model.short_name}`, 'info')
  }

  const handleSendPromptToStudio = (promptText: string) => {
    setPrompt(promptText)
    setTaskType('t2i')
    setNav('studio')
    addToast('已将对话内容载入视觉创作提示词框', 'success')
  }

  const handleToggleFavorite = async (assetId: string) => {
    try {
      const { asset } = await api.toggleFavorite(assetId)
      setGalleryItems((prev) => prev.map((a) => (a.asset_id === assetId ? asset : a)))
    } catch (err: any) {
      addToast(err?.message || '操作失败', 'error')
    }
  }

  const handleDeleteAsset = async (assetId: string) => {
    if (!window.confirm('确认从云端作品库删除该文件？删除后不可恢复。')) return
    try {
      await api.deleteAsset(assetId)
      setGalleryItems((prev) => prev.filter((a) => a.asset_id !== assetId))
      addToast('已删除云端作品', 'info')
    } catch (err: any) {
      addToast(err?.message || '删除失败', 'error')
    }
  }

  const handleRescanGallery = async () => {
    try {
      const res = await api.rescanGallery()
      const g = await api.listGallery({})
      setGalleryItems(g.items)
      addToast(`同步完成（新增 ${res.indexed_studio} 件工作站作品）`, 'success')
    } catch (err: any) {
      addToast(err?.message || '同步失败', 'error')
    }
  }

  const handleCancelJob = async (jobId: string) => {
    try {
      const { job } = await api.cancelJob(jobId)
      setJobs((prev) => prev.map((j) => (j.job_id === jobId ? job : j)))
      addToast('已取消该任务', 'info')
    } catch (err: any) {
      addToast(err?.message || '取消失败', 'error')
    }
  }

  if (loading) {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center gap-3 text-slate-300">
        <Loader2 className="h-8 w-8 text-indigo-400 animate-spin" />
        <div className="text-sm">正在连接 Prism Studio...</div>
      </div>
    )
  }

  if (accessBlockedMsg && !isAdminRoute) {
    const handleEnterToken = () => {
      const raw = manualAccessInput.trim()
      if (!raw) return
      let tok = raw
      try {
        if (raw.includes('access=')) {
          const parsed = new URL(raw.startsWith('http') ? raw : `http://x/${raw.replace(/^\/+/, '')}`)
          tok = parsed.searchParams.get('access') || raw
        }
      } catch {
        // ignore
      }
      setActiveAccessToken(tok)
      setLoading(true)
      fetchAll(true)
    }

    return (
      <div className="min-h-screen flex items-center justify-center p-4">
        <div className="studio-glass rounded-3xl max-w-md w-full p-7 border border-white/10 text-center space-y-5">
          <div className="mx-auto w-14 h-14 rounded-2xl bg-indigo-500/15 border border-indigo-400/35 flex items-center justify-center">
            <Lock className="h-7 w-7 text-indigo-300" />
          </div>
          <div className="space-y-1.5">
            <h1 className="text-lg font-bold text-white">PRISM STUDIO · 受邀专属工作站</h1>
            <p className="text-xs text-slate-300 leading-relaxed">{accessBlockedMsg}</p>
          </div>
          <div className="space-y-2.5 text-left">
            <label className="text-[11px] text-slate-400 flex items-center gap-1.5">
              <KeyRound className="h-3.5 w-3.5 text-indigo-400" />
              已有专属链接或访问口令？粘贴后即可进入独立工作空间：
            </label>
            <input
              type="text"
              value={manualAccessInput}
              onChange={(e) => setManualAccessInput(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleEnterToken()}
              placeholder="粘贴完整链接或 prism_xxxx 口令"
              className="w-full bg-black/50 border border-white/15 rounded-xl px-3 py-2.5 text-xs text-white focus:outline-none focus:border-indigo-400"
            />
            <button
              type="button"
              onClick={handleEnterToken}
              className="w-full py-2.5 rounded-xl bg-gradient-to-r from-indigo-500 to-sky-500 hover:brightness-110 text-xs font-semibold text-white cursor-pointer"
            >
              进入我的专属空间
            </button>
          </div>
        </div>
      </div>
    )
  }

  if (!boot) {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center gap-3 text-slate-300">
        <Loader2 className="h-8 w-8 text-indigo-400 animate-spin" />
        <div className="text-sm">正在初始化工作站...</div>
      </div>
    )
  }

  const toastNode = (
    <div className="fixed bottom-5 right-5 z-50 flex flex-col gap-2 max-w-sm">
      {toasts.map((t) => (
        <div
          key={t.id}
          className={`px-4 py-2.5 rounded-xl border shadow-2xl backdrop-blur-xl text-xs flex items-center gap-2 ${
            t.type === 'success'
              ? 'bg-emerald-950/90 border-emerald-500/40 text-emerald-100'
              : t.type === 'error'
                ? 'bg-rose-950/90 border-rose-500/40 text-rose-100'
                : 'bg-slate-900/95 border-white/15 text-slate-100'
          }`}
        >
          {t.type === 'success' ? (
            <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" />
          ) : t.type === 'error' ? (
            <XCircle className="h-4 w-4 text-rose-400 shrink-0" />
          ) : (
            <Sparkles className="h-4 w-4 text-indigo-400 shrink-0" />
          )}
          <span>{t.msg}</span>
        </div>
      ))}
    </div>
  )

  if (isAdminRoute) {
    return (
      <>
        <AdminConsole
          workers={workers}
          models={models}
          modalStatus={modalStatus || boot.modal}
          colabApiStatus={colabApiStatus || boot.colab_api}
          isLocalAdmin={boot.is_local_admin}
          commands={commands}
          storage={boot.storage}
          driveAccount={boot.drive_account}
          galleryItems={galleryItems}
          onRefresh={() => fetchAll(false)}
          onRescanGallery={handleRescanGallery}
          onToast={addToast}
        />
        {toastNode}
      </>
    )
  }

  return (
    <div className="min-h-screen flex flex-col">
      {/* CLEAN CLIENT-FACING TOP BAR */}
      <header className="sticky top-0 z-30 border-b border-white/[0.07] bg-[#080a0f]/85 backdrop-blur-xl">
        <div className="max-w-[1680px] mx-auto px-4 sm:px-6 h-16 flex items-center justify-between gap-4">
          {/* Brand */}
          <div className="flex items-center gap-2.5 shrink-0">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-indigo-500 via-violet-500 to-sky-400 flex items-center justify-center shadow-lg shadow-indigo-500/30 shrink-0">
              <Sparkles className="h-5 w-5 text-white" />
            </div>
            <div className="whitespace-nowrap">
              <div className="text-sm font-bold tracking-tight text-white flex items-center gap-2">
                PRISM STUDIO
                <span className="text-[10px] font-medium px-1.5 py-0.5 rounded-md bg-indigo-500/20 text-indigo-300 border border-indigo-400/30 whitespace-nowrap">
                  AI 视觉工作站
                </span>
              </div>
              <div className="text-[11px] text-slate-400 hidden xl:block">
                图像与视频一站式创作 · 云端存储 · 实时显卡调度
              </div>
            </div>
          </div>

          {/* Center Nav Pills */}
          <nav className="flex items-center gap-1 bg-white/[0.04] p-1 rounded-xl border border-white/[0.07] shrink-0">
            {([
              { id: 'studio' as const, label: '创作工作台', icon: <Layers className="h-3.5 w-3.5 shrink-0" />, show: true },
              { id: 'chat' as const, label: 'AI 对话', icon: <Bot className="h-3.5 w-3.5 shrink-0" />, show: allowChatTab },
              { id: 'gallery' as const, label: `云端作品库 (${studioCount})`, icon: <ImageIcon className="h-3.5 w-3.5 shrink-0" />, show: true },
              { id: 'compute' as const, label: '显卡与模型', icon: <Cpu className="h-3.5 w-3.5 shrink-0" />, show: allowComputeTab },
            ]).filter((item) => item.show).map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setNav(item.id)}
                className={`px-3.5 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 whitespace-nowrap transition cursor-pointer ${
                  nav === item.id
                    ? 'bg-indigo-500 text-white shadow shadow-indigo-500/30'
                    : 'text-slate-300 hover:text-white hover:bg-white/5'
                }`}
              >
                {item.icon}
                <span>{item.label}</span>
              </button>
            ))}
          </nav>

          {/* Right Live GPU Status + Isolated Workspace Badge */}
          <div className="hidden lg:flex items-center gap-2 shrink-0">
            {accessProfile?.mode === 'link' && (
              <div className="px-2.5 py-1.5 rounded-xl bg-indigo-500/15 border border-indigo-400/30 text-[11px] text-indigo-200 whitespace-nowrap">
                {accessProfile.label}
                {accessProfile.max_jobs > 0 && ` · 余 ${accessProfile.jobs_remaining}/${accessProfile.max_jobs}`}
              </div>
            )}

            <button
              type="button"
              onClick={() => allowComputeTab && setNav('compute')}
              className={`px-3 py-1.5 rounded-xl border text-xs flex items-center gap-2 whitespace-nowrap transition ${
                allowComputeTab ? 'cursor-pointer' : 'cursor-default'
              } ${
                liveRealWorker
                  ? 'bg-emerald-500/15 border-emerald-400/40 text-emerald-200 hover:bg-emerald-500/20'
                  : bootingWorker
                    ? 'bg-sky-500/15 border-sky-400/40 text-sky-200 hover:bg-sky-500/20'
                    : failedWorker
                      ? 'bg-rose-500/15 border-rose-400/40 text-rose-200 hover:bg-rose-500/20'
                      : standbyWorker
                        ? 'bg-white/[0.05] border-white/15 text-slate-200 hover:bg-white/10'
                        : 'bg-white/[0.04] border-white/10 text-slate-400'
              }`}
            >
              {bootingWorker && !liveRealWorker ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-400 shrink-0" />
              ) : failedWorker && !liveRealWorker ? (
                <AlertTriangle className="h-3.5 w-3.5 text-rose-400 shrink-0" />
              ) : (
                <span
                  className={`w-2 h-2 rounded-full shrink-0 ${
                    liveRealWorker
                      ? 'bg-emerald-400 animate-pulse'
                      : standbyWorker
                        ? 'bg-slate-400'
                        : 'bg-slate-600'
                  }`}
                />
              )}
              {liveRealWorker
                ? liveRealWorker.status === 'loading'
                  ? `${liveRealWorker.gpu_name} · 加载模型中`
                  : `${liveRealWorker.gpu_name} · 真卡在线`
                : bootingWorker
                  ? `${bootingWorker.gpu_name} · 开机中 ${bootingWorker.boot_info?.progress ?? 15}%`
                  : failedWorker
                    ? `${failedWorker.gpu_name} · 启动失败`
                    : standbyWorker
                      ? '云端算力待命 · 自动开机'
                      : '暂无可用算力'}
            </button>

            {hasRunningJob && (
              <div className="px-2.5 py-1.5 rounded-xl bg-sky-500/15 border border-sky-400/30 text-xs text-sky-200 flex items-center gap-1.5 whitespace-nowrap">
                <Activity className="h-3.5 w-3.5 animate-pulse shrink-0" />
                生成中
              </div>
            )}
          </div>
        </div>
      </header>

      {/* MAIN WORKSPACE */}
      <main className="flex-1 max-w-[1680px] w-full mx-auto px-4 sm:px-6 py-5">
        {nav === 'studio' && (
          <CreationStudio
            taskType={taskType}
            setTaskType={setTaskType}
            selectedModelId={selectedModelId}
            setSelectedModelId={setSelectedModelId}
            selectedWorkerId={selectedWorkerId}
            setSelectedWorkerId={setSelectedWorkerId}
            prompt={prompt}
            setPrompt={setPrompt}
            negativePrompt={negativePrompt}
            setNegativePrompt={setNegativePrompt}
            refAssets={refAssets}
            setRefAssets={setRefAssets}
            stageFocusAsset={stageFocusAsset}
            onClearStageFocusAsset={() => setStageFocusAsset(null)}
            models={models}
            workers={workers}
            permissions={accessProfile?.permissions}
            imageResolutions={boot.image_resolutions}
            videoResolutions={boot.video_resolutions}
            jobs={jobs}
            galleryItems={galleryItems}
            onJobCreated={(job) => setJobs((prev) => [job, ...prev])}
            onCancelJob={handleCancelJob}
            onSendToMode={handleSendToMode}
            onToggleFavorite={handleToggleFavorite}
            onGoCompute={() => allowComputeTab && setNav('compute')}
            onToast={addToast}
          />
        )}

        {nav === 'chat' && allowChatTab && (
          <ChatStudio
            models={models}
            workers={workers}
            jobs={jobs}
            selectedWorkerId={selectedWorkerId}
            setSelectedWorkerId={setSelectedWorkerId}
            onJobCreated={(job) => setJobs((prev) => [job, ...prev])}
            onCancelJob={handleCancelJob}
            onSendPromptToStudio={handleSendPromptToStudio}
            onGoCompute={() => allowComputeTab && setNav('compute')}
            allowComputeTab={allowComputeTab}
            onToast={addToast}
          />
        )}

        {nav === 'gallery' && (
          <CloudGallery
            items={galleryItems}
            allowDelete={accessProfile?.permissions?.allow_delete_assets ?? true}
            allowDownload={accessProfile?.permissions?.allow_download ?? true}
            allowedTasks={accessProfile?.permissions?.allowed_tasks ?? ['t2i', 'i2i', 't2v', 'i2v']}
            onRescan={handleRescanGallery}
            onToggleFavorite={handleToggleFavorite}
            onDelete={handleDeleteAsset}
            onSendToMode={handleSendToMode}
            onReusePrompt={handleReusePrompt}
            onToast={addToast}
          />
        )}

        {nav === 'compute' && allowComputeTab && (
          <ComputeHub
            workers={workers}
            models={models}
            selectedWorkerId={selectedWorkerId}
            setSelectedWorkerId={setSelectedWorkerId}
            onUseModelInStudio={handleUseModelInStudio}
            onRefresh={() => fetchAll(false)}
            onToast={addToast}
          />
        )}
      </main>

      {toastNode}
    </div>
  )
}
