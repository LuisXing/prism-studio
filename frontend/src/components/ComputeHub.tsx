import React, { useState } from 'react'
import {
  Cpu,
  Layers,
  Loader2,
  PowerOff,
  RefreshCw,
  Server,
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

export const ComputeHub: React.FC<Props> = ({
  workers,
  models,
  selectedWorkerId,
  setSelectedWorkerId,
  onUseModelInStudio,
  onRefresh,
  onToast,
}) => {
  const onlineWorkers = workers.filter((w) => w.status !== 'offline')
  const activeWorker =
    onlineWorkers.find((w) => w.worker_id === selectedWorkerId) || onlineWorkers[0] || null

  const [busyAction, setBusyAction] = useState<string | null>(null)

  const dispatchCommand = async (
    workerId: string,
    action: 'load_model' | 'unload_model',
    model?: ModelSpec,
  ) => {
    const key = `${workerId}:${action}:${model?.id || ''}`
    setBusyAction(key)
    try {
      await api.sendWorkerCommand(workerId, { action, model_id: model?.id })
      onToast(
        action === 'load_model'
          ? `已切换加载模型：${model?.short_name}`
          : '已释放当前显卡显存',
        'success',
      )
      await onRefresh()
    } catch (err: any) {
      onToast(err?.message || '操作失败', 'error')
    } finally {
      setBusyAction(null)
    }
  }

  return (
    <div className="space-y-6">
      {/* Live Cloud GPU Nodes (Clean Client View — No Colab/Developer wording) */}
      <div className="studio-glass rounded-2xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              <Cpu className="h-4 w-4 text-sky-400" />
              云端显卡选择
            </h2>
            <p className="text-xs text-slate-400 mt-0.5">
              选择用于本次创作的在线 GPU 显卡节点，实时查看显存占用并一键切换已加载模型。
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

        {onlineWorkers.length === 0 ? (
          <div className="rounded-xl border border-dashed border-white/15 bg-black/25 p-8 text-center space-y-2">
            <Server className="h-9 w-9 text-slate-600 mx-auto" />
            <div className="text-sm font-medium text-slate-200">当前暂无在线 GPU 显卡</div>
            <p className="text-xs text-slate-400 max-w-md mx-auto">
              云端算力节点上线后将自动出现在这里，届时可直接切换显卡与加载模型。
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {onlineWorkers.map((w) => {
              const isSelected = selectedWorkerId === w.worker_id
              const vramPct = w.vram_total_mb > 0 ? Math.min(100, Math.round((w.vram_used_mb / w.vram_total_mb) * 100)) : 0
              return (
                <div
                  key={w.worker_id}
                  className={`rounded-2xl p-4 border transition ${
                    isSelected
                      ? 'bg-indigo-500/10 border-indigo-400/60'
                      : 'bg-[#0d121d] border-white/[0.08]'
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="w-2.5 h-2.5 rounded-full bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.8)]" />
                        <span className="text-sm font-semibold text-white">{w.gpu_name}</span>
                      </div>
                      <div className="text-xs text-slate-400 mt-0.5">{w.name}</div>
                    </div>

                    <button
                      type="button"
                      onClick={() => setSelectedWorkerId(isSelected ? 'auto' : w.worker_id)}
                      className={`px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer ${
                        isSelected
                          ? 'bg-indigo-500 text-white'
                          : 'bg-white/10 hover:bg-white/15 text-slate-200'
                      }`}
                    >
                      {isSelected ? '当前已选用' : '选用此显卡'}
                    </button>
                  </div>

                  {/* VRAM / Elastic Auto-Wake Status */}
                  {w.provider === 'modal' || w.provider === 'colab_auto' ? (
                    <div className="mt-3 rounded-xl bg-emerald-500/[0.07] border border-emerald-500/20 px-3 py-2 text-[11px] text-emerald-200 flex items-center justify-between gap-2">
                      <span className="flex items-center gap-1.5">
                        {w.status === 'loading' && <Loader2 className="h-3 w-3 animate-spin text-sky-300 shrink-0" />}
                        {w.provider === 'colab_auto'
                          ? w.status === 'loading'
                            ? '正在自动唤醒云端显卡...'
                            : '云端弹性显卡 · 按需自动唤醒'
                          : '云端弹性显卡 · 按需秒级唤醒'}
                      </span>
                      <span className="tabular-nums text-emerald-300 shrink-0">{Math.round(w.vram_total_mb / 1024)} GB 显存</span>
                    </div>
                  ) : (
                    <div className="mt-3 space-y-1">
                      <div className="flex justify-between text-[11px] text-slate-400 tabular-nums">
                        <span>显存占用 (VRAM)</span>
                        <span className="text-slate-200">
                          {(w.vram_used_mb / 1024).toFixed(1)} / {(w.vram_total_mb / 1024).toFixed(1)} GB ({vramPct}%)
                        </span>
                      </div>
                      <div className="h-2 rounded-full bg-white/10 overflow-hidden">
                        <div
                          className={`h-full transition-all ${
                            vramPct > 85 ? 'bg-rose-500' : vramPct > 60 ? 'bg-amber-400' : 'bg-gradient-to-r from-indigo-500 to-sky-400'
                          }`}
                          style={{ width: `${vramPct}%` }}
                        />
                      </div>
                    </div>
                  )}

                  <div className="mt-3 flex items-center justify-between gap-2 pt-2.5 border-t border-white/[0.06] text-xs">
                    <div className="text-slate-400 truncate">
                      {w.provider === 'modal' || w.provider === 'colab_auto' ? (
                        <span className="text-slate-300">{w.status_message}</span>
                      ) : (
                        <>
                          当前模型：<span className="text-slate-100 font-medium">{w.loaded_model_id || '空闲未加载'}</span>
                        </>
                      )}
                    </div>
                    {w.provider !== 'modal' && w.provider !== 'colab_auto' && (
                      <button
                        type="button"
                        disabled={Boolean(busyAction)}
                        onClick={() => dispatchCommand(w.worker_id, 'unload_model')}
                        className="shrink-0 px-2.5 py-1 rounded-lg bg-white/5 hover:bg-rose-500/20 text-slate-300 hover:text-rose-200 border border-white/10 text-[11px] flex items-center gap-1 cursor-pointer"
                      >
                        <PowerOff className="h-3 w-3" /> 释放显存
                      </button>
                    )}
                  </div>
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
                    去创作台使用
                  </button>

                  {ready && (
                    <button
                      type="button"
                      disabled={!activeWorker || busyAction === loadingKey}
                      onClick={() => activeWorker && dispatchCommand(activeWorker.worker_id, 'load_model', m)}
                      className="flex-1 py-2 rounded-xl bg-indigo-500/25 hover:bg-indigo-500/40 disabled:opacity-40 text-xs font-medium text-indigo-200 border border-indigo-400/30 flex items-center justify-center gap-1 transition cursor-pointer"
                    >
                      {busyAction === loadingKey ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Zap className="h-3.5 w-3.5" />}
                      {isLoaded ? '重新加载' : '预热显卡'}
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
