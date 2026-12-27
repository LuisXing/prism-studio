import React, { useMemo, useState } from 'react'
import {
  Copy,
  Download,
  Film,
  FolderSync,
  HardDrive,
  Heart,
  Image as ImageIcon,
  Layers,
  Play,
  Search,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import { withAccessUrl } from '../api/client'
import { copyTextToClipboard } from '../utils/clipboard'
import type { AssetItem, TaskType } from '../types'

interface Props {
  items: AssetItem[]
  allowDelete?: boolean
  allowDownload?: boolean
  allowedTasks?: TaskType[]
  onRescan: () => Promise<void>
  onToggleFavorite: (assetId: string) => void
  onDelete: (assetId: string) => Promise<void>
  onSendToMode: (mode: 'i2i' | 'i2v', asset: AssetItem) => void
  onReusePrompt: (asset: AssetItem) => void
  onToast: (msg: string, type?: 'info' | 'success' | 'error') => void
}

function formatBytes(n: number): string {
  if (!n) return '0 B'
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / (1024 * 1024)).toFixed(2)} MB`
}

const TASK_LABELS: Record<string, string> = {
  t2i: '文生图',
  i2i: '图生图',
  t2v: '文生视频',
  i2v: '图生视频',
}

export const CloudGallery: React.FC<Props> = ({
  items,
  allowDelete = true,
  allowDownload = true,
  allowedTasks = ['t2i', 'i2i', 't2v', 'i2v'],
  onRescan,
  onToggleFavorite,
  onDelete,
  onSendToMode,
  onReusePrompt,
  onToast,
}) => {
  const [mediaFilter, setMediaFilter] = useState<'all' | 'image' | 'video'>('all')
  const [favOnly, setFavOnly] = useState(false)
  const [search, setSearch] = useState('')
  const [scanning, setScanning] = useState(false)
  const [lightbox, setLightbox] = useState<AssetItem | null>(null)

  // Client gallery only shows Prism Studio works (legacy Drive assets are isolated to /admin)
  const studioItems = useMemo(() => items.filter((it) => it.source === 'studio'), [items])

  const filtered = useMemo(() => {
    return studioItems.filter((it) => {
      if (mediaFilter !== 'all' && it.media_type !== mediaFilter) return false
      if (favOnly && !it.favorite) return false
      if (search.trim()) {
        const q = search.trim().toLowerCase()
        const hay = `${it.prompt || ''} ${it.filename} ${it.model_id || ''}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
  }, [studioItems, mediaFilter, favOnly, search])

  const handleScan = async () => {
    setScanning(true)
    try {
      await onRescan()
    } finally {
      setScanning(false)
    }
  }

  const copyText = (text: string, label: string) => {
    void copyTextToClipboard(text).then((ok) => {
      if (ok) {
        onToast(`已复制${label}`, 'success')
      } else {
        onToast('复制失败，请手动选中复制', 'error')
      }
    })
  }

  return (
    <div className="space-y-5">
      {/* Cloud Storage Banner */}
      <div className="studio-glass rounded-2xl p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div className="flex items-start gap-3">
          <div className="w-10 h-10 rounded-xl bg-sky-500/15 border border-sky-400/30 flex items-center justify-center shrink-0">
            <HardDrive className="h-5 w-5 text-sky-400" />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-white">云端作品库</h2>
            <p className="text-xs text-slate-400 mt-1">
              所有生成的图片与视频自动云端持久保存，支持随时下载或一键发往图生图 / 图生视频二次创作。
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <span className="text-xs text-slate-400 tabular-nums">共 {studioItems.length} 件云端作品</span>
          <button
            type="button"
            disabled={scanning}
            onClick={handleScan}
            className="px-3.5 py-2 rounded-xl bg-white/10 hover:bg-white/15 border border-white/10 text-xs font-medium text-white flex items-center gap-1.5 transition cursor-pointer"
          >
            <FolderSync className={`h-3.5 w-3.5 ${scanning ? 'animate-spin' : ''}`} />
            {scanning ? '同步中...' : '刷新云端作品'}
          </button>
        </div>
      </div>

      {/* Filter Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          {(['all', 'image', 'video'] as const).map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => setMediaFilter(m)}
              className={`px-3 py-1.5 rounded-xl text-xs font-medium transition cursor-pointer ${
                mediaFilter === m
                  ? 'bg-indigo-500 text-white'
                  : 'bg-white/[0.04] text-slate-300 hover:bg-white/10 border border-white/[0.07]'
              }`}
            >
              {m === 'all' ? '全部类型' : m === 'image' ? '仅图片' : '仅视频'}
            </button>
          ))}

          <button
            type="button"
            onClick={() => setFavOnly((v) => !v)}
            className={`px-3 py-1.5 rounded-xl text-xs font-medium flex items-center gap-1 transition cursor-pointer ${
              favOnly
                ? 'bg-rose-500/20 text-rose-300 border border-rose-400/40'
                : 'bg-white/[0.04] text-slate-400 hover:text-slate-200 border border-white/[0.07]'
            }`}
          >
            <Heart className={`h-3.5 w-3.5 ${favOnly ? 'fill-rose-400' : ''}`} />
            仅收藏
          </button>
        </div>

        <div className="relative w-full sm:w-64">
          <Search className="h-3.5 w-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜索提示词、文件名、模型..."
            className="w-full bg-[#0e1320] border border-white/10 rounded-xl pl-8 pr-3 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-indigo-500"
          />
        </div>
      </div>

      {/* Grid */}
      {filtered.length === 0 ? (
        <div className="studio-glass rounded-2xl py-20 text-center space-y-2">
          <ImageIcon className="h-10 w-10 text-slate-600 mx-auto" />
          <div className="text-sm text-slate-300">暂无云端作品</div>
          <p className="text-xs text-slate-500">前往「创作工作台」生成你的第一张图片或视频</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
          {filtered.map((item) => (
            <div
              key={item.asset_id}
              className="group studio-card rounded-2xl overflow-hidden flex flex-col hover:border-indigo-400/40 transition"
            >
              <div
                onClick={() => setLightbox(item)}
                className="relative aspect-[4/3] bg-black/60 overflow-hidden cursor-pointer"
              >
                {item.media_type === 'video' ? (
                  <video src={withAccessUrl(item.url)} muted loop playsInline className="w-full h-full object-cover" />
                ) : (
                  <img
                    src={withAccessUrl(item.url)}
                    alt={item.prompt || item.filename}
                    loading="lazy"
                    className="w-full h-full object-cover group-hover:scale-[1.03] transition duration-300"
                  />
                )}
                <div className="absolute top-2 left-2 flex items-center gap-1.5">
                  <span className="px-2 py-0.5 rounded-md bg-black/70 backdrop-blur text-[10px] text-slate-100 flex items-center gap-1">
                    {item.media_type === 'video' ? <Film className="h-2.5 w-2.5 text-sky-400" /> : <Sparkles className="h-2.5 w-2.5 text-indigo-400" />}
                    {TASK_LABELS[item.task_type || ''] || '作品'}
                  </span>
                </div>

                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation()
                    onToggleFavorite(item.asset_id)
                  }}
                  className="absolute top-2 right-2 p-1.5 rounded-full bg-black/65 hover:bg-black/85 text-white transition cursor-pointer"
                >
                  <Heart className={`h-3.5 w-3.5 ${item.favorite ? 'fill-rose-500 text-rose-500' : 'text-slate-200'}`} />
                </button>
              </div>

              <div className="p-3 flex-1 flex flex-col justify-between gap-2.5">
                <div>
                  <p className="text-xs text-slate-200 line-clamp-2 leading-relaxed">{item.prompt || item.filename}</p>
                  <div className="flex items-center justify-between text-[10px] text-slate-500 mt-1.5 tabular-nums">
                    <span className="truncate max-w-[60%]">{item.model_id || 'cloud'}</span>
                    <span>
                      {item.width && item.height ? `${item.width}×${item.height} · ` : ''}
                      {formatBytes(item.file_size)}
                    </span>
                  </div>
                </div>

                <div className="flex items-center justify-between gap-1 pt-2 border-t border-white/[0.06]">
                  <div className="flex items-center gap-1">
                    {item.media_type === 'image' && (
                      <>
                        {allowedTasks.includes('i2i') && (
                          <button
                            type="button"
                            onClick={() => onSendToMode('i2i', item)}
                            className="px-2 py-1 rounded-lg bg-indigo-500/15 hover:bg-indigo-500/30 text-[11px] text-indigo-300 flex items-center gap-1 cursor-pointer"
                          >
                            <Layers className="h-3 w-3" /> 持续优化
                          </button>
                        )}
                        {allowedTasks.includes('i2v') && (
                          <button
                            type="button"
                            onClick={() => onSendToMode('i2v', item)}
                            className="px-2 py-1 rounded-lg bg-sky-500/15 hover:bg-sky-500/30 text-[11px] text-sky-300 flex items-center gap-1 cursor-pointer"
                          >
                            <Play className="h-3 w-3" /> 动起来
                          </button>
                        )}
                      </>
                    )}
                  </div>
                  <div className="flex items-center gap-1">
                    {allowDownload && (
                      <a
                        href={withAccessUrl(item.url)}
                        download={item.filename}
                        className="p-1.5 rounded-lg bg-white/5 hover:bg-white/15 text-slate-300 hover:text-white"
                        title="下载原文件"
                      >
                        <Download className="h-3.5 w-3.5" />
                      </a>
                    )}
                    {allowDelete && (
                      <button
                        type="button"
                        onClick={() => onDelete(item.asset_id)}
                        className="p-1.5 rounded-lg bg-white/5 hover:bg-rose-500/20 text-slate-400 hover:text-rose-300 cursor-pointer"
                        title="删除作品"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Lightbox Detail Modal */}
      {lightbox && (
        <div
          onClick={() => setLightbox(null)}
          className="fixed inset-0 z-50 bg-black/80 backdrop-blur-md flex items-center justify-center p-4"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="studio-glass rounded-2xl max-w-5xl w-full max-h-[88vh] grid grid-cols-1 lg:grid-cols-12 overflow-hidden"
          >
            <div className="lg:col-span-8 bg-[#05070c] flex items-center justify-center p-4 min-h-[320px]">
              {lightbox.media_type === 'video' ? (
                <video src={withAccessUrl(lightbox.url)} controls autoPlay loop className="max-h-[75vh] max-w-full rounded-xl" />
              ) : (
                <img src={withAccessUrl(lightbox.url)} alt={lightbox.filename} className="max-h-[75vh] max-w-full object-contain rounded-xl" />
              )}
            </div>
            <div className="lg:col-span-4 p-5 border-t lg:border-t-0 lg:border-l border-white/10 flex flex-col justify-between gap-4 overflow-y-auto">
              <div className="space-y-4">
                <div className="flex items-center justify-between">
                  <span className="text-sm font-semibold text-white">作品详情</span>
                  <button
                    type="button"
                    onClick={() => setLightbox(null)}
                    className="p-1 rounded-lg hover:bg-white/10 text-slate-400 hover:text-white cursor-pointer"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>

                <div>
                  <div className="flex items-center justify-between text-[11px] text-slate-400 mb-1">
                    <span>提示词 Prompt</span>
                    {lightbox.prompt && (
                      <button
                        type="button"
                        onClick={() => copyText(lightbox.prompt!, '提示词')}
                        className="text-indigo-400 hover:text-indigo-300 flex items-center gap-1 cursor-pointer"
                      >
                        <Copy className="h-3 w-3" /> 复制
                      </button>
                    )}
                  </div>
                  <div className="p-3 rounded-xl bg-black/40 border border-white/[0.07] text-xs text-slate-200 leading-relaxed max-h-40 overflow-y-auto">
                    {lightbox.prompt || '无提示词记录'}
                  </div>
                </div>

                <div className="space-y-1.5 text-xs">
                  <div className="flex justify-between text-slate-400">
                    <span>模型</span>
                    <span className="text-slate-200">{lightbox.model_id || '-'}</span>
                  </div>
                  <div className="flex justify-between text-slate-400">
                    <span>分辨率 / 大小</span>
                    <span className="text-slate-200 tabular-nums">
                      {lightbox.width && lightbox.height ? `${lightbox.width}×${lightbox.height} · ` : ''}
                      {formatBytes(lightbox.file_size)}
                    </span>
                  </div>
                </div>
              </div>

              <div className="space-y-2 pt-3 border-t border-white/10">
                <div className="grid grid-cols-2 gap-2">
                  {lightbox.media_type === 'image' && (
                    <>
                      {allowedTasks.includes('i2i') && (
                        <button
                          type="button"
                          onClick={() => {
                            onSendToMode('i2i', lightbox)
                            setLightbox(null)
                          }}
                          className="py-2 rounded-xl bg-indigo-500/20 hover:bg-indigo-500/35 text-xs font-medium text-indigo-200 border border-indigo-400/30 cursor-pointer"
                        >
                          基于此图持续优化
                        </button>
                      )}
                      {allowedTasks.includes('i2v') && (
                        <button
                          type="button"
                          onClick={() => {
                            onSendToMode('i2v', lightbox)
                            setLightbox(null)
                          }}
                          className="py-2 rounded-xl bg-sky-500/20 hover:bg-sky-500/35 text-xs font-medium text-sky-200 border border-sky-400/30 cursor-pointer"
                        >
                          图生视频动起来
                        </button>
                      )}
                    </>
                  )}
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      onReusePrompt(lightbox)
                      setLightbox(null)
                    }}
                    className="py-2 rounded-xl bg-white/10 hover:bg-white/15 text-xs text-slate-100 cursor-pointer"
                  >
                    复用提示词
                  </button>
                  {allowDownload && (
                    <a
                      href={withAccessUrl(lightbox.url)}
                      download={lightbox.filename}
                      className="py-2 rounded-xl bg-gradient-to-r from-indigo-500 to-sky-500 text-xs font-medium text-white text-center"
                    >
                      下载原文件
                    </a>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
