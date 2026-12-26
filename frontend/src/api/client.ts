import type {
  AssetItem,
  BootstrapResponse,
  ColabApiStatus,
  ColabConnectInfo,
  JobItem,
  ModalStatus,
  ModelSpec,
  TaskType,
  WorkerCommand,
  WorkerNode,
} from '../types'

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init)
  if (!res.ok) {
    let msg = `请求失败 (${res.status})`
    try {
      const data = await res.json()
      if (data?.detail) msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail)
    } catch {
      // ignore
    }
    throw new Error(msg)
  }
  return res.json() as Promise<T>
}

export const api = {
  bootstrap: () => req<BootstrapResponse>('/api/bootstrap'),

  getWorkers: () =>
    req<{
      workers: WorkerNode[]
      models: ModelSpec[]
      modal: ModalStatus
      colab_api: ColabApiStatus
      commands: WorkerCommand[]
    }>('/api/workers'),

  getColabApiStatus: (adminPin?: string) =>
    req<{ authorized: boolean; colab_api: ColabApiStatus }>('/api/admin/colab-api/status', {
      headers: adminPin ? { 'X-Admin-Pin': adminPin } : undefined,
    }),

  syncColabApi: (adminPin?: string) =>
    req<{ authorized: boolean; colab_api: ColabApiStatus }>('/api/admin/colab-api/sync', {
      method: 'POST',
      headers: adminPin ? { 'X-Admin-Pin': adminPin } : undefined,
    }),

  updateColabApiConfig: (
    body: {
      auto_boot_enabled?: boolean
      idle_shutdown_minutes?: number
      default_accelerator?: string
      quantize_8bit?: boolean
      enabled_accelerators?: string[]
    },
    adminPin?: string,
  ) =>
    req<{ authorized: boolean; colab_api: ColabApiStatus }>('/api/admin/colab-api/config', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(adminPin ? { 'X-Admin-Pin': adminPin } : {}),
      },
      body: JSON.stringify(body),
    }),

  startColabApiRuntime: (accelerator: string, preloadModel?: string | null, adminPin?: string) =>
    req<{ ok: boolean; accelerator: string; colab_api: ColabApiStatus }>('/api/admin/colab-api/start', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(adminPin ? { 'X-Admin-Pin': adminPin } : {}),
      },
      body: JSON.stringify({ accelerator, preload_model: preloadModel || null }),
    }),

  stopColabApiRuntime: (runtimeName: string, adminPin?: string) =>
    req<{ ok: boolean; deleted: string; colab_api: ColabApiStatus }>('/api/admin/colab-api/stop', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(adminPin ? { 'X-Admin-Pin': adminPin } : {}),
      },
      body: JSON.stringify({ runtime_name: runtimeName }),
    }),

  getColabApiLog: (runtimeName: string, adminPin?: string) =>
    req<{ ok: boolean; runtime_name: string; log: string }>(
      `/api/admin/colab-api/log?runtime_name=${encodeURIComponent(runtimeName)}`,
      { headers: adminPin ? { 'X-Admin-Pin': adminPin } : undefined },
    ),

  probeModal: () => req<{ modal: ModalStatus }>('/api/admin/modal/probe', { method: 'POST' }),

  updateModalConfig: (enabledGpus: string[]) =>
    req<{ modal: ModalStatus }>('/api/admin/modal/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled_gpus: enabledGpus }),
    }),

  downloadModelToModal: (modelId: string) =>
    req<{ command: WorkerCommand }>('/api/admin/modal/download', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model_id: modelId }),
    }),

  deleteWorker: (workerId: string) =>
    req<{ ok: boolean }>(`/api/workers/${encodeURIComponent(workerId)}`, { method: 'DELETE' }),

  sendWorkerCommand: (
    workerId: string,
    body: { action: 'load_model' | 'unload_model' | 'download_model' | 'refresh_inventory'; model_id?: string; load_mode?: string },
  ) =>
    req<{ command: WorkerCommand }>(`/api/workers/${encodeURIComponent(workerId)}/command`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),

  uploadReference: async (file: File): Promise<AssetItem> => {
    const fd = new FormData()
    fd.append('file', file)
    const data = await req<{ asset: AssetItem }>('/api/assets/upload', {
      method: 'POST',
      body: fd,
    })
    return data.asset
  },

  createJob: (payload: {
    task_type: TaskType
    model_id: string
    prompt: string
    negative_prompt: string
    target_worker_id?: string | null
    input_asset_ids: string[]
    params: Record<string, any>
    allow_demo_fallback: boolean
  }) =>
    req<{ job: JobItem }>('/api/jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  listJobs: (limit = 40) => req<{ jobs: JobItem[] }>(`/api/jobs?limit=${limit}`),

  cancelJob: (jobId: string) =>
    req<{ job: JobItem }>(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' }),

  listGallery: (params: {
    media_type?: string
    task_type?: string
    source?: string
    favorite_only?: boolean
    q?: string
  }) => {
    const sp = new URLSearchParams()
    if (params.media_type) sp.set('media_type', params.media_type)
    if (params.task_type) sp.set('task_type', params.task_type)
    if (params.source) sp.set('source', params.source)
    if (params.favorite_only) sp.set('favorite_only', 'true')
    if (params.q) sp.set('q', params.q)
    return req<{ items: AssetItem[]; storage: BootstrapResponse['storage'] }>(`/api/gallery?${sp.toString()}`)
  },

  rescanGallery: () => req<{ ok: boolean; indexed_studio: number; indexed_legacy: number }>('/api/gallery/rescan', { method: 'POST' }),

  toggleFavorite: (assetId: string) =>
    req<{ asset: AssetItem }>(`/api/gallery/${encodeURIComponent(assetId)}/favorite`, { method: 'POST' }),

  deleteAsset: (assetId: string) =>
    req<{ ok: boolean }>(`/api/gallery/${encodeURIComponent(assetId)}`, { method: 'DELETE' }),

  getColabConnect: (adminPin?: string) =>
    req<ColabConnectInfo>('/api/admin/colab-connect', {
      headers: adminPin ? { 'X-Admin-Pin': adminPin } : undefined,
    }),
}
