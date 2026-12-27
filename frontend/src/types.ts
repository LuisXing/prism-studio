export type TaskType = 't2i' | 'i2i' | 't2v' | 'i2v' | 'chat'

export interface ModelSpec {
  id: string
  name: string
  short_name: string
  family: string
  tasks: TaskType[]
  uncensored: boolean
  recommended: boolean
  llm_tier?: 'standard' | 'flagship'
  pipeline_kind: string
  repo_id: string
  extra_repo_id?: string | null
  local_dir_name: string
  extra_dir_name?: string | null
  est_disk_gb: number
  min_vram_gb: number
  recommended_gpu: string
  capabilities: string[]
  default_steps: number
  min_steps: number
  max_steps: number
  supports_rgba: boolean
  max_ref_images: number
  default_fps?: number
  default_frames?: number
  description: string
  drive_ready: boolean
  modal_ready?: boolean
  modal_gb?: number | null
  is_ready?: boolean
  marker_verified: boolean
  drive_path?: string | null
  recorded_gb?: number | null
  loaded_on_workers: string[]
}

export interface WorkerBootInfo {
  state: 'allocating' | 'installing' | 'registering' | 'online' | 'failed' | string
  progress: number
  step_index: number
  started_ts?: number | null
  log_tail?: string
  error?: string | null
}

export interface WorkerNode {
  worker_id: string
  name: string
  provider: string
  gpu_name: string
  gpu_class: string
  vram_total_mb: number
  vram_used_mb: number
  ram_total_mb: number
  drive_free_gb?: number | null
  loaded_model_id?: string | null
  installed_models: string[]
  supported_tasks: TaskType[]
  status: 'online' | 'busy' | 'loading' | 'standby' | 'error' | 'offline'
  status_message: string
  boot_info?: WorkerBootInfo | null
  current_job_id?: string | null
  seconds_since_heartbeat: number
  created_at: string
}

export interface AccessLinkPermissions {
  allowed_tasks: TaskType[]
  allowed_models: string[]
  allowed_gpus: string[]
  allow_auto_boot: boolean
  allow_compute_tab: boolean
  allow_delete_assets: boolean
  allow_download: boolean
  max_jobs: number
}

export interface AccessProfile {
  mode: 'default' | 'admin' | 'link'
  label: string
  workspace_id: string
  history_mode: 'isolated' | 'include_legacy' | 'default'
  permissions: AccessLinkPermissions
  jobs_used: number
  max_jobs: number
  jobs_remaining: number | null
  expires_at?: string | null
  require_access_link: boolean
}

export interface AccessLinkItem {
  link_id: string
  token: string
  label: string
  workspace_id: string
  history_mode: 'isolated' | 'include_legacy'
  permissions: AccessLinkPermissions
  jobs_used: number
  is_active: boolean
  expires_at?: string | null
  created_at: string
  last_used_at?: string | null
  share_url: string
  asset_count?: number
  job_count?: number
}

export interface GpuTier {
  tier_id: string
  name: string
  provider: string
  vram_gb: number
  badge: string
  suitable_for: string[]
  provisioning_mode: 'manual_attach' | 'api_autoscale_slot'
  note: string
}

export interface ResolutionPreset {
  label: string
  platform: string
  width: number
  height: number
}

export interface MediaPreset {
  id: string
  task_type: TaskType
  title: string
  tag: string
  aspect: string
  rgba?: boolean
  prompt: string
  negative_prompt: string
}

export interface StorageSummary {
  mounted: boolean
  drive_root: string
  used_gb: number | null
  free_gb: number | null
  total_gb: number | null
}

export interface AssetItem {
  asset_id: string
  job_id?: string | null
  media_type: 'image' | 'video'
  source: 'studio' | 'legacy_drive' | 'upload'
  task_type?: string | null
  model_id?: string | null
  prompt?: string | null
  params: Record<string, any>
  filename: string
  local_path: string
  drive_path?: string | null
  mime_type: string
  file_size: number
  width?: number | null
  height?: number | null
  duration_sec?: number | null
  favorite: boolean
  is_demo: boolean
  url: string
  created_at: string
}

export interface JobItem {
  job_id: string
  task_type: TaskType
  model_id: string
  target_worker_id?: string | null
  assigned_worker_id?: string | null
  prompt: string
  negative_prompt: string
  params: Record<string, any>
  input_asset_ids: string[]
  status: 'queued' | 'claimed' | 'loading_model' | 'running' | 'uploading' | 'completed' | 'failed' | 'cancelled'
  progress: number
  stage_text: string
  output_asset_id?: string | null
  output_url?: string | null
  error_message?: string | null
  is_demo: boolean
  created_at: string
  started_at?: string | null
  finished_at?: string | null
}

export interface WorkerCommand {
  command_id: string
  worker_id: string
  action: 'load_model' | 'unload_model' | 'download_model' | 'refresh_inventory'
  payload: Record<string, any>
  status: 'pending' | 'running' | 'completed' | 'failed'
  progress: number
  message: string
  created_at: string
  updated_at: string
}

export interface ModalGpuOption {
  worker_id: string
  cls_name: string
  name: string
  gpu_name: string
  gpu_class: string
  vram_total_mb: number
  ram_total_mb: number
  est_hr_usd: number
  supported_tasks: TaskType[]
  status_message: string
}

export interface ModalStatus {
  app_name: string
  authenticated: boolean
  deployed: boolean
  enabled_gpus: string[]
  available_gpus: ModalGpuOption[]
  volume_models: string[]
  volume_sizes_gb: Record<string, number>
  last_checked_at?: string | null
  last_error?: string | null
}

export interface ColabEligibleGpu {
  accelerator: string
  key: { variant: string; accelerator: string; shape: string }
  eligible: boolean
  gpu_name: string
  gpu_class: string
  vram_total_mb: number
  ram_total_mb: number
  est_cu_hr: number
  supported_tasks: TaskType[]
  tier_label: string
}

export interface ColabActiveRuntime {
  name: string
  runtime_id: string
  variant?: string
  accelerator: string
  shape?: string
  expire_time?: string
  has_connection: boolean
  worker_id?: string | null
  started_at?: string | null
  boot_state?: string
  boot_message?: string
  idle_minutes?: number
}

export interface ColabBootingInfo {
  accelerator: string
  state?: string
  stage: string
  progress: number
  step_index?: number
  started_ts?: number | null
  log_tail?: string
  error?: string | null
}

export interface ColabApiStatus {
  configured: boolean
  auto_boot_enabled: boolean
  idle_shutdown_minutes: number
  default_accelerator: string
  quantize_8bit: boolean
  enabled_accelerators: string[]
  eligible_specs: ColabEligibleGpu[]
  drive_models: string[]
  booting: ColabBootingInfo[]
  boot_status?: Record<string, WorkerBootInfo & { stage?: string; updated_at?: string }>
  active_runtime_count: number
  last_synced_at?: string | null
  last_error?: string | null
  account_email?: string
  subscription_tier?: string
  active_runtimes?: ColabActiveRuntime[]
}

export interface BootstrapResponse {
  studio_name: string
  drive_account: string
  storage: StorageSummary
  output_dir: string
  public_url?: string | null
  is_local_admin: boolean
  access_profile?: AccessProfile
  modal: ModalStatus
  colab_api: ColabApiStatus
  workers: WorkerNode[]
  online_worker_count: number
  models: ModelSpec[]
  gpu_tiers: GpuTier[]
  image_resolutions: Record<string, ResolutionPreset>
  video_resolutions: Record<string, ResolutionPreset>
  presets: MediaPreset[]
  recent_jobs: JobItem[]
  recent_commands: WorkerCommand[]
}

export interface ColabConnectInfo {
  authorized: boolean
  control_plane_url: string
  worker_token?: string | null
  notebook_drive_path: string
  snippet?: string
  hint?: string
}
