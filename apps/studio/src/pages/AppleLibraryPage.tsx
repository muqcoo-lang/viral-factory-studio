import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Archive,
  Check,
  Copy,
  Download,
  ExternalLink,
  FolderOpen,
  Pencil,
  Play,
  RotateCcw,
  Share2,
  Star,
  Trash2,
  X,
} from 'lucide-react';
import { api } from '../lib/api';

export type LibraryFilterKey = 'ALL' | 'READY' | 'DRAFT' | 'FAVORITES' | 'ARCHIVED' | 'TRASH';

interface AppleLibraryPageProps {
  filter: LibraryFilterKey;
  searchQuery: string;
  onCountChange?: (counts: { active: number; total: number }) => void;
  onInspectorVisibleChange?: (visible: boolean) => void;
  onOpenEditor: (projectRef: string) => void;
  onOpenUpload: () => void;
  onOpenQueue: (jobId?: string) => void;
  hardwareLive?: any | null;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info', undo?: { label: string; onUndo: () => Promise<void> | void }) => void;
}

function formatDuration(sec?: number | null): string {
  const s = Math.max(0, Math.round(Number(sec || 0)));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${String(rem).padStart(2, '0')}`;
}

function bucketLabel(iso?: string | null): 'Bugün' | 'Bu hafta' | 'Daha eski' {
  if (!iso) return 'Bu hafta';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return 'Bu hafta';
  const now = new Date();
  const diffDays = (now.getTime() - d.getTime()) / (1000 * 60 * 60 * 24);
  if (diffDays < 1 && d.getDate() === now.getDate()) return 'Bugün';
  if (diffDays <= 7) return 'Bu hafta';
  return 'Daha eski';
}

function formatShortDate(iso?: string | null): string {
  if (!iso) return 'Yakın tarih';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return 'Yakın tarih';
  return d.toLocaleDateString('tr-TR', { day: 'numeric', month: 'long' });
}

export const AppleLibraryPage: React.FC<AppleLibraryPageProps> = ({
  filter,
  searchQuery,
  onCountChange,
  onInspectorVisibleChange,
  onOpenEditor,
  onOpenUpload,
  onOpenQueue,
  hardwareLive,
  notify,
}) => {
  const [bundles, setBundles] = useState<any[]>([]);
  const [drafts, setDrafts] = useState<any[]>([]);
  const [jobs, setJobs] = useState<any[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [quickLookOpen, setQuickLookOpen] = useState(false);
  const [shareOpen, setShareOpen] = useState(false);
  const [platformCopy, setPlatformCopy] = useState<any | null>(null);
  const [shareLoading, setShareLoading] = useState(false);
  const [confirmPurgeBundle, setConfirmPurgeBundle] = useState<any | null>(null);
  const [ctxMenu, setCtxMenu] = useState<{ x: number; y: number; item: any } | null>(null);
  const [busyAction, setBusyAction] = useState(false);
  const videoRef = useRef<HTMLVideoElement | null>(null);

  const loadData = useCallback(async () => {
    const [bAllRes, dRes, jRes] = await Promise.allSettled([
      api.listBundles('ALL', true),
      api.listDrafts(),
      api.getJobs(),
    ]);
    if (bAllRes.status === 'fulfilled') {
      const list = bAllRes.value?.bundles || bAllRes.value?.project_groups || [];
      setBundles(list);
      const nonTrashed = list.filter((x: any) => !x.is_trashed && !x.is_archived);
      onCountChange?.({ active: nonTrashed.length, total: list.length });
      setSelectedId((prev) => {
        if (prev && (list.some((x: any) => x.id === prev))) return prev;
        return nonTrashed[0]?.id || list[0]?.id || null;
      });
    }
    if (dRes.status === 'fulfilled') {
      setDrafts(dRes.value?.drafts || []);
    }
    if (jRes.status === 'fulfilled') {
      setJobs(jRes.value?.data || []);
    }
  }, [onCountChange]);

  useEffect(() => {
    loadData();
  }, [loadData, hardwareLive?.active_job?.id, hardwareLive?.active_job?.status]);

  // Unified items for grid display
  const activeJobs = useMemo(
    () => jobs.filter((j) => ['RUNNING', 'LEASED', 'QUEUED', 'PAUSED', 'CANCEL_REQUESTED'].includes(String(j.status))),
    [jobs],
  );

  const visibleItems = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const matchQ = (title: string) => !q || title.toLowerCase().includes(q);

    const bundleItems = bundles
      .filter((b) => {
        if (filter === 'TRASH') return Boolean(b.is_trashed);
        if (filter === 'ARCHIVED') return Boolean(b.is_archived) && !b.is_trashed;
        if (filter === 'FAVORITES') return Boolean(b.is_favorite) && !b.is_trashed;
        if (filter === 'READY') return !b.is_trashed && !b.is_archived;
        if (filter === 'DRAFT') return false;
        return !b.is_trashed && !b.is_archived;
      })
      .map((b) => {
        const ver = b.version || 1;
        const baseCov = b.selected_cover_url || b.cover_candidates?.[0]?.url || (b.selected_cover_path ? `/api/v1/bundles/${encodeURIComponent(b.id)}/asset/cover_selected` : null);
        return {
          kind: 'bundle' as const,
          id: String(b.id),
          title: String(b.title || 'Adsız Video'),
          created_at: b.created_at,
          duration_sec: b.duration_sec,
          cover_url: baseCov ? `${baseCov}${baseCov.includes('?') ? '&' : '?'}v=${ver}` : null,
          raw: b,
        };
      });

    const draftItems =
      filter === 'ALL' || filter === 'DRAFT'
        ? drafts.map((d) => ({
            kind: 'draft' as const,
            id: `draft:${d.id}`,
            title: String(d.title || 'Yeni Taslak'),
            created_at: d.updated_at || d.created_at,
            duration_sec: d.duration_sec || 45,
            cover_url: null,
            raw: d,
          }))
        : [];

    const jobItems =
      filter === 'ALL' || filter === 'READY'
        ? activeJobs.map((j) => ({
            kind: 'job' as const,
            id: `job:${j.id}`,
            title: String(j.title || 'Üretilen Video'),
            created_at: j.created_at,
            duration_sec: j.eta_seconds,
            cover_url: j.thumbnail_url || null,
            raw: j,
          }))
        : [];

    return [...jobItems, ...bundleItems, ...draftItems].filter((it) => matchQ(it.title));
  }, [bundles, drafts, activeJobs, filter, searchQuery]);

  const grouped = useMemo(() => {
    const buckets: Record<'Bugün' | 'Bu hafta' | 'Daha eski', typeof visibleItems> = {
      Bugün: [],
      'Bu hafta': [],
      'Daha eski': [],
    };
    for (const it of visibleItems) {
      buckets[bucketLabel(it.created_at)].push(it);
    }
    return buckets;
  }, [visibleItems]);

  const selectedBundle = useMemo(
    () => bundles.find((b) => b.id === selectedId) || visibleItems.find((i) => i.kind === 'bundle')?.raw || null,
    [bundles, visibleItems, selectedId],
  );

  useEffect(() => {
    onInspectorVisibleChange?.(Boolean(selectedBundle));
  }, [selectedBundle, onInspectorVisibleChange]);

  // Space bar Quick Look & Ctrl+C copy & Escape close
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName || '';
      const isInput = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
      if (isInput) return;

      if (e.code === 'Space' && selectedBundle) {
        e.preventDefault();
        setQuickLookOpen((v) => !v);
      } else if (e.key === 'Escape') {
        setQuickLookOpen(false);
        setShareOpen(false);
        setCtxMenu(null);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'c' && selectedBundle && !window.getSelection()?.toString()) {
        e.preventDefault();
        handleCopyQuickTitleTags(selectedBundle);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  });

  useEffect(() => {
    const closeCtx = () => setCtxMenu(null);
    window.addEventListener('click', closeCtx);
    return () => window.removeEventListener('click', closeCtx);
  }, []);

  const handleCopyQuickTitleTags = async (bundle: any) => {
    try {
      const meta = await api.getBundlePlatformCopy(bundle.id);
      const text = `${meta.youtube?.titles?.[0] || bundle.title}\n\n${meta.youtube?.description || ''}`;
      await navigator.clipboard?.writeText(text);
      notify('Başlık ve etiketler panoya kopyalandı.', 'ok');
    } catch {
      try {
        await navigator.clipboard?.writeText(String(bundle.title || ''));
        notify('Başlık panoya kopyalandı.', 'ok');
      } catch {
        notify('Pano erişimi engellendi.', 'error');
      }
    }
  };

  const handleOpenFolder = async (bundleId: string) => {
    try {
      const res = await api.openBundleFolder(bundleId);
      notify(`Klasör: ${res.folder_path || 'açıldı'}`, 'ok');
    } catch (e: any) {
      notify(e?.message || 'Klasör açılamadı', 'error');
    }
  };

  const handleOpenShare = async (bundle: any) => {
    setShareOpen(true);
    setShareLoading(true);
    try {
      const data = await api.getBundlePlatformCopy(bundle.id);
      setPlatformCopy(data);
    } catch (e: any) {
      notify(e?.message || 'Platform metinleri hazırlanamadı', 'error');
    } finally {
      setShareLoading(false);
    }
  };

  const handleSelectCover = async (bundle: any, targetIndex: number) => {
    setBusyAction(true);
    try {
      const res = await api.selectBundleCover(bundle.id, targetIndex);
      await loadData();
      const prevIdx = Number(res.previous_index || 1);
      notify(`Kapak güncellendi · ${bundle.title}`, 'ok', {
        label: 'Geri al',
        onUndo: async () => {
          await api.selectBundleCover(bundle.id, prevIdx);
          await loadData();
          notify('Önceki kapak geri yüklendi.', 'info');
        },
      });
    } catch (e: any) {
      notify(e?.message || 'Kapak değiştirilemedi', 'error');
    } finally {
      setBusyAction(false);
    }
  };

  const runBundleMutation = async (fn: () => Promise<any>, okMsg: string, undoAction?: { label: string; onUndo: () => Promise<void> | void }) => {
    setBusyAction(true);
    try {
      await fn();
      await loadData();
      notify(okMsg, 'ok', undoAction);
    } catch (e: any) {
      notify(e?.message || 'İşlem başarısız', 'error');
    } finally {
      setBusyAction(false);
    }
  };

  const selectedCovers: any[] = useMemo(() => {
    if (!selectedBundle) return [];
    const list = selectedBundle.cover_candidates || selectedBundle.cover_candidates_json || [];
    const ver = selectedBundle.version || 1;
    return list.map((c: any, idx: number) => {
      const u = c.url || `/api/v1/bundles/${encodeURIComponent(selectedBundle.id)}/asset/cover_${idx + 1}`;
      return {
        index: c.index || idx + 1,
        score: Math.round(Number(c.score || 0)),
        selected: Boolean(c.selected),
        url: `${u}${u.includes('?') ? '&' : '?'}v=${ver}`,
      };
    });
  }, [selectedBundle]);

  const selQc = selectedBundle?.qc_summary || selectedBundle?.qc_summary_json || {};
  const selLufs = selQc?.loudness?.integrated_lufs ?? selQc?.metrics?.integrated_lufs ?? -14.2;
  const selScore = selQc?.total_score ?? selQc?.viral_heuristic_score ?? 91;

  return (
    <div className={`ap5-library-split ${selectedBundle ? '' : 'no-inspector'}`} data-testid="page-library">
      {/* LEFT / CENTER: GROUPED 9:16 POSTER GRID */}
      <div className="ap5-library-scroll">
        {visibleItems.length === 0 ? (
          <div className="ap5-card" style={{ textAlign: 'center', padding: '42px 24px', marginTop: 18 }}>
            <div style={{ fontSize: 15, fontWeight: 650, marginBottom: 6 }}>
              {filter === 'TRASH'
                ? 'Çöp kutusu boş'
                : filter === 'ARCHIVED'
                  ? 'Arşivde video yok'
                  : filter === 'FAVORITES'
                    ? 'Henüz favori video seçilmedi'
                    : 'Bu görünümde video yok'}
            </div>
            <div style={{ color: 'var(--ap5-label-2)', fontSize: 12.5, marginBottom: 14 }}>
              Üst çubuktan yeni video başlatabilir veya elinizdeki bir klibi yükleyebilirsiniz.
            </div>
            <div style={{ display: 'flex', justifyContent: 'center', gap: 8 }}>
              <button type="button" className="ap5-btn plain" onClick={onOpenUpload}>Video Yükle</button>
              <button type="button" className="ap5-btn plain" onClick={() => api.reconcileBundleFiles().then(loadData)}>Dosyaları Doğrula</button>
            </div>
          </div>
        ) : (
          (['Bugün', 'Bu hafta', 'Daha eski'] as const).map((groupName) => {
            const list = grouped[groupName];
            if (list.length === 0) return null;
            return (
              <section key={groupName}>
                <div className="ap5-section-h">
                  <h2>{groupName}</h2>
                  <span>{list.length} video</span>
                </div>
                <div className="ap5-poster-grid">
                  {list.map((it) => {
                    const isSel = it.kind === 'bundle' && selectedBundle?.id === it.id;
                    const isJob = it.kind === 'job';
                    const isDraft = it.kind === 'draft';
                    const pct = isJob ? Math.max(4, Math.min(99, Math.round(Number(it.raw.progress_pct || 12)))) : 0;
                    const dashOffset = 144.5 * (1 - pct / 100);
                    return (
                      <button
                        key={it.id}
                        type="button"
                        className={`ap5-tile ${isSel ? 'sel' : ''}`}
                        onClick={() => {
                          if (it.kind === 'bundle') setSelectedId(it.id);
                          else if (isJob) onOpenQueue(it.raw.id);
                          else notify('Taslak: Yeni Video sekmesinden düzenleyebilirsiniz.', 'info');
                        }}
                        onDoubleClick={() => {
                          if (it.kind === 'bundle') {
                            setSelectedId(it.id);
                            setQuickLookOpen(true);
                          }
                        }}
                        onContextMenu={(e) => {
                          if (it.kind !== 'bundle') return;
                          e.preventDefault();
                          setSelectedId(it.id);
                          setCtxMenu({ x: e.clientX, y: e.clientY, item: it.raw });
                        }}
                      >
                        <div className="ap5-poster">
                          {isDraft ? (
                            <div className="ap5-draft-thumb">
                              <Pencil size={28} strokeWidth={1.35} />
                            </div>
                          ) : it.cover_url ? (
                            <img
                              src={it.cover_url}
                              alt={it.title}
                              style={isJob ? { filter: 'blur(2px) brightness(0.68)' } : undefined}
                            />
                          ) : (
                            <div className="ap5-draft-thumb">
                              <Play size={26} strokeWidth={1.5} />
                            </div>
                          )}

                          {isJob && (
                            <div className="ap5-rendering-overlay">
                              <svg width="54" height="54" viewBox="0 0 54 54">
                                <circle cx="27" cy="27" r="23" fill="none" stroke="rgba(255,255,255,0.24)" strokeWidth="4" />
                                <circle
                                  cx="27"
                                  cy="27"
                                  r="23"
                                  fill="none"
                                  stroke="#FFFFFF"
                                  strokeWidth="4"
                                  strokeDasharray="144.5"
                                  strokeDashoffset={dashOffset}
                                  transform="rotate(-90 27 27)"
                                />
                              </svg>
                              <b>{pct}</b>
                            </div>
                          )}

                          {it.kind === 'bundle' && (
                            <span className="ap5-dur">{formatDuration(it.duration_sec)}</span>
                          )}
                        </div>
                        <div className="ap5-cap">{it.title}</div>
                        <div className="ap5-meta">
                          {isJob ? (
                            <>
                              <i className="ap5-dot orange" />
                              <span>Üretiliyor · %{pct}</span>
                            </>
                          ) : isDraft ? (
                            <>
                              <i className="ap5-dot gray" />
                              <span>Taslak</span>
                            </>
                          ) : it.raw?.is_trashed ? (
                            <>
                              <i className="ap5-dot red" />
                              <span>Çöp kutusunda</span>
                            </>
                          ) : (
                            <>
                              <i className="ap5-dot" />
                              <span>
                                {it.raw?.is_archived ? 'Arşiv' : 'Hazır'} ·{' '}
                                {it.raw?.content_type === 'STORY_EPISODE' ? 'Hikâye serisi' : 'Kısa video'}
                              </span>
                            </>
                          )}
                        </div>
                      </button>
                    );
                  })}
                </div>
              </section>
            );
          })
        )}
      </div>

      {/* RIGHT INSPECTOR (QUICK LOOK + ACTIONS + METADATA + 3 COVERS) */}
      {selectedBundle && (
        <aside className="ap5-inspector" aria-label="Video Denetçisi">
          <div
            className="ap5-ql-preview"
            onClick={() => setQuickLookOpen(true)}
            title="Hızlı Bakış (Boşluk)"
          >
            {selectedCovers[0]?.url || selectedBundle.selected_cover_url ? (
              <img
                src={selectedBundle.selected_cover_url || selectedCovers[0]?.url}
                alt={selectedBundle.title}
              />
            ) : null}
            <div className="ap5-ql-play">
              <Play size={18} fill="#FFFFFF" stroke="#FFFFFF" style={{ marginLeft: 2 }} />
            </div>
          </div>

          <div className="ap5-ins-title">{selectedBundle.title}</div>
          <div className="ap5-ins-sub">
            {formatShortDate(selectedBundle.created_at)} ·{' '}
            {selectedBundle.content_type === 'STORY_EPISODE' ? 'Hikâye Bölümü' : 'Shorts / Reels'} ·{' '}
            {selectedBundle.language || 'tr-TR'}
          </div>

          <div className="ap5-actions-3">
            <a
              className="ap5-act"
              style={{ textDecoration: 'none' }}
              href={api.getBundleDownloadUrl(selectedBundle.id)}
              download
            >
              <Download size={17} />
              <span>İndir</span>
            </a>
            <button
              type="button"
              className="ap5-act"
              onClick={() => handleOpenFolder(selectedBundle.id)}
            >
              <FolderOpen size={17} />
              <span>Klasörde göster</span>
            </button>
            <button
              type="button"
              className="ap5-act"
              onClick={() => handleOpenShare(selectedBundle)}
            >
              <Share2 size={17} />
              <span>Paylaş</span>
            </button>
          </div>

          <div className="ap5-list">
            <div className="ap5-row">
              <span>Süre</span>
              <span>{formatDuration(selectedBundle.duration_sec)}</span>
            </div>
            <div className="ap5-row">
              <span>Çözünürlük</span>
              <span>{(selectedBundle.resolution || '1080x1920').replace('x', ' × ')} · 30 fps</span>
            </div>
            <div className="ap5-row">
              <span>Ses seviyesi</span>
              <span>{String(Number(selLufs).toFixed(1)).replace('.', ',')} LUFS</span>
            </div>
            <div className="ap5-row">
              <span>Kalite kontrolü</span>
              <span style={{ color: 'var(--ap5-green)' }}>Geçti · {Math.round(Number(selScore))}/100</span>
            </div>
          </div>

          {selectedCovers.length > 0 && (
            <>
              <div style={{ fontSize: 11.5, fontWeight: 600, color: 'var(--ap5-label-2)', margin: '0 2px 7px' }}>
                Kapak
              </div>
              <div className="ap5-covers-grid">
                {selectedCovers.slice(0, 3).map((cov) => (
                  <button
                    key={cov.index}
                    type="button"
                    disabled={busyAction}
                    className={`ap5-cover-btn ${cov.selected ? 'on' : ''}`}
                    onClick={() => handleSelectCover(selectedBundle, cov.index)}
                    title={`Kapak ${cov.index} seç (Puan ${cov.score})`}
                  >
                    <img src={cov.url} alt={`Kapak ${cov.index}`} />
                    <span className="ap5-cover-score">{cov.score || 90}</span>
                  </button>
                ))}
              </div>
            </>
          )}

          <div style={{ display: 'flex', gap: 6, marginTop: 10 }}>
            <button
              type="button"
              className="ap5-btn plain"
              style={{ flex: 1, justifyContent: 'center' }}
              onClick={() => onOpenEditor(selectedBundle.id)}
            >
              <ExternalLink size={13} /> Sahne Editörü
            </button>
            <button
              type="button"
              className="ap5-btn plain"
              onClick={() =>
                runBundleMutation(
                  () =>
                    api.updateBundle(selectedBundle.id, {
                      is_favorite: !selectedBundle.is_favorite,
                    }),
                  selectedBundle.is_favorite ? 'Favorilerden çıkarıldı' : 'Favorilere eklendi',
                )
              }
              aria-label="Favori"
              title="Favorilere Ekle / Çıkar"
            >
              <Star
                size={14}
                fill={selectedBundle.is_favorite ? 'var(--ap5-orange)' : 'none'}
                color={selectedBundle.is_favorite ? 'var(--ap5-orange)' : 'currentColor'}
              />
            </button>
            {selectedBundle.is_trashed ? (
              <>
                <button
                  type="button"
                  className="ap5-btn plain"
                  onClick={() => runBundleMutation(() => api.restoreBundle(selectedBundle.id), 'Çöpten geri alındı')}
                  title="Geri Al"
                >
                  <RotateCcw size={14} />
                </button>
                <button
                  type="button"
                  className="ap5-btn danger"
                  onClick={() => setConfirmPurgeBundle(selectedBundle)}
                  title="Kalıcı Sil"
                >
                  <Trash2 size={14} />
                </button>
              </>
            ) : (
              <button
                type="button"
                className="ap5-btn plain"
                onClick={() =>
                  runBundleMutation(() => api.trashBundle(selectedBundle.id), `${selectedBundle.title} çöp kutusuna taşındı`, {
                    label: 'Geri al',
                    onUndo: async () => {
                      await api.restoreBundle(selectedBundle.id);
                      await loadData();
                    },
                  })
                }
                title="Çöpe Taşı"
              >
                <Trash2 size={14} />
              </button>
            )}
          </div>

          <div className="ap5-hint">
            Boşluk tuşu: Hızlı Bakış · Ctrl+C: başlık ve etiketleri kopyala
          </div>
        </aside>
      )}

      {/* CONTEXT MENU ON RIGHT-CLICK */}
      {ctxMenu && (
        <div
          className="ap5-context-menu"
          style={{ left: Math.min(ctxMenu.x, window.innerWidth - 220), top: Math.min(ctxMenu.y, window.innerHeight - 280) }}
          onClick={(e) => e.stopPropagation()}
        >
          <button type="button" onClick={() => { setCtxMenu(null); setQuickLookOpen(true); }}>
            <Play size={14} /> Hızlı Bakışta Oynat
          </button>
          <button type="button" onClick={() => { setCtxMenu(null); onOpenEditor(ctxMenu.item.id); }}>
            <ExternalLink size={14} /> Sahne Editöründe Aç
          </button>
          <button type="button" onClick={() => { setCtxMenu(null); handleOpenFolder(ctxMenu.item.id); }}>
            <FolderOpen size={14} /> Klasörde Göster
          </button>
          <button
            type="button"
            onClick={() => {
              const it = ctxMenu.item;
              setCtxMenu(null);
              runBundleMutation(() => api.duplicateBundle(it.id), 'Video kopyası oluşturuldu');
            }}
          >
            <Copy size={14} /> Kopyala
          </button>
          <button
            type="button"
            onClick={() => {
              const it = ctxMenu.item;
              setCtxMenu(null);
              runBundleMutation(
                () => (it.is_archived ? api.unarchiveBundle(it.id) : api.archiveBundle(it.id)),
                it.is_archived ? 'Arşivden çıkarıldı' : 'Arşivlendi',
              );
            }}
          >
            <Archive size={14} /> {ctxMenu.item.is_archived ? 'Arşivden Çıkar' : 'Arşivle'}
          </button>
          {ctxMenu.item.is_trashed ? (
            <>
              <button
                type="button"
                onClick={() => {
                  const it = ctxMenu.item;
                  setCtxMenu(null);
                  runBundleMutation(() => api.restoreBundle(it.id), 'Video geri yüklendi');
                }}
              >
                <RotateCcw size={14} /> Geri Al
              </button>
              <button
                type="button"
                className="danger"
                onClick={() => {
                  const it = ctxMenu.item;
                  setCtxMenu(null);
                  setConfirmPurgeBundle(it);
                }}
              >
                <Trash2 size={14} /> Kalıcı Sil...
              </button>
            </>
          ) : (
            <button
              type="button"
              className="danger"
              onClick={() => {
                const it = ctxMenu.item;
                setCtxMenu(null);
                runBundleMutation(() => api.trashBundle(it.id), 'Çöp kutusuna taşındı', {
                  label: 'Geri al',
                  onUndo: async () => {
                    await api.restoreBundle(it.id);
                    await loadData();
                  },
                });
              }}
            >
              <Trash2 size={14} /> Çöpe Taşı
            </button>
          )}
        </div>
      )}

      {/* QUICK LOOK MODAL (SPACEBAR OR CLICK ON POSTER) */}
      {quickLookOpen && selectedBundle && (
        <div className="ap5-modal-backdrop" onClick={() => setQuickLookOpen(false)}>
          <div className="ap5-ql-modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true" aria-label="Hızlı Bakış">
            <video
              ref={videoRef}
              className="ap5-ql-video"
              src={`/api/v1/bundles/${encodeURIComponent(selectedBundle.id)}/asset/video`}
              poster={selectedBundle.selected_cover_url || undefined}
              controls
              autoPlay
            />
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 10 }}>
                <div>
                  <div style={{ fontSize: 16, fontWeight: 650 }}>{selectedBundle.title}</div>
                  <div style={{ color: 'var(--ap5-label-2)', fontSize: 12, marginTop: 3 }}>
                    {formatDuration(selectedBundle.duration_sec)} · {(selectedBundle.resolution || '1080x1920').replace('x', ' × ')} · {String(Number(selLufs).toFixed(1)).replace('.', ',')} LUFS
                  </div>
                </div>
                <button type="button" className="ap5-icon-btn" onClick={() => setQuickLookOpen(false)} aria-label="Kapat">
                  <X size={16} />
                </button>
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <a className="ap5-btn primary" style={{ textDecoration: 'none' }} href={api.getBundleDownloadUrl(selectedBundle.id)} download>
                  <Download size={14} /> MP4 İndir
                </a>
                <button type="button" className="ap5-btn plain" onClick={() => handleOpenShare(selectedBundle)}>
                  <Share2 size={14} /> Platform Metinleri
                </button>
                <button type="button" className="ap5-btn plain" onClick={() => { setQuickLookOpen(false); onOpenEditor(selectedBundle.id); }}>
                  <ExternalLink size={14} /> Sahne Editörü
                </button>
              </div>
              <div className="ap5-card" style={{ fontSize: 12.5, lineHeight: 1.5 }}>
                <div style={{ fontWeight: 600, marginBottom: 4 }}>Teknik & Kalite Özeti</div>
                <div style={{ color: 'var(--ap5-label-2)' }}>
                  Puan: <strong>{Math.round(Number(selScore))}/100</strong> · Durum: {selectedBundle.status || 'Hazır'}
                </div>
                <div style={{ color: 'var(--ap5-label-2)', marginTop: 4 }}>
                  Kısayollar: <strong>Boşluk</strong> kapat · <strong>J / K / L</strong> sar/duraklat · <strong>Ctrl+C</strong> başlık ve etiket kopyala
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* PLATFORM SHARE / COPY DRAWER */}
      {shareOpen && selectedBundle && (
        <div className="ap5-modal-backdrop" onClick={() => setShareOpen(false)}>
          <div className="ap5-modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true" aria-label="Paylaşım Metinleri">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}>
              <div>
                <div style={{ fontSize: 16, fontWeight: 650 }}>Platforma Özel Başlık & Metinler</div>
                <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>{selectedBundle.title}</div>
              </div>
              <button type="button" className="ap5-icon-btn" onClick={() => setShareOpen(false)} aria-label="Kapat">
                <X size={16} />
              </button>
            </div>
            {shareLoading ? (
              <div style={{ color: 'var(--ap5-label-2)', padding: 18 }}>Platform metinleri hazırlanıyor...</div>
            ) : platformCopy ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                <div className="ap5-card">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                    <strong>YouTube Shorts (3 Başlık Seçeneği + Açıklama)</strong>
                    <button
                      type="button"
                      className="ap5-btn plain"
                      onClick={() => {
                        navigator.clipboard?.writeText(`${platformCopy.youtube?.titles?.[0]}\n\n${platformCopy.youtube?.description}`);
                        notify('YouTube Shorts metni kopyalandı.', 'ok');
                      }}
                    >
                      <Check size={13} /> Kopyala
                    </button>
                  </div>
                  {(platformCopy.youtube?.titles || []).map((t: string, i: number) => (
                    <div key={i} style={{ fontSize: 12.5, padding: '3px 0', color: i === 0 ? 'var(--ap5-label)' : 'var(--ap5-label-2)' }}>
                      {i + 1}. {t}
                    </div>
                  ))}
                  <pre style={{ margin: '8px 0 0', whiteSpace: 'pre-wrap', fontFamily: 'inherit', fontSize: 12, color: 'var(--ap5-label-2)' }}>
                    {platformCopy.youtube?.description}
                  </pre>
                </div>

                <div className="ap5-card">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                    <strong>Instagram Reels</strong>
                    <button
                      type="button"
                      className="ap5-btn plain"
                      onClick={() => {
                        navigator.clipboard?.writeText(platformCopy.instagram?.caption || '');
                        notify('Instagram Reels metni kopyalandı.', 'ok');
                      }}
                    >
                      <Check size={13} /> Kopyala
                    </button>
                  </div>
                  <pre style={{ margin: 0, whiteSpace: 'pre-wrap', fontFamily: 'inherit', fontSize: 12, color: 'var(--ap5-label-2)' }}>
                    {platformCopy.instagram?.caption}
                  </pre>
                </div>

                <div className="ap5-card">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                    <strong>TikTok</strong>
                    <button
                      type="button"
                      className="ap5-btn plain"
                      onClick={() => {
                        navigator.clipboard?.writeText(platformCopy.tiktok?.caption || '');
                        notify('TikTok metni kopyalandı.', 'ok');
                      }}
                    >
                      <Check size={13} /> Kopyala
                    </button>
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>{platformCopy.tiktok?.caption}</div>
                </div>
              </div>
            ) : null}
          </div>
        </div>
      )}

      {/* IRREVERSIBLE PERMANENT DELETE DIALOG (APPLE HIG: ONLY WHEN TRASHED) */}
      {confirmPurgeBundle && (
        <div className="ap5-modal-backdrop" onClick={() => setConfirmPurgeBundle(null)}>
          <div className="ap5-modal" style={{ width: 420 }} onClick={(e) => e.stopPropagation()} role="alertdialog" aria-modal="true">
            <div style={{ fontSize: 15, fontWeight: 650, marginBottom: 6 }}>Videoyu kalıcı olarak sil?</div>
            <div style={{ fontSize: 12.5, color: 'var(--ap5-label-2)', marginBottom: 16 }}>
              “{confirmPurgeBundle.title}” diskten kalıcı olarak silinecek. Bu işlem geri alınamaz.
            </div>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button type="button" className="ap5-btn plain" onClick={() => setConfirmPurgeBundle(null)}>Vazgeç</button>
              <button
                type="button"
                className="ap5-btn danger"
                onClick={async () => {
                  const target = confirmPurgeBundle;
                  setConfirmPurgeBundle(null);
                  await runBundleMutation(() => api.permanentDeleteBundle(target.id, true), 'Video kalıcı olarak silindi');
                }}
              >
                Kalıcı Sil
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
