import React, { useCallback, useEffect, useState } from 'react'
import {
  AlertTriangle,
  ArrowLeft,
  Cloud,
  Copy,
  Cpu,
  Download,
  Eraser,
  ExternalLink,
  FileText,
  FolderSync,
  HardDrive,
  KeyRound,
  Layers,
  Link2,
  Loader2,
  Lock,
  Play,
  Plus,
  PowerOff,
  RefreshCw,
  Save,
  Shield,
  Terminal,
  Trash2,
  Users,
  Zap,
} from 'lucide-react'
import { api } from '../api/client'
import { copyTextToClipboard } from '../utils/clipboard'
import type {
  AccessLinkItem,
  AssetItem,
  ColabApiStatus,
  ColabConnectInfo,
  ModalStatus,
  ModelSpec,
  StorageSummary,
  TaskType,
  WorkerCommand,
  WorkerNode,
} from '../types'

interface Props {
  workers: WorkerNode[]
  models: ModelSpec[]
  modalStatus: ModalStatus
  colabApiStatus: ColabApiStatus
  isLocalAdmin: boolean
  commands: WorkerCommand[]
  storage: StorageSummary
  driveAccount: string
  galleryItems: AssetItem[]
  onRefresh: () => Promise<void>
  onRescanGallery: () => Promise<void>
  onToast: (msg: string, type?: 'info' | 'success' | 'error') => void
}

const PIN_STORAGE_KEY = 'prism_admin_pin_session'

const DEFAULT_COLAB_API_STATUS: ColabApiStatus = {
  configured: false,
  auto_boot_enabled: true,
  idle_shutdown_minutes: 15,
  default_accelerator: 'L4',
  quantize_8bit: true,
  enabled_accelerators: ['L4', 'A100'],
  eligible_specs: [],
  drive_models: [],
  booting: [],
  active_runtime_count: 0,
}

export const AdminConsole: React.FC<Props> = ({
  workers,
  models,
  modalStatus,
  colabApiStatus,
  isLocalAdmin,
  commands,
  storage,
  driveAccount,
  galleryItems,
  onRefresh,
  onRescanGallery,
  onToast,
}) => {
  const initialColabApi = colabApiStatus || DEFAULT_COLAB_API_STATUS
  const [adminPin, setAdminPin] = useState<string>(() => sessionStorage.getItem(PIN_STORAGE_KEY) || '')
  const [pinInput, setPinInput] = useState<string>(() => sessionStorage.getItem(PIN_STORAGE_KEY) || '')
  const [adminAuthorized, setAdminAuthorized] = useState<boolean>(isLocalAdmin)
  const [colabApi, setColabApi] = useState<ColabApiStatus>(initialColabApi)

  const [syncingColab, setSyncingColab] = useState(false)
  const [savingPolicy, setSavingPolicy] = useState(false)
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [bootLogModal, setBootLogModal] = useState<{ runtimeName: string; text: string } | null>(null)

  // Editable policy fields
  const [autoBoot, setAutoBoot] = useState<boolean>(Boolean(initialColabApi.auto_boot_enabled))
  const [idleMinutes, setIdleMinutes] = useState<number>(initialColabApi.idle_shutdown_minutes ?? 15)
  const [defaultAccel, setDefaultAccel] = useState<string>(initialColabApi.default_accelerator || 'L4')
  const [quant8Bit, setQuant8Bit] = useState<boolean>(Boolean(initialColabApi.quantize_8bit))

  // Developer multi-tenant isolated access links state
  const [accessLinks, setAccessLinks] = useState<AccessLinkItem[]>([])
  const [requireAccessLink, setRequireAccessLink] = useState<boolean>(false)
  const [newLinkLabel, setNewLinkLabel] = useState<string>('')
  const [newHistoryMode, setNewHistoryMode] = useState<'isolated' | 'include_legacy'>('isolated')
  const [newAllowedTasks, setNewAllowedTasks] = useState<TaskType[]>(['t2i', 'i2i', 't2v', 'i2v', 'chat'])
  const [newAllowedGpus, setNewAllowedGpus] = useState<string[]>([])
  const [newAllowedModels, setNewAllowedModels] = useState<string[]>([])
  const [newAllowAutoBoot, setNewAllowAutoBoot] = useState<boolean>(true)
  const [newAllowComputeTab, setNewAllowComputeTab] = useState<boolean>(true)
  const [newAllowDelete, setNewAllowDelete] = useState<boolean>(true)
  const [newAllowDownload, setNewAllowDownload] = useState<boolean>(true)
  const [newMaxJobs, setNewMaxJobs] = useState<number>(0)
  const [newExpireHours, setNewExpireHours] = useState<number>(0)
  const [creatingLink, setCreatingLink] = useState<boolean>(false)

  // Collapsible secondary sections
  const [showModalSection, setShowModalSection] = useState(false)
  const [showColabBackup, setShowColabBackup] = useState(false)
  const [connectInfo, setConnectInfo] = useState<ColabConnectInfo | null>(null)
  const [probingModal, setProbingModal] = useState(false)
  const [savingGpus, setSavingGpus] = useState(false)

  const fetchColabAdminState = useCallback(
    async (pin?: string) => {
      try {
        const res = await api.getColabApiStatus(pin || undefined)
        setAdminAuthorized(res.authorized)
        setColabApi(res.colab_api)
        setAutoBoot(res.colab_api.auto_boot_enabled)
        setIdleMinutes(res.colab_api.idle_shutdown_minutes)
        setDefaultAccel(res.colab_api.default_accelerator || 'L4')
        setQuant8Bit(res.colab_api.quantize_8bit)
        return res
      } catch {
        return null
      }
    },
    [],
  )

  const fetchAccessLinks = useCallback(async (pin?: string) => {
    try {
      const res = await api.listAccessLinks(pin || undefined)
      setAccessLinks(res.links || [])
      setRequireAccessLink(Boolean(res.require_access_link))
    } catch {
      // ignore if locked
    }
  }, [])

  useEffect(() => {
    fetchColabAdminState(adminPin || undefined)
  }, [fetchColabAdminState, adminPin])

  useEffect(() => {
    if (adminAuthorized) {
      fetchAccessLinks(adminPin || undefined)
    }
  }, [adminAuthorized, adminPin, fetchAccessLinks])

  useEffect(() => {
    const hasBooting = (colabApi.booting?.length || 0) > 0 || (colabApi.active_runtimes?.length || 0) > 0
    if (!adminAuthorized) return
    const timer = window.setInterval(() => {
      fetchColabAdminState(adminPin || undefined)
    }, hasBooting ? 3000 : 10000)
    return () => window.clearInterval(timer)
  }, [adminAuthorized, adminPin, colabApi.booting?.length, colabApi.active_runtimes?.length, fetchColabAdminState])

  useEffect(() => {
    if (showColabBackup) {
      api.getColabConnect(adminPin || undefined).then(setConnectInfo).catch(() => {})
    }
  }, [showColabBackup, adminPin])

  const handleUnlockPin = async () => {
    const cleaned = pinInput.trim().toUpperCase()
    if (!cleaned) {
      onToast('请输入 6 位开发者 PIN 码', 'error')
      return
    }
    const res = await fetchColabAdminState(cleaned)
    if (res?.authorized) {
      sessionStorage.setItem(PIN_STORAGE_KEY, cleaned)
      setAdminPin(cleaned)
      onToast('开发者运维权限已解锁', 'success')
    } else {
      onToast('PIN 码不正确，请双击本机「查看香港后台PIN与Token.cmd」核对', 'error')
    }
  }

  const handleSyncColabApi = async () => {
    setSyncingColab(true)
    try {
      const res = await api.syncColabApi(adminPin || undefined)
      setColabApi(res.colab_api)
      await onRefresh()
      if (res.colab_api.last_error) {
        onToast(res.colab_api.last_error, 'error')
      } else {
        onToast(
          `同步成功：检测到 ${res.colab_api.eligible_specs.length} 种可用显卡，${res.colab_api.active_runtime_count} 个运行中实例`,
          'success',
        )
      }
    } catch (err: any) {
      onToast(err?.message || '同步 Colab API 状态失败', 'error')
    } finally {
      setSyncingColab(false)
    }
  }

  const handleToggleColabAccel = async (acc: string) => {
    setBusyAction(`toggle:${acc}`)
    try {
      const set = new Set(colabApi.enabled_accelerators)
      if (set.has(acc)) set.delete(acc)
      else set.add(acc)
      const res = await api.updateColabApiConfig({ enabled_accelerators: Array.from(set) }, adminPin || undefined)
      setColabApi(res.colab_api)
      await onRefresh()
      onToast(`已更新客户端可唤醒显卡：${Array.from(set).join(', ') || '全部关闭'}`, 'success')
    } catch (err: any) {
      onToast(err?.message || '保存失败', 'error')
    } finally {
      setBusyAction(null)
    }
  }

  const handleSavePolicy = async () => {
    setSavingPolicy(true)
    try {
      const res = await api.updateColabApiConfig(
        {
          auto_boot_enabled: autoBoot,
          idle_shutdown_minutes: Math.max(0, Math.min(240, Number(idleMinutes) || 0)),
          default_accelerator: defaultAccel,
          quantize_8bit: quant8Bit,
        },
        adminPin || undefined,
      )
      setColabApi(res.colab_api)
      await onRefresh()
      onToast('已保存自动开机与空闲关机策略', 'success')
    } catch (err: any) {
      onToast(err?.message || '保存策略失败', 'error')
    } finally {
      setSavingPolicy(false)
    }
  }

  const handleStartColabRuntime = async (acc: string) => {
    const key = `start:${acc}`
    setBusyAction(key)
    try {
      const res = await api.startColabApiRuntime(acc, null, adminPin || undefined)
      setColabApi(res.colab_api)
      onToast(`已通过官方 API 下发 ${acc} 无头开机指令（约需 1–3 分钟自动上线）`, 'success')
    } catch (err: any) {
      onToast(err?.message || `启动 ${acc} 失败`, 'error')
    } finally {
      setBusyAction(null)
    }
  }

  const handleStopColabRuntime = async (runtimeName: string) => {
    if (!window.confirm(`确认立即关机并销毁 Colab 实例 ${runtimeName}？关机后立即停止消耗计算单元。`)) return
    const key = `stop:${runtimeName}`
    setBusyAction(key)
    try {
      const res = await api.stopColabApiRuntime(runtimeName, adminPin || undefined)
      setColabApi(res.colab_api)
      await onRefresh()
      onToast(`已关机释放实例：${runtimeName}`, 'success')
    } catch (err: any) {
      onToast(err?.message || '关机失败', 'error')
    } finally {
      setBusyAction(null)
    }
  }

  const handleViewRuntimeLog = async (runtimeName: string) => {
    setBusyAction(`log:${runtimeName}`)
    try {
      const res = await api.getColabApiLog(runtimeName, adminPin || undefined)
      setBootLogModal({ runtimeName, text: res.log || '(暂无日志输出)' })
    } catch (err: any) {
      onToast(err?.message || '获取日志失败', 'error')
    } finally {
      setBusyAction(null)
    }
  }

  // Multi-tenant isolated link handlers
  const handleToggleGlobalPrivate = async () => {
    setBusyAction('policy:require_link')
    try {
      const next = !requireAccessLink
      await api.updateAccessPolicy(next, adminPin || undefined)
      setRequireAccessLink(next)
      onToast(
        next ? '已开启全站邀请制：未持专属链接的用户无法进入首页 /' : '已关闭全站邀请制：默认首页可公开进入',
        'success',
      )
    } catch (err: any) {
      onToast(err?.message || '更新访问策略失败', 'error')
    } finally {
      setBusyAction(null)
    }
  }

  const toggleArrItem = <T,>(arr: T[], item: T, setter: (v: T[]) => void) => {
    setter(arr.includes(item) ? arr.filter((x) => x !== item) : [...arr, item])
  }

  const handleCreateAccessLink = async () => {
    if (!newLinkLabel.trim()) {
      onToast('请填写客户/链接备注名称（例如：客户A-小红书）', 'error')
      return
    }
    if (newAllowedTasks.length === 0) {
      onToast('请至少勾选一种允许的创作模式', 'error')
      return
    }
    setCreatingLink(true)
    try {
      const res = await api.createAccessLink(
        {
          label: newLinkLabel.trim(),
          history_mode: newHistoryMode,
          permissions: {
            allowed_tasks: newAllowedTasks,
            allowed_models: newAllowedModels,
            allowed_gpus: newAllowedGpus,
            allow_auto_boot: newAllowAutoBoot,
            allow_compute_tab: newAllowComputeTab,
            allow_delete_assets: newAllowDelete,
            allow_download: newAllowDownload,
            max_jobs: Math.max(0, Number(newMaxJobs) || 0),
          },
          expires_in_hours: newExpireHours > 0 ? newExpireHours : null,
        },
        adminPin || undefined,
      )
      setAccessLinks((prev) => [res.link, ...prev])
      setNewLinkLabel('')
      const copied = await copyTextToClipboard(res.link.share_url)
      onToast(
        copied
          ? `专属隔离链接已生成并复制到剪贴板：${res.link.label}`
          : `专属隔离链接已生成（请点击下方「复制链接」或直接点击网址）：${res.link.label}`,
        'success',
      )
    } catch (err: any) {
      onToast(err?.message || '生成链接失败', 'error')
    } finally {
      setCreatingLink(false)
    }
  }

  const handleToggleLinkActive = async (lnk: AccessLinkItem) => {
    setBusyAction(`lnk:toggle:${lnk.link_id}`)
    try {
      const res = await api.updateAccessLink(lnk.link_id, { is_active: !lnk.is_active }, adminPin || undefined)
      setAccessLinks((prev) => prev.map((x) => (x.link_id === lnk.link_id ? { ...x, ...res.link } : x)))
      onToast(res.link.is_active ? `已恢复链接：${lnk.label}` : `已停用链接：${lnk.label}`, 'info')
    } catch (err: any) {
      onToast(err?.message || '操作失败', 'error')
    } finally {
      setBusyAction(null)
    }
  }

  const handlePurgeLinkData = async (lnk: AccessLinkItem) => {
    if (!window.confirm(`确认清空「${lnk.label}」隔离空间内的全部生图记录和输出文件？此操作不可恢复。`)) return
    setBusyAction(`lnk:purge:${lnk.link_id}`)
    try {
      const res = await api.purgeAccessLinkData(lnk.link_id, adminPin || undefined)
      await fetchAccessLinks(adminPin || undefined)
      onToast(`已清空「${lnk.label}」隔离空间（删除 ${res.deleted_files} 个文件）`, 'success')
    } catch (err: any) {
      onToast(err?.message || '清空失败', 'error')
    } finally {
      setBusyAction(null)
    }
  }

  const handleDeleteLink = async (lnk: AccessLinkItem) => {
    const purge = window.confirm(
      `确认删除专属链接「${lnk.label}」？\n点「确定」删除链接并保留/或清理其空间（如需同步清空作品请先点清空按钮）。`,
    )
    if (!purge) return
    setBusyAction(`lnk:del:${lnk.link_id}`)
    try {
      await api.deleteAccessLink(lnk.link_id, false, adminPin || undefined)
      setAccessLinks((prev) => prev.filter((x) => x.link_id !== lnk.link_id))
      onToast(`已删除链接：${lnk.label}`, 'info')
    } catch (err: any) {
      onToast(err?.message || '删除失败', 'error')
    } finally {
      setBusyAction(null)
    }
  }

  // Modal backup handlers
  const handleProbeModal = async () => {
    setProbingModal(true)
    try {
      const { modal } = await api.probeModal()
      await onRefresh()
      if (modal.deployed) {
        onToast(`Modal 已连接：云盘就绪 ${modal.volume_models.length} 套模型`, 'success')
      } else {
        onToast(modal.last_error || '未检测到已部署的 Modal 应用', 'error')
      }
    } catch (err: any) {
      onToast(err?.message || '探测 Modal 失败', 'error')
    } finally {
      setProbingModal(false)
    }
  }

  const handleToggleModalGpu = async (gpuId: string) => {
    setSavingGpus(true)
    try {
      const current = new Set(modalStatus.enabled_gpus)
      if (current.has(gpuId)) current.delete(gpuId)
      else current.add(gpuId)
      await api.updateModalConfig(Array.from(current))
      await onRefresh()
      onToast('已更新 Modal 显卡列表', 'success')
    } catch (err: any) {
      onToast(err?.message || '保存显卡配置失败', 'error')
    } finally {
      setSavingGpus(false)
    }
  }

  const handleModalDownload = async (model: ModelSpec) => {
    if (!window.confirm(`确认在 Modal CPU 节点拉取「${model.name}」(~${model.est_disk_gb} GB)？`)) return
    setBusyAction(`modal:dl:${model.id}`)
    try {
      await api.downloadModelToModal(model.id)
      onToast(`已启动 Modal CPU 拉取任务：${model.short_name}`, 'success')
      await onRefresh()
    } catch (err: any) {
      onToast(err?.message || '拉取启动失败', 'error')
    } finally {
      setBusyAction(null)
    }
  }

  const copyText = (text: string, label: string) => {
    void copyTextToClipboard(text).then((ok) => {
      if (ok) {
        onToast(`已复制${label}`, 'success')
      } else {
        onToast('浏览器限制自动复制，请直接手动选中复制', 'error')
      }
    })
  }

  const studioCount = galleryItems.filter((a) => a.source === 'studio').length
  const liveRealWorkers = workers.filter((w) => w.status !== 'offline' && w.provider !== 'colab_auto' && w.provider !== 'modal')
  const tierLabel =
    colabApi.subscription_tier === 'SUBSCRIPTION_TIER_PRO_PLUS'
      ? 'Colab Pro+'
      : colabApi.subscription_tier === 'SUBSCRIPTION_TIER_PRO'
        ? 'Colab Pro'
        : colabApi.subscription_tier === 'SUBSCRIPTION_TIER_FREE'
          ? 'Colab Free'
          : ''

  return (
    <div className="min-h-screen flex flex-col">
      {/* Admin Header */}
      <header className="sticky top-0 z-30 border-b border-amber-500/20 bg-[#090c14]/90 backdrop-blur-xl">
        <div className="max-w-[1440px] mx-auto px-4 sm:px-6 h-16 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-amber-500 to-rose-500 flex items-center justify-center shadow-lg shadow-amber-500/20">
              <Shield className="h-5 w-5 text-white" />
            </div>
            <div>
              <div className="text-sm font-bold text-white flex items-center gap-2">
                PRISM ADMIN · 开发者运维后台
                <span className="text-[10px] px-2 py-0.5 rounded-md bg-amber-500/20 text-amber-300 border border-amber-500/30">
                  仅内部管理 · 客户端不可见
                </span>
              </div>
              <div className="text-[11px] text-slate-400">
                Google Colab 官方 API 自动开关机 · 空闲自动停机省单元 · 实时算力监控
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            {storage.mounted && storage.free_gb !== null && (
              <div className="px-3 py-1.5 rounded-xl bg-white/[0.04] border border-white/10 text-xs text-slate-300 flex items-center gap-1.5 tabular-nums whitespace-nowrap">
                <HardDrive className="h-3.5 w-3.5 text-sky-400" />
                本地云盘剩 <span className="text-sky-300 font-semibold">{storage.free_gb} GB</span>
              </div>
            )}
            <a
              href="/"
              className="px-3 py-1.5 rounded-xl bg-white/10 hover:bg-white/15 text-xs font-medium text-white flex items-center gap-1.5 whitespace-nowrap"
            >
              <ArrowLeft className="h-3.5 w-3.5" /> 打开客户端工作站
            </a>
          </div>
        </div>
      </header>

      <main className="flex-1 max-w-[1440px] w-full mx-auto px-4 sm:px-6 py-6 space-y-6">
        {/* PIN Gate on Public IP */}
        {!adminAuthorized && (
          <section className="studio-glass rounded-2xl p-5 border border-amber-500/35 flex flex-wrap items-center justify-between gap-4">
            <div className="flex items-center gap-3">
              <KeyRound className="h-5 w-5 text-amber-400 shrink-0" />
              <div>
                <div className="text-sm font-semibold text-white">公网运维保护：请先输入 6 位开发者 PIN 解锁开关机权限</div>
                <div className="text-xs text-slate-400 mt-0.5">
                  防止公网访客误点启动 GPU 消耗算力单元；可双击本机「查看香港后台PIN与Token.cmd」查看 PIN。
                </div>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <input
                type="password"
                value={pinInput}
                onChange={(e) => setPinInput(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && handleUnlockPin()}
                placeholder="输入 6 位 PIN"
                className="bg-black/60 border border-white/15 rounded-xl px-3 py-2 text-xs text-white w-40 tracking-widest uppercase"
              />
              <button
                type="button"
                onClick={handleUnlockPin}
                className="px-4 py-2 rounded-xl bg-amber-500 hover:bg-amber-400 text-slate-950 font-semibold text-xs cursor-pointer"
              >
                解锁控制台
              </button>
            </div>
          </section>
        )}

        {/* 1. PRIMARY: Google Colab Official API Auto-Compute Center */}
        <section className="studio-glass rounded-2xl p-5 border border-indigo-400/30 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <Zap className="h-5 w-5 text-indigo-400" />
              <div>
                <div className="text-sm font-semibold text-white flex flex-wrap items-center gap-2">
                  Google Colab 官方 API 自动算力中心
                  <span
                    className={`text-[10px] px-2 py-0.5 rounded-full font-medium border ${
                      colabApi.configured
                        ? 'bg-emerald-500/20 text-emerald-300 border-emerald-400/40'
                        : 'bg-amber-500/20 text-amber-300 border-amber-400/40'
                    }`}
                  >
                    {colabApi.configured
                      ? `● 已授权${tierLabel ? ` · ${tierLabel}` : ''}`
                      : '待授权 · 运行一键授权脚本'}
                  </span>
                  {adminAuthorized && colabApi.account_email && (
                    <span className="text-[11px] text-slate-400">{colabApi.account_email}</span>
                  )}
                </div>
                <p className="text-xs text-slate-400 mt-0.5">
                  直接调用 Google 官方 <code className="text-slate-300">colaboratory.googleapis.com/v1beta</code>，免浏览器自动开 L4 / A100、自动部署 8-bit Worker、空闲自动关机停扣计算单元。
                </p>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={!adminAuthorized || syncingColab}
                onClick={handleSyncColabApi}
                className="px-3.5 py-2 rounded-xl bg-indigo-500/20 hover:bg-indigo-500/30 disabled:opacity-40 border border-indigo-400/35 text-xs font-medium text-indigo-200 flex items-center gap-1.5 cursor-pointer"
              >
                {syncingColab ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                刷新显卡与实例状态
              </button>
              <button
                type="button"
                onClick={() => onRescanGallery()}
                className="px-3 py-2 rounded-xl bg-white/5 hover:bg-white/10 text-xs text-slate-300 border border-white/10 flex items-center gap-1.5 cursor-pointer"
              >
                <FolderSync className="h-3.5 w-3.5" /> 同步作品 ({studioCount})
              </button>
            </div>
          </div>

          {colabApi.last_error && (
            <div className="rounded-xl bg-rose-500/10 border border-rose-500/30 px-3.5 py-2.5 text-xs text-rose-200">
              API 状态提示：{colabApi.last_error}
            </div>
          )}

          {!colabApi.configured ? (
            <div className="rounded-xl bg-[#0c111d] border border-dashed border-indigo-400/35 p-5 space-y-2">
              <div className="text-sm font-medium text-white">首次使用需 30 秒完成一次 Google OAuth 授权</div>
              <ol className="text-xs text-slate-300 list-decimal list-inside space-y-1 leading-relaxed">
                <li>
                  在 GCP 控制台「凭据」中下载你已创建的桌面客户端 <code className="text-indigo-300">Prism Studio Colab API</code> 的 JSON 文件到本机「下载」文件夹。
                </li>
                <li>
                  在本机项目目录双击 <code className="text-emerald-300">一键授权Colab_API.cmd</code>，浏览器完成一次点击同意，脚本会自动把刷新凭证加密上传到香港服务器（不存入 Google 云盘）。
                </li>
                <li>授权完成后点击右上角「刷新显卡与实例状态」，这里会自动列出全部可用 GPU 并启用一键/自动开关机。</li>
              </ol>
            </div>
          ) : (
            <>
              {/* Booting Progress Banners + Persisted Failures */}
              {(colabApi.booting?.length || 0) > 0 && (
                <div className="space-y-2">
                  {colabApi.booting.map((b) => (
                    <div
                      key={b.accelerator}
                      className="rounded-xl bg-sky-500/10 border border-sky-400/35 px-4 py-3 space-y-2"
                    >
                      <div className="flex items-center justify-between gap-3">
                        <div className="flex items-center gap-2.5 text-xs text-sky-100">
                          <Loader2 className="h-4 w-4 animate-spin text-sky-400 shrink-0" />
                          <span>
                            <strong>{b.accelerator}</strong>：{b.stage}
                          </span>
                        </div>
                        <span className="text-xs font-semibold text-sky-300 tabular-nums">{b.progress}%</span>
                      </div>
                      <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
                        <div
                          className="h-full bg-gradient-to-r from-indigo-500 via-sky-400 to-emerald-400 transition-all duration-300"
                          style={{ width: `${Math.max(8, b.progress)}%` }}
                        />
                      </div>
                      {b.log_tail && (
                        <div className="text-[11px] text-slate-400 font-mono truncate">远端日志：{b.log_tail}</div>
                      )}
                    </div>
                  ))}
                </div>
              )}

              {colabApi.boot_status &&
                Object.entries(colabApi.boot_status)
                  .filter(([acc, st]) => st?.state === 'failed' && st?.error && !colabApi.booting.some((b) => b.accelerator === acc))
                  .map(([acc, st]) => (
                    <div
                      key={`fail-${acc}`}
                      className="rounded-xl bg-rose-500/10 border border-rose-500/35 px-4 py-3 flex items-start gap-2.5 text-xs text-rose-200"
                    >
                      <AlertTriangle className="h-4 w-4 text-rose-400 shrink-0 mt-0.5" />
                      <div>
                        <strong>{acc} 上次开机失败：</strong>
                        {st.error}
                      </div>
                    </div>
                  ))}

              {/* Eligible GPU Specs: One-click Start & Client Exposure */}
              <div className="space-y-2.5">
                <div className="text-xs font-medium text-slate-300 flex items-center justify-between">
                  <span>账号真实可用显卡（点击卡片切换是否对客户端开放自动唤醒，点「立即开机」可手动预热）：</span>
                  {colabApi.drive_models.length > 0 && (
                    <span className="text-[11px] text-emerald-300">
                      云盘已缓存高速权重：{colabApi.drive_models.join(', ')}
                    </span>
                  )}
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                  {colabApi.eligible_specs.map((gpu) => {
                    const exposed = colabApi.enabled_accelerators.includes(gpu.accelerator)
                    const isBooting = colabApi.booting.some((b) => b.accelerator === gpu.accelerator)
                    const isStarting = busyAction === `start:${gpu.accelerator}`
                    return (
                      <div
                        key={gpu.accelerator}
                        className={`rounded-xl p-3.5 border flex flex-col justify-between gap-3 transition ${
                          exposed
                            ? 'bg-indigo-500/10 border-indigo-400/50'
                            : 'bg-[#0b0f18] border-white/[0.08]'
                        }`}
                      >
                        <div className="space-y-1">
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-xs font-semibold text-white flex items-center gap-1.5">
                              <Cpu className={`h-3.5 w-3.5 ${exposed ? 'text-indigo-400' : 'text-slate-500'}`} />
                              {gpu.gpu_name}
                            </span>
                            <button
                              type="button"
                              disabled={!adminAuthorized || busyAction === `toggle:${gpu.accelerator}`}
                              onClick={() => handleToggleColabAccel(gpu.accelerator)}
                              className={`text-[10px] px-2 py-0.5 rounded-full cursor-pointer border ${
                                exposed
                                  ? 'bg-emerald-500/20 text-emerald-200 border-emerald-400/40'
                                  : 'bg-white/5 text-slate-400 border-white/10 hover:text-white'
                              }`}
                            >
                              {exposed ? '客户端可见' : '仅内部'}
                            </button>
                          </div>
                          <div className="text-[11px] text-slate-400 tabular-nums">
                            约 {gpu.est_cu_hr} 计算单元/小时 · {gpu.key.shape === 'SHAPE_HIGHMEM' ? '高 RAM' : '标准 RAM'}
                          </div>
                          <div className="text-[10px] text-slate-500">{gpu.tier_label}</div>
                        </div>

                        <button
                          type="button"
                          disabled={!adminAuthorized || isBooting || isStarting}
                          onClick={() => handleStartColabRuntime(gpu.accelerator)}
                          className="w-full py-1.5 rounded-lg bg-indigo-500/25 hover:bg-indigo-500/40 disabled:opacity-45 text-xs font-medium text-indigo-100 border border-indigo-400/30 flex items-center justify-center gap-1.5 cursor-pointer"
                        >
                          {isBooting || isStarting ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Play className="h-3.5 w-3.5" />
                          )}
                          {isBooting ? '正在开机...' : `立即开机 ${gpu.accelerator}`}
                        </button>
                      </div>
                    )
                  })}
                </div>
              </div>

              {/* Active Colab API Runtimes */}
              {adminAuthorized && (
                <div className="space-y-2.5 pt-2 border-t border-white/[0.07]">
                  <div className="text-xs font-medium text-slate-300">
                    当前运行中的 Colab API 显卡实例（{colabApi.active_runtimes?.length || 0} 台开机中）：
                  </div>
                  {(colabApi.active_runtimes?.length || 0) === 0 ? (
                    <div className="rounded-xl bg-black/25 border border-white/[0.06] px-4 py-3 text-xs text-slate-400">
                      当前 0 台运行中实例（零计算单元消耗）。客户提交任务或你点击上方「立即开机」时会自动分配。
                    </div>
                  ) : (
                    <div className="space-y-2">
                      {colabApi.active_runtimes!.map((rt) => (
                        <div
                          key={rt.name}
                          className="rounded-xl bg-emerald-500/[0.06] border border-emerald-500/30 px-4 py-3 flex flex-wrap items-center justify-between gap-3"
                        >
                          <div className="space-y-0.5">
                            <div className="text-xs font-semibold text-white flex items-center gap-2">
                              <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
                              {rt.accelerator} ({rt.shape === 'SHAPE_HIGHMEM' ? '高 RAM' : '标准'})
                              <span className="text-[11px] font-mono text-slate-400">{rt.runtime_id}</span>
                            </div>
                            <div className="text-[11px] text-slate-400">
                              状态：{rt.boot_message || rt.boot_state || '运行中'}
                              {typeof rt.idle_minutes === 'number' && ` · 已空闲 ${rt.idle_minutes} 分钟`}
                            </div>
                          </div>
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              disabled={busyAction === `log:${rt.name}`}
                              onClick={() => handleViewRuntimeLog(rt.name)}
                              className="px-2.5 py-1.5 rounded-lg bg-white/5 hover:bg-white/10 text-xs text-slate-200 border border-white/10 flex items-center gap-1 cursor-pointer"
                            >
                              <FileText className="h-3.5 w-3.5" /> 启动日志
                            </button>
                            <button
                              type="button"
                              disabled={busyAction === `stop:${rt.name}`}
                              onClick={() => handleStopColabRuntime(rt.name)}
                              className="px-3 py-1.5 rounded-lg bg-rose-500/20 hover:bg-rose-500/35 text-xs font-medium text-rose-200 border border-rose-400/35 flex items-center gap-1 cursor-pointer"
                            >
                              {busyAction === `stop:${rt.name}` ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <PowerOff className="h-3.5 w-3.5" />
                              )}
                              立即关机停扣费
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Cost-Saving Automation Policy */}
              {adminAuthorized && (
                <div className="rounded-xl bg-[#0b101b] border border-white/[0.08] p-4 flex flex-wrap items-center justify-between gap-4">
                  <div className="flex flex-wrap items-center gap-5 text-xs text-slate-200">
                    <label className="flex items-center gap-2 cursor-pointer select-none">
                      <input
                        type="checkbox"
                        checked={autoBoot}
                        onChange={(e) => setAutoBoot(e.target.checked)}
                        className="accent-indigo-500"
                      />
                      允许客户端提交任务自动开机
                    </label>

                    <label className="flex items-center gap-2 cursor-pointer select-none">
                      <input
                        type="checkbox"
                        checked={quant8Bit}
                        onChange={(e) => setQuant8Bit(e.target.checked)}
                        className="accent-indigo-500"
                      />
                      默认 8-bit 量化（L4 24GB 整卡跑 Qwen 2.1）
                    </label>

                    <label className="flex items-center gap-2">
                      <span className="text-slate-400">空闲自动关机：</span>
                      <input
                        type="number"
                        min={0}
                        max={240}
                        value={idleMinutes}
                        onChange={(e) => setIdleMinutes(Number(e.target.value))}
                        className="w-16 bg-black/50 border border-white/15 rounded-lg px-2 py-1 text-xs text-white text-center tabular-nums"
                      />
                      <span className="text-slate-400">分钟（0=不关）</span>
                    </label>

                    <label className="flex items-center gap-2">
                      <span className="text-slate-400">默认首选卡：</span>
                      <select
                        value={defaultAccel}
                        onChange={(e) => setDefaultAccel(e.target.value)}
                        className="bg-black/50 border border-white/15 rounded-lg px-2 py-1 text-xs text-white"
                      >
                        {(colabApi.eligible_specs.length > 0
                          ? colabApi.eligible_specs.map((g) => g.accelerator)
                          : ['L4', 'A100', 'T4']
                        ).map((a) => (
                          <option key={a} value={a}>
                            {a}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>

                  <button
                    type="button"
                    disabled={savingPolicy}
                    onClick={handleSavePolicy}
                    className="px-4 py-2 rounded-xl bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-400/40 text-xs font-medium text-emerald-200 flex items-center gap-1.5 cursor-pointer"
                  >
                    {savingPolicy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                    保存策略
                  </button>
                </div>
              )}
            </>
          )}
        </section>

        {/* 2. DEVELOPER MULTI-TENANT ISOLATED ACCESS LINKS */}
        {adminAuthorized && (
          <section className="studio-glass rounded-2xl p-5 border border-violet-400/30 space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <Users className="h-5 w-5 text-violet-400" />
                <div>
                  <div className="text-sm font-semibold text-white flex items-center gap-2">
                    开发者专属隔离链接 · 客户权限与记录隔离中心
                    <span
                      className={`text-[10px] px-2 py-0.5 rounded-full border font-medium ${
                        requireAccessLink
                          ? 'bg-violet-500/20 text-violet-200 border-violet-400/40'
                          : 'bg-white/5 text-slate-300 border-white/10'
                      }`}
                    >
                      {requireAccessLink ? '🔒 全站邀请制（仅专属链接可进）' : '🌐 默认首页公开 + 专属链接隔离并行'}
                    </span>
                  </div>
                  <p className="text-xs text-slate-400 mt-0.5">
                    为每个客户/团队生成独立链接（<code className="text-slate-300">/?access=...</code>），细粒度控制可用显卡、创作模式、自动开机、配额次数，以及是否可见此前历史记录，实现严格用户数据隔离。
                  </p>
                </div>
              </div>

              <button
                type="button"
                disabled={busyAction === 'policy:require_link'}
                onClick={handleToggleGlobalPrivate}
                className={`px-3.5 py-2 rounded-xl border text-xs font-medium flex items-center gap-1.5 cursor-pointer ${
                  requireAccessLink
                    ? 'bg-violet-500/25 hover:bg-violet-500/35 border-violet-400/45 text-violet-100'
                    : 'bg-white/5 hover:bg-white/10 border-white/15 text-slate-200'
                }`}
              >
                <Lock className="h-3.5 w-3.5" />
                {requireAccessLink ? '关闭全站邀请门禁' : '开启全站邀请门禁（禁止无链接访问）'}
              </button>
            </div>

            {/* New Link Builder */}
            <div className="rounded-xl bg-[#0b0f19] border border-white/[0.08] p-4 space-y-4">
              <div className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                <Link2 className="h-4 w-4 text-violet-400" /> 生成新的专属隔离链接
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">客户 / 链接备注名（必填）</label>
                  <input
                    type="text"
                    value={newLinkLabel}
                    onChange={(e) => setNewLinkLabel(e.target.value)}
                    placeholder="例如：小红书客户-A / 朋友试用"
                    className="w-full bg-black/50 border border-white/15 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-violet-400"
                  />
                </div>

                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">历史记录与数据隔离策略</label>
                  <select
                    value={newHistoryMode}
                    onChange={(e) => setNewHistoryMode(e.target.value as 'isolated' | 'include_legacy')}
                    className="w-full bg-black/50 border border-white/15 rounded-xl px-3 py-2 text-xs text-white"
                  >
                    <option value="isolated">全新隔离空白空间（推荐 · 看不到任何历史记录）</option>
                    <option value="include_legacy">可见默认主空间此前记录（共享主空间历史）</option>
                  </select>
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="block text-[11px] text-slate-400 mb-1">生成次数上限（0=不限）</label>
                    <input
                      type="number"
                      min={0}
                      max={10000}
                      value={newMaxJobs}
                      onChange={(e) => setNewMaxJobs(Number(e.target.value))}
                      className="w-full bg-black/50 border border-white/15 rounded-xl px-3 py-2 text-xs text-white tabular-nums"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] text-slate-400 mb-1">有效期</label>
                    <select
                      value={newExpireHours}
                      onChange={(e) => setNewExpireHours(Number(e.target.value))}
                      className="w-full bg-black/50 border border-white/15 rounded-xl px-2.5 py-2 text-xs text-white"
                    >
                      <option value={0}>永久有效</option>
                      <option value={24}>24 小时</option>
                      <option value={72}>3 天</option>
                      <option value={168}>7 天</option>
                      <option value={720}>30 天</option>
                    </select>
                  </div>
                </div>
              </div>

              {/* Tasks & GPUs Permissions */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
                <div className="space-y-1.5">
                  <div className="text-[11px] text-slate-400">允许使用的创作模式：</div>
                  <div className="flex flex-wrap gap-2">
                    {([
                      { id: 't2i' as const, label: '文生图 T2I' },
                      { id: 'i2i' as const, label: '图生图 I2I' },
                      { id: 't2v' as const, label: '文生视频 T2V' },
                      { id: 'i2v' as const, label: '图生视频 I2V' },
                      { id: 'chat' as const, label: 'AI 对话 CHAT' },
                    ]).map((t) => {
                      const on = newAllowedTasks.includes(t.id)
                      return (
                        <button
                          key={t.id}
                          type="button"
                          onClick={() => toggleArrItem(newAllowedTasks, t.id, setNewAllowedTasks)}
                          className={`px-2.5 py-1 rounded-lg border text-[11px] cursor-pointer ${
                            on
                              ? 'bg-violet-500/25 border-violet-400/50 text-violet-100'
                              : 'bg-white/5 border-white/10 text-slate-400'
                          }`}
                        >
                          {on ? '✓ ' : ''}
                          {t.label}
                        </button>
                      )
                    })}
                  </div>
                </div>

                <div className="space-y-1.5">
                  <div className="text-[11px] text-slate-400">限制可用显卡（不勾选 = 全部已开放显卡，如仅勾 L4 可控预算）：</div>
                  <div className="flex flex-wrap gap-2">
                    {['L4', 'A100', 'G4', 'T4'].map((g) => {
                      const on = newAllowedGpus.includes(g)
                      return (
                        <button
                          key={g}
                          type="button"
                          onClick={() => toggleArrItem(newAllowedGpus, g, setNewAllowedGpus)}
                          className={`px-2.5 py-1 rounded-lg border text-[11px] cursor-pointer ${
                            on
                              ? 'bg-sky-500/25 border-sky-400/50 text-sky-100'
                              : 'bg-white/5 border-white/10 text-slate-400'
                          }`}
                        >
                          {on ? '✓ 仅限 ' : ''}
                          {g}
                        </button>
                      )
                    })}
                  </div>
                </div>
              </div>

              {/* Models & Toggles */}
              <div className="space-y-2 text-xs">
                <div className="text-[11px] text-slate-400">限制可用模型（不勾选 = 全部模型）：</div>
                <div className="flex flex-wrap gap-1.5">
                  {models.map((m) => {
                    const on = newAllowedModels.includes(m.id)
                    return (
                      <button
                        key={m.id}
                        type="button"
                        onClick={() => toggleArrItem(newAllowedModels, m.id, setNewAllowedModels)}
                        className={`px-2 py-1 rounded-lg border text-[11px] cursor-pointer ${
                          on
                            ? 'bg-indigo-500/25 border-indigo-400/50 text-indigo-100'
                            : 'bg-white/5 border-white/10 text-slate-400'
                        }`}
                      >
                        {on ? '✓ ' : ''}
                        {m.short_name}
                      </button>
                    )
                  })}
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-4 pt-2 border-t border-white/[0.06]">
                <div className="flex flex-wrap items-center gap-4 text-xs text-slate-300">
                  <label className="flex items-center gap-1.5 cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={newAllowAutoBoot}
                      onChange={(e) => setNewAllowAutoBoot(e.target.checked)}
                      className="accent-violet-500"
                    />
                    允许按需自动开机
                  </label>
                  <label className="flex items-center gap-1.5 cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={newAllowComputeTab}
                      onChange={(e) => setNewAllowComputeTab(e.target.checked)}
                      className="accent-violet-500"
                    />
                    允许看「显卡与模型」页
                  </label>
                  <label className="flex items-center gap-1.5 cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={newAllowDownload}
                      onChange={(e) => setNewAllowDownload(e.target.checked)}
                      className="accent-violet-500"
                    />
                    允许下载成品
                  </label>
                  <label className="flex items-center gap-1.5 cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={newAllowDelete}
                      onChange={(e) => setNewAllowDelete(e.target.checked)}
                      className="accent-violet-500"
                    />
                    允许删除作品
                  </label>
                </div>

                <button
                  type="button"
                  disabled={creatingLink}
                  onClick={handleCreateAccessLink}
                  className="px-4 py-2 rounded-xl bg-gradient-to-r from-violet-500 to-indigo-500 hover:brightness-110 disabled:opacity-50 text-xs font-semibold text-white flex items-center gap-1.5 cursor-pointer"
                >
                  {creatingLink ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
                  生成并复制专属隔离链接
                </button>
              </div>
            </div>

            {/* Existing Access Links List */}
            <div className="space-y-2.5">
              <div className="text-xs font-medium text-slate-300">
                已生成的专属访问链接（{accessLinks.length} 条）：
              </div>
              {accessLinks.length === 0 ? (
                <div className="rounded-xl bg-black/25 border border-white/[0.06] px-4 py-4 text-xs text-slate-400">
                  暂无专属链接。在上方填写客户备注名并点击生成，发给客户即可实现完全隔离的独立创作空间。
                </div>
              ) : (
                <div className="space-y-2.5">
                  {accessLinks.map((lnk) => (
                    <div
                      key={lnk.link_id}
                      className={`rounded-xl p-3.5 border flex flex-col lg:flex-row lg:items-center justify-between gap-3 ${
                        lnk.is_active
                          ? 'bg-[#0c111e] border-white/[0.09]'
                          : 'bg-black/30 border-white/[0.05] opacity-65'
                      }`}
                    >
                      <div className="space-y-1 min-w-0">
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span className="font-semibold text-white">{lnk.label}</span>
                          <span
                            className={`text-[10px] px-2 py-0.5 rounded-full border ${
                              lnk.is_active
                                ? 'bg-emerald-500/15 text-emerald-300 border-emerald-400/35'
                                : 'bg-rose-500/15 text-rose-300 border-rose-400/35'
                            }`}
                          >
                            {lnk.is_active ? '启用中' : '已停用'}
                          </span>
                          <span
                            className={`text-[10px] px-2 py-0.5 rounded-full border ${
                              lnk.history_mode === 'isolated'
                                ? 'bg-violet-500/15 text-violet-200 border-violet-400/35'
                                : 'bg-amber-500/15 text-amber-200 border-amber-400/35'
                            }`}
                          >
                            {lnk.history_mode === 'isolated' ? '完全隔离新空间' : '可见默认空间历史'}
                          </span>
                          <span className="text-[11px] text-slate-400 tabular-nums">
                            已生成 {lnk.jobs_used}
                            {lnk.permissions.max_jobs > 0 ? ` / ${lnk.permissions.max_jobs} 次` : ' 次（不限）'} · 作品 {lnk.asset_count ?? 0} 件
                          </span>
                        </div>
                        <div className="text-[11px] text-slate-400 flex flex-wrap gap-x-3 gap-y-0.5">
                          <span>模式：{lnk.permissions.allowed_tasks.map((t) => t.toUpperCase()).join('/')}</span>
                          <span>显卡：{lnk.permissions.allowed_gpus.length > 0 ? lnk.permissions.allowed_gpus.join('/') : '不限'}</span>
                          <span>自动开机：{lnk.permissions.allow_auto_boot ? '允许' : '禁止'}</span>
                          <span>有效期：{lnk.expires_at ? lnk.expires_at.replace('T', ' ').slice(0, 16) + ' UTC' : '永久'}</span>
                        </div>
                        <a
                          href={lnk.share_url}
                          target="_blank"
                          rel="noreferrer"
                          className="block text-[11px] font-mono text-indigo-300/90 hover:text-indigo-200 hover:underline truncate"
                          title="点击直接在新标签页打开此隔离空间"
                        >
                          {lnk.share_url}
                        </a>
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                        <a
                          href={lnk.share_url}
                          target="_blank"
                          rel="noreferrer"
                          className="px-2.5 py-1.5 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/30 text-xs text-emerald-100 border border-emerald-400/35 flex items-center gap-1"
                        >
                          <ExternalLink className="h-3.5 w-3.5" /> 打开
                        </a>
                        <button
                          type="button"
                          onClick={() => copyText(lnk.share_url, `「${lnk.label}」专属链接`)}
                          className="px-2.5 py-1.5 rounded-lg bg-indigo-500/25 hover:bg-indigo-500/40 text-xs text-indigo-100 border border-indigo-400/35 flex items-center gap-1 cursor-pointer"
                        >
                          <Copy className="h-3.5 w-3.5" /> 复制链接
                        </button>
                        <button
                          type="button"
                          disabled={busyAction === `lnk:toggle:${lnk.link_id}`}
                          onClick={() => handleToggleLinkActive(lnk)}
                          className="px-2.5 py-1.5 rounded-lg bg-white/5 hover:bg-white/10 text-xs text-slate-200 border border-white/10 cursor-pointer"
                        >
                          {lnk.is_active ? '停用' : '恢复'}
                        </button>
                        <button
                          type="button"
                          disabled={busyAction === `lnk:purge:${lnk.link_id}`}
                          onClick={() => handlePurgeLinkData(lnk)}
                          className="px-2.5 py-1.5 rounded-lg bg-amber-500/15 hover:bg-amber-500/25 text-xs text-amber-200 border border-amber-400/30 flex items-center gap-1 cursor-pointer"
                          title="清空该客户隔离空间内的所有记录与作品"
                        >
                          <Eraser className="h-3.5 w-3.5" /> 清空记录
                        </button>
                        <button
                          type="button"
                          disabled={busyAction === `lnk:del:${lnk.link_id}`}
                          onClick={() => handleDeleteLink(lnk)}
                          className="p-1.5 rounded-lg bg-white/5 hover:bg-rose-500/25 text-slate-400 hover:text-rose-200 border border-white/10 cursor-pointer"
                          title="删除链接"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>
        )}

        {/* Live Registered Real GPU Workers */}
        {liveRealWorkers.length > 0 && (
          <section className="studio-glass rounded-2xl p-5 space-y-3">
            <h3 className="text-sm font-semibold text-white">当前在线的真实 GPU 节点（{liveRealWorkers.length}）</h3>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {liveRealWorkers.map((w) => (
                <div key={w.worker_id} className="rounded-xl bg-black/35 border border-white/[0.08] p-3.5 flex items-center justify-between text-xs">
                  <div>
                    <div className="font-semibold text-white">
                      {w.gpu_name} · <span className="text-slate-400 font-normal">{w.name}</span>
                    </div>
                    <div className="text-slate-400 mt-1">
                      显存：{(w.vram_used_mb / 1024).toFixed(1)} / {(w.vram_total_mb / 1024).toFixed(1)} GB · 模型：{w.loaded_model_id || '空闲'} · {w.status_message}
                    </div>
                  </div>
                  <span className="px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300 text-[10px]">{w.status}</span>
                </div>
              ))}
            </div>
          </section>
        )}

        {/* Operations Logs */}
        {commands.length > 0 && (
          <section className="studio-glass rounded-2xl p-5 space-y-3">
            <h3 className="text-sm font-semibold text-white">运维任务执行日志</h3>
            <div className="space-y-2">
              {commands.slice(0, 10).map((c) => (
                <div key={c.command_id} className="rounded-xl bg-black/35 border border-white/[0.06] px-3.5 py-2 flex items-center justify-between text-xs">
                  <div className="flex items-center gap-2">
                    <span
                      className={`px-2 py-0.5 rounded text-[10px] ${
                        c.status === 'completed'
                          ? 'bg-emerald-500/20 text-emerald-300'
                          : c.status === 'failed'
                            ? 'bg-rose-500/20 text-rose-300'
                            : 'bg-sky-500/20 text-sky-300'
                      }`}
                    >
                      {c.status}
                    </span>
                    <span className="font-medium text-slate-200">{c.action} {c.payload?.model_id || ''}</span>
                    <span className="text-slate-400">{c.message}</span>
                  </div>
                  <span className="text-slate-500 tabular-nums">{c.progress}%</span>
                </div>
              ))}
            </div>
          </section>
        )}

        {/* Collapsible Backup 1: Modal Serverless */}
        <section className="studio-glass rounded-2xl p-4 space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-xs font-semibold text-slate-300">
              <Cloud className="h-4 w-4 text-emerald-400" />
              备用算力 1：Modal Serverless GPU（待解风控绑卡后启用 · {driveAccount}）
            </div>
            <button
              type="button"
              onClick={() => setShowModalSection((v) => !v)}
              className="text-xs text-indigo-400 hover:text-indigo-300 cursor-pointer"
            >
              {showModalSection ? '收起' : '展开配置'}
            </button>
          </div>

          {showModalSection && (
            <div className="space-y-4 pt-2 border-t border-white/[0.06]">
              <div className="flex items-center justify-between">
                <div className="text-xs text-slate-400">
                  状态：{modalStatus.deployed ? `已部署 (${modalStatus.app_name})` : '未部署 / 待绑卡'}
                </div>
                <button
                  type="button"
                  disabled={probingModal}
                  onClick={handleProbeModal}
                  className="px-3 py-1.5 rounded-lg bg-emerald-500/20 text-xs text-emerald-200 border border-emerald-400/35 flex items-center gap-1 cursor-pointer"
                >
                  {probingModal ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                  探测部署
                </button>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                {modalStatus.available_gpus.map((gpu) => {
                  const enabled = modalStatus.enabled_gpus.includes(gpu.worker_id)
                  return (
                    <button
                      key={gpu.worker_id}
                      type="button"
                      disabled={savingGpus}
                      onClick={() => handleToggleModalGpu(gpu.worker_id)}
                      className={`text-left rounded-xl p-3 border cursor-pointer ${
                        enabled ? 'bg-emerald-500/10 border-emerald-400/50 text-white' : 'bg-[#0b0f18] border-white/[0.08] text-slate-400'
                      }`}
                    >
                      <div className="text-xs font-semibold">{gpu.gpu_name}</div>
                      <div className="text-[11px] text-slate-400 mt-1">~${gpu.est_hr_usd.toFixed(2)}/时</div>
                    </button>
                  )
                })}
              </div>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                {models.map((m) => (
                  <div key={m.id} className="rounded-xl p-3 bg-[#0d121d] border border-white/[0.08] flex items-center justify-between gap-2">
                    <div className="text-xs text-slate-200 truncate">{m.short_name}</div>
                    <button
                      type="button"
                      disabled={!modalStatus.deployed || busyAction === `modal:dl:${m.id}`}
                      onClick={() => handleModalDownload(m)}
                      className="shrink-0 px-2.5 py-1 rounded-lg bg-amber-500/20 text-[11px] text-amber-200 disabled:opacity-40 flex items-center gap-1 cursor-pointer"
                    >
                      <Download className="h-3 w-3" /> {m.modal_ready ? '已就绪' : '拉取'}
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>

        {/* Collapsible Backup 2: Manual Colab Notebook */}
        <section className="studio-glass rounded-2xl p-4 space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-xs font-semibold text-slate-300">
              <Terminal className="h-4 w-4 text-slate-400" />
              备用算力 2：手动 Colab 笔记本调试接入（无需 API 也可直连）
            </div>
            <button
              type="button"
              onClick={() => setShowColabBackup((v) => !v)}
              className="text-xs text-indigo-400 hover:text-indigo-300 cursor-pointer"
            >
              {showColabBackup ? '收起' : '展开配置'}
            </button>
          </div>

          {showColabBackup && connectInfo && (
            !connectInfo.authorized ? (
              <div className="text-xs text-amber-300">请先在顶部输入 6 位开发者 PIN 解锁后再查看 Worker Token。</div>
            ) : (
              <div className="relative">
                <pre className="p-3 rounded-xl bg-black/70 border border-white/10 text-xs text-emerald-300 overflow-x-auto font-mono">
                  {connectInfo.snippet}
                </pre>
                <button
                  type="button"
                  onClick={() => connectInfo.snippet && copyText(connectInfo.snippet, 'Colab 配置')}
                  className="absolute top-2 right-2 px-2.5 py-1 rounded-lg bg-indigo-500 text-white text-xs flex items-center gap-1 cursor-pointer"
                >
                  <Copy className="h-3 w-3" /> 复制
                </button>
              </div>
            )
          )}
        </section>
      </main>

      {/* Remote Boot Log Modal */}
      {bootLogModal && (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => setBootLogModal(null)}
        >
          <div
            className="studio-glass rounded-2xl max-w-3xl w-full p-5 space-y-3 border border-white/15"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <div className="text-sm font-semibold text-white flex items-center gap-2">
                <Layers className="h-4 w-4 text-indigo-400" />
                远程引导日志 · {bootLogModal.runtimeName}
              </div>
              <button
                type="button"
                onClick={() => setBootLogModal(null)}
                className="text-xs text-slate-400 hover:text-white cursor-pointer"
              >
                关闭
              </button>
            </div>
            <pre className="max-h-[60vh] overflow-auto rounded-xl bg-black/80 p-3.5 text-[11px] text-emerald-200 font-mono whitespace-pre-wrap leading-relaxed">
              {bootLogModal.text}
            </pre>
          </div>
        </div>
      )}
    </div>
  )
}
