import React, { useEffect, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Cpu,
  Layers,
  Loader2,
  Play,
  PowerOff,
  RefreshCw,
  RotateCcw,
  Server,
  Square,
  Zap,
} from 'lucide-react'
import { api } from '../api/client'
import type {
  ModelSpec,
  TaskType,
  WorkerNode,
} from '../types'

interface Props {
  workers: WorkerNode[]
  models: ModelSpec[]
  selectedWorkerId: string
  setSelectedWorkerId: (id: string) => void
  onUseModelInStudio: (model: ModelSpec, task: TaskType) => void
  onRefresh: () => Promise<void>
  onToast: (msg: string, type?: 'info' | 'success' | 'error') => void
}

const BOOT_STEPS = ['1. 分配显卡', '2. 装推理环境', '3. 注册上线', '4. 就绪']

function formatElapsed(startedTs?: number | null, nowSec?: number): string {
  if (!startedTs || !nowSec) return ''
  const diff = Math.max(0, Math.floor(nowSec - startedTs))
  const m = Math.floor(diff / 60)
  const s = diff % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}

export const ComputeHub: React.FC<Props> = ({
  workers,
  models,
  selectedWorkerId,
  setSelectedWorkerId,
  onUseModelInStudio,
  onRefresh,
  onToast,
}) => {
  const visibleWorkers = workers.filter((w) => w.status !== 'offline')
  const activeWorker =
    visibleWorkers.find((w) => w.worker_id === selectedWorkerId) ||
    visibleWorkers.find((w) => w.provider !== 'colab_auto') ||
    visibleWorkers[0] ||
    null

  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [nowSec, setNowSec] = useState<number>(() => Date.now() / 1000)

  const hasLoadingWorker = visibleWorkers.some((w) => w.status === 'loading')
  useEffect(() => {
    if (!hasLoadingWorker) return
    const timer = window.setInterval(() => setNowSec(Date.now() / 1000), 1000)
    return () => window.clearInterval(timer)
  }, [hasLoadingWorker])

  const dispatchCommand = async (
    workerId: string,
    action: 'boot_only' | 'load_model' | 'unload_model',
    model?: ModelSpec,
  ) => {
    const key = `${workerId}:${action}:${model?.id || ''}`
    const targetWorker = visibleWorkers.find((w) => w.worker_id === workerId)
    setBusyAction(key)
    try {
      await api.sendWorkerCommand(workerId, { action, model_id: model?.id })
      if (action === 'boot_only') {
        onToast('已下发纯开机指令（空卡上线，不自动预加载模型）', 'success')
      } else if (action === 'load_model') {
        onToast(
          targetWorker?.status === 'loading' && !targetWorker.current_job_id
            ? `已中止旧模型加载并切换为：${model?.short_name}（约 2–3 秒生效）`
            : `已下发预热指令：${model?.short_name}（显卡开机与环境加载进度将实时显示）`,
          'success',
        )
      } else {
        onToast(
          targetWorker?.status === 'loading' && !targetWorker.current_job_id
            ? '已下发中止加载并释放显存指令（约 2–3 秒内生效）'
            : '已释放当前显卡显存',
          'success',
        )
      }
      await onRefresh()
    } catch (err: any) {
      onToast(err?.message || '操作失败', 'error')
    } finally {
      setBusyAction(null)
    }
  }

  return (
    <div className="space-y-6">
      {/* Live Cloud GPU Nodes (Clean 4-State Visual Clarity) */}
      <div className="studio-glass rounded-2xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              <Cpu className="h-4 w-4 text-sky-400" />
              云端显卡选择与实时状态
            </h2>
            <p className="text-xs text-slate-400 mt-0.5">
              清晰区分「已连接真卡」「开机部署进度」「启动失败」与「未开机待命」状态，选卡后即可直接用于创作。
            </p>
          </div>
          <button
            type="button"
            onClick={() => onRefresh()}
            className="px-3 py-1.5 rounded-xl bg-white/5 hover:bg-white/10 text-xs text-slate-300 border border-white/10 flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw className="h-3.5 w-3.5" /> 刷新显卡状态
          </button>
        </div>

        {visibleWorkers.length === 0 ? (
          <div className="rounded-xl border border-dashed border-white/15 bg-black/25 p-8 text-center space-y-2">
            <Server className="h-9 w-9 text-slate-600 mx-auto" />
            <div className="text-sm font-medium text-slate-200">当前暂无可用 GPU 显卡</div>
            <p className="text-xs text-slate-400 max-w-md mx-auto">
              云端算力节点上线或开放自动唤醒后将自动出现在这里。
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {visibleWorkers.map((w) => {
              const isSelected = selectedWorkerId === w.worker_id
              const isAuto = w.provider === 'colab_auto'
              const isModal = w.provider === 'modal'
              const isReal = !isAuto && !isModal
              const isBooting = w.status === 'loading' && isAuto
              const isRealLoading = w.status === 'loading' && isReal
              const isFailed = w.status === 'error'
              const isStandby = w.status === 'standby'
              const vramPct = w.vram_total_mb > 0 ? Math.min(100, Math.round((w.vram_used_mb / w.vram_total_mb) * 100)) : 0
              const boot = w.boot_info
              const elapsed = formatElapsed(boot?.started_ts, nowSec)

              const cardBorder = isFailed
                ? 'bg-rose-500/[0.06] border-rose-500/45'
                : isBooting || isRealLoading
                  ? 'bg-sky-500/[0.07] border-sky-400/50'
                  : isSelected
                    ? 'bg-indigo-500/10 border-indigo-400/60'
                    : isReal
                      ? 'bg-emerald-500/[0.05] border-emerald-500/35'
                      : 'bg-[#0d121d] border-white/[0.08]'

              const statusBadge = isFailed ? (
                <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-rose-500/20 text-rose-200 border border-rose-400/40 font-medium">
                  <AlertTriangle className="h-3 w-3" /> 启动失败
                </span>
              ) : isBooting ? (
                <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-sky-500/20 text-sky-200 border border-sky-400/40 font-medium tabular-nums">
                  <Loader2 className="h-3 w-3 animate-spin" /> 开机部署中 {boot?.progress ?? 15}%{elapsed ? ` · ${elapsed}` : ''}
                </span>
              ) : isRealLoading ? (
                <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-sky-500/20 text-sky-200 border border-sky-400/40 font-medium">
                  <Loader2 className="h-3 w-3 animate-spin" /> 真卡在线 · 加载模型中
                </span>
              ) : isStandby ? (
                <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-white/[0.06] text-slate-300 border border-white/15 font-medium">
                  ○ 待命（未开机 · 零耗费）
                </span>
              ) : w.status === 'busy' ? (
                <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-200 border border-amber-400/40 font-medium">
                  <Loader2 className="h-3 w-3 animate-spin" /> 真卡在线 · 推理中
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-200 border border-emerald-400/40 font-medium">
                  <CheckCircle2 className="h-3 w-3" /> 真卡已挂上 · 就绪
                </span>
              )

              const dotColor = isFailed
                ? 'bg-rose-500 shadow-[0_0_8px_rgba(244,63,94,0.8)]'
                : isBooting || isRealLoading
                  ? 'bg-sky-400 animate-pulse shadow-[0_0_8px_rgba(56,189,248,0.8)]'
                  : isStandby
                    ? 'bg-slate-500'
                    : 'bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.8)]'

              return (
                <div key={w.worker_id} className={`rounded-2xl p-4 border transition ${cardBorder}`}>
                  <div className="flex items-start justify-between gap-2">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className={`w-2.5 h-2.5 rounded-full shrink-0 ${dotColor}`} />
                        <span className="text-sm font-semibold text-white">{w.gpu_name}</span>
                        {statusBadge}
                      </div>
                      <div className="text-xs text-slate-400">{w.name}</div>
                    </div>

                    <button
                      type="button"
                      onClick={() => setSelectedWorkerId(isSelected ? 'auto' : w.worker_id)}
                      className={`shrink-0 px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer ${
                        isSelected
                          ? 'bg-indigo-500 text-white'
                          : 'bg-white/10 hover:bg-white/15 text-slate-200'
                      }`}
                    >
                      {isSelected ? '当前已选用' : '选用此显卡'}
                    </button>
                  </div>

                  {/* State Body: Failed / Booting / Standby / Real GPU VRAM */}
                  {isFailed ? (
                    <div className="mt-3 rounded-xl bg-rose-950/50 border border-rose-500/35 p-3 space-y-2">
                      <div className="text-xs font-medium text-rose-200 flex items-start gap-2">
                        <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400 mt-0.5" />
                        <span className="break-words">{boot?.error || w.status_message}</span>
                      </div>
                      <div className="flex items-center justify-between gap-2 pt-1">
                        <span className="text-[11px] text-rose-300/75">
                          重试开机将按纯空卡上线，不会强制预加载默认模型
                        </span>
                        <button
                          type="button"
                          disabled={Boolean(busyAction)}
                          onClick={() => dispatchCommand(w.worker_id, 'boot_only')}
                          className="shrink-0 px-2.5 py-1 rounded-lg bg-rose-500/25 hover:bg-rose-500/40 text-xs text-rose-100 border border-rose-400/40 flex items-center gap-1 cursor-pointer"
                        >
                          <RotateCcw className="h-3 w-3" /> 重试开机
                        </button>
                      </div>
                    </div>
                  ) : isBooting ? (
                    <div className="mt-3 rounded-xl bg-sky-950/35 border border-sky-400/30 p-3 space-y-2.5">
                      <div className="flex items-center justify-between text-[11px] text-sky-100">
                        <span className="font-medium truncate pr-2">{w.status_message}</span>
                        <span className="shrink-0 tabular-nums font-semibold text-sky-300">
                          {boot?.progress ?? 15}%
                        </span>
                      </div>
                      <div className="h-2 rounded-full bg-white/10 overflow-hidden">
                        <div
                          className="h-full bg-gradient-to-r from-indigo-500 via-sky-400 to-emerald-400 transition-all duration-500"
                          style={{ width: `${Math.max(8, boot?.progress ?? 15)}%` }}
                        />
                      </div>
                      <div className="grid grid-cols-4 gap-1.5 pt-0.5">
                        {BOOT_STEPS.map((label, idx) => {
                          const stepNum = idx + 1
                          const current = boot?.step_index ?? 1
                          const done = stepNum < current
                          const active = stepNum === current
                          return (
                            <div
                              key={label}
                              className={`text-center text-[10px] py-1 px-1 rounded-md border ${
                                done
                                  ? 'bg-emerald-500/15 border-emerald-400/35 text-emerald-200'
                                  : active
                                    ? 'bg-sky-500/20 border-sky-400/50 text-sky-100 font-medium'
                                    : 'bg-white/[0.03] border-white/[0.06] text-slate-500'
                              }`}
                            >
                              {done ? '✓ ' : ''}
                              {label}
                            </div>
                          )
                        })}
                      </div>
                      {boot?.log_tail && (
                        <div className="text-[10px] text-slate-400 font-mono truncate">
                          最新进度：{boot.log_tail}
                        </div>
                      )}
                    </div>
                  ) : isStandby || isModal ? (
                    <div className="mt-3 rounded-xl bg-white/[0.03] border border-white/[0.08] px-3 py-2.5 text-[11px] text-slate-300 flex items-center justify-between gap-2">
                      <span className="truncate">{w.status_message}</span>
                      <div className="flex items-center gap-2 shrink-0">
                        <span className="tabular-nums text-slate-400">{Math.round(w.vram_total_mb / 1024)} GB 显存</span>
                        {isStandby && isAuto && (
                          <button
                            type="button"
                            disabled={Boolean(busyAction)}
                            onClick={() => dispatchCommand(w.worker_id, 'boot_only')}
                            className="px-2.5 py-1 rounded-lg bg-indigo-500/20 hover:bg-indigo-500/35 text-indigo-200 border border-indigo-400/35 text-[11px] font-medium flex items-center gap-1 cursor-pointer"
                          >
                            <Play className="h-3 w-3" /> 仅开机
                          </button>
                        )}
                      </div>
                    </div>
                  ) : (
                    <div className="mt-3 space-y-2">
                      <div className="space-y-1">
                        <div className="flex justify-between text-[11px] text-slate-400 tabular-nums">
                          <span>真实显存占用 (VRAM)</span>
                          <span className="text-slate-200">
                            {(w.vram_used_mb / 1024).toFixed(1)} / {(w.vram_total_mb / 1024).toFixed(1)} GB ({vramPct}%)
                          </span>
                        </div>
                        <div className="h-2 rounded-full bg-white/10 overflow-hidden">
                          <div
                            className={`h-full transition-all ${
                              vramPct > 85 ? 'bg-rose-500' : vramPct > 60 ? 'bg-amber-400' : 'bg-gradient-to-r from-emerald-500 to-sky-400'
                            }`}
                            style={{ width: `${Math.max(2, vramPct)}%` }}
                          />
                        </div>
                      </div>
                      {isRealLoading && (
                        <div className="rounded-lg bg-sky-500/10 border border-sky-400/30 px-2.5 py-1.5 text-[11px] text-sky-200 flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5 min-w-0">
                            <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0 text-sky-400" />
                            <span className="truncate">{w.status_message}</span>
                          </div>
                          {!w.current_job_id ? (
                            <button
                              type="button"
                              disabled={Boolean(busyAction)}
                              onClick={() => dispatchCommand(w.worker_id, 'unload_model')}
                              className="shrink-0 px-2 py-0.5 rounded-md bg-rose-500/20 hover:bg-rose-500/35 text-rose-200 border border-rose-400/40 text-[10px] font-medium flex items-center gap-1 cursor-pointer"
                            >
                              <Square className="h-2.5 w-2.5 fill-current" /> 中止加载
                            </button>
                          ) : (
                            <span className="shrink-0 text-[10px] text-sky-300/75">创作台可取消任务</span>
                          )}
                        </div>
                      )}
                    </div>
                  )}

                  {/* Card Footer */}
                  {isReal && (
                    <div className="mt-3 flex items-center justify-between gap-2 pt-2.5 border-t border-white/[0.06] text-xs">
                      <div className="text-slate-400 truncate">
                        当前显存模型：<span className="text-slate-100 font-medium">{w.loaded_model_id || '空闲未加载'}</span>
                      </div>
                      <button
                        type="button"
                        disabled={Boolean(busyAction)}
                        onClick={() => dispatchCommand(w.worker_id, 'unload_model')}
                        className={`shrink-0 px-2.5 py-1 rounded-lg border text-[11px] flex items-center gap-1 cursor-pointer ${
                          isRealLoading && !w.current_job_id
                            ? 'bg-rose-500/20 hover:bg-rose-500/35 text-rose-200 border-rose-400/40'
                            : 'bg-white/5 hover:bg-rose-500/20 text-slate-300 hover:text-rose-200 border-white/10'
                        }`}
                      >
                        <PowerOff className="h-3 w-3" /> {isRealLoading && !w.current_job_id ? '中止加载' : '释放显存'}
                      </button>
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </div>

      {/* Model Center (Client View) */}
      <div className="studio-glass rounded-2xl p-5 space-y-4">
        <div>
          <h2 className="text-base font-semibold text-white flex items-center gap-2">
            <Layers className="h-4 w-4 text-indigo-400" />
            开源模型切换中心
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            覆盖文生图、图生图、文生视频与图生视频模型，支持一键预加载至当前选定显卡。
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {models.map((m) => {
            const ready = Boolean(m.is_ready ?? m.drive_ready)
            const isLoaded = m.loaded_on_workers.length > 0
            const loadingKey = activeWorker ? `${activeWorker.worker_id}:load_model:${m.id}` : ''
            return (
              <div
                key={m.id}
                className={`rounded-2xl p-4 border flex flex-col justify-between gap-3 ${
                  isLoaded
                    ? 'bg-emerald-500/[0.07] border-emerald-400/40'
                    : ready
                      ? 'bg-[#0e1320] border-white/[0.09]'
                      : 'bg-[#0b0f18] border-white/[0.06] opacity-80'
                }`}
              >
                <div className="space-y-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="text-sm font-semibold text-white">{m.name}</div>
                      <div className="flex flex-wrap gap-1 mt-1">
                        {m.tasks.map((t) => (
                          <span
                            key={t}
                            className="text-[10px] uppercase px-1.5 py-0.5 rounded bg-indigo-500/20 text-indigo-200 font-medium"
                          >
                            {t}
                          </span>
                        ))}
                        {m.uncensored && (
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-fuchsia-500/20 text-fuchsia-200">
                            去审查
                          </span>
                        )}
                      </div>
                    </div>
                    <span
                      className={`shrink-0 text-[10px] px-2 py-0.5 rounded-full font-medium border ${
                        isLoaded
                          ? 'bg-emerald-500/20 text-emerald-300 border-emerald-400/40'
                          : ready
                            ? 'bg-sky-500/15 text-sky-300 border-sky-400/30'
                            : 'bg-white/5 text-slate-400 border-white/10'
                      }`}
                    >
                      {isLoaded ? '● 显存已加载' : ready ? '✓ 已就绪' : '待部署'}
                    </span>
                  </div>

                  <div className="flex flex-wrap gap-1.5">
                    {m.capabilities.map((c) => (
                      <span key={c} className="text-[10px] px-2 py-0.5 rounded-md bg-white/[0.04] text-slate-300">
                        {c}
                      </span>
                    ))}
                  </div>

                  <div className="text-[11px] text-slate-400 tabular-nums">
                    推荐显存：<span className="text-slate-200">≥ {m.min_vram_gb} GB</span>
                  </div>
                </div>

                <div className="pt-3 border-t border-white/[0.07] flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => onUseModelInStudio(m, m.tasks[0])}
                    className="flex-1 py-2 rounded-xl bg-white/10 hover:bg-white/15 text-xs font-medium text-white transition cursor-pointer"
                  >
                    {m.tasks.includes('chat') ? '去 AI 对话使用' : '去创作台使用'}
                  </button>

                  {ready && (
                    <button
                      type="button"
                      disabled={
                        !activeWorker ||
                        busyAction === loadingKey ||
                        (activeWorker.status === 'loading' && (activeWorker.provider === 'colab_auto' || Boolean(activeWorker.current_job_id)))
                      }
                      onClick={() => activeWorker && dispatchCommand(activeWorker.worker_id, 'load_model', m)}
                      className="flex-1 py-2 rounded-xl bg-indigo-500/25 hover:bg-indigo-500/40 disabled:opacity-40 text-xs font-medium text-indigo-200 border border-indigo-400/30 flex items-center justify-center gap-1 transition cursor-pointer"
                    >
                      {busyAction === loadingKey ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Zap className="h-3.5 w-3.5" />}
                      {isLoaded
                        ? '重新加载'
                        : activeWorker?.status === 'standby'
                          ? '开机并预热'
                          : activeWorker?.status === 'loading' && !activeWorker.current_job_id && activeWorker.provider !== 'colab_auto'
                            ? '中止并切换'
                            : '预热显卡'}
                    </button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}
