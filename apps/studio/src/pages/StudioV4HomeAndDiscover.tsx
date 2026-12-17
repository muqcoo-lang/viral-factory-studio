import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Bookmark,
  ChevronRight,
  Layers,
  Pause,
  Play,
  RefreshCw,
  Search,
  Sparkles,
  Star,
  Upload,
} from 'lucide-react';
import { api } from '../lib/api';

export interface PrefillDraftPayload {
  title: string;
  subtitle?: string;
  summary: string;
  selectedHook?: string;
  trendId?: string;
  category?: string;
  format: 'SINGLE' | 'STORY_EPISODE';
  targetDurationSec?: number;
}

function fmtDuration(sec?: number | null): string {
  if (!sec || !Number.isFinite(sec)) return '00:40';
  const total = Math.max(0, Math.round(sec));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

/* ==========================================================================
   PROJECT CARD WITH MEASURED HOVER <= 3% & SILENT AUTO-PREVIEW VIDEO
   ========================================================================== */
const CinemaProjectCard: React.FC<{
  item: any;
  onOpen: (projectRef: string, triggerEl?: HTMLElement | null) => void;
}> = ({ item, onOpen }) => {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [previewPlaying, setPreviewPlaying] = useState(false);

  const handleEnter = () => {
    const v = videoRef.current;
    if (!v || !item.video_url) return;
    v.muted = true;
    v.currentTime = 0;
    const p = v.play();
    if (p && typeof p.then === 'function') {
      p.then(() => setPreviewPlaying(true)).catch(() => setPreviewPlaying(false));
    }
  };

  const handleLeave = () => {
    const v = videoRef.current;
    setPreviewPlaying(false);
    if (v) {
      v.pause();
      try {
        v.currentTime = 0;
      } catch {
        // ignore seek reset errors
      }
    }
  };

  const tags = [
    item.content_type === 'STORY_EPISODE' ? 'Hikâye' : 'Belgesel',
    item.category ? String(item.category).charAt(0).toUpperCase() + String(item.category).slice(1) : 'Sinema',
    item.version_count > 1 ? `v${item.version} (${item.version_count} sürüm)` : '1080p',
  ].join(' · ');

  return (
    <button
      type="button"
      className="vf4-project-card"
      data-testid={`project-card-${item.id}`}
      onMouseEnter={handleEnter}
      onMouseLeave={handleLeave}
      onFocus={handleEnter}
      onBlur={handleLeave}
      onClick={(e) => onOpen(item.id, e.currentTarget)}
    >
      <div className="vf4-card-thumb-wrap">
        {item.selected_cover_url || item.banner_url ? (
          <img
            src={item.selected_cover_url || item.banner_url}
            alt={item.title}
            className="vf4-card-thumb"
            loading="lazy"
          />
        ) : (
          <div
            className="vf4-card-thumb"
            style={{
              background: 'linear-gradient(135deg, #172030 0%, #0d111a 100%)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: 'var(--vf4-ink-muted)',
              fontSize: '0.82rem',
            }}
          >
            Önizleme hazırlanıyor
          </div>
        )}
        {item.video_url && (
          <video
            ref={videoRef}
            src={item.video_url}
            muted
            loop
            playsInline
            preload="none"
            className={`vf4-card-video-preview ${previewPlaying ? 'playing' : ''}`}
            aria-hidden="true"
          />
        )}
        <span className="vf4-duration-pill">{fmtDuration(item.duration_sec)}</span>
      </div>
      <div className="vf4-card-title" title={item.title}>
        {item.title}
      </div>
      <div className="vf4-card-meta">{tags}</div>
    </button>
  );
};

/* ==========================================================================
   HOME VIEW (EXACT 01.PNG CINEMA HERO + SON PROJELER + ÜRETİM KUYRUĞU)
   ========================================================================== */
export const CinemaHomeView: React.FC<{
  onOpenEditor: (projectRef: string, triggerEl?: HTMLElement | null) => void;
  onOpenProjects: () => void;
  onOpenQueue: (jobId?: string) => void;
  onOpenCreate: () => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ onOpenEditor, onOpenProjects, onOpenQueue, onOpenCreate, notify }) => {
  const [bundles, setBundles] = useState<any[]>([]);
  const [storyEp, setStoryEp] = useState<any | null>(null);
  const [jobs, setJobs] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);

  const loadHome = useCallback(async () => {
    try {
      const [bRes, jRes, sRes] = await Promise.allSettled([
        api.listBundles('ALL', true),
        api.getJobs(),
        api.getStorySeries(),
      ]);
      if (bRes.status === 'fulfilled') {
        setBundles(bRes.value.project_groups || bRes.value.bundles || []);
      }
      if (jRes.status === 'fulfilled') {
        setJobs(jRes.value.data || []);
      }
      if (sRes.status === 'fulfilled') {
        const seriesList = sRes.value.data || [];
        const firstSeries = seriesList[0];
        if (firstSeries && firstSeries.episodes?.length) {
          setStoryEp({
            seriesTitle: firstSeries.title,
            premise: firstSeries.premise,
            episode: firstSeries.episodes[0],
          });
        }
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadHome();
    const timer = window.setInterval(loadHome, 6000);
    return () => window.clearInterval(timer);
  }, [loadHome]);

  const realBundles = bundles.filter(
    (b) =>
      b.content_type !== 'MANUAL_UPLOAD' &&
      !String(b.title || '').toLowerCase().includes('sentetik'),
  );
  const showcaseBundles = realBundles.length >= 2 ? realBundles : bundles;
  const storyBundle = showcaseBundles.find((b) => b.content_type === 'STORY_EPISODE' && (b.selected_cover_url || b.banner_url));
  const heroBundle = storyBundle || showcaseBundles[0] || null;
  const heroTitle = heroBundle?.title || storyEp?.seriesTitle || 'Kayıp Frekans';
  const heroEyebrow =
    heroBundle?.content_type === 'STORY_EPISODE'
      ? `HİKÂYE / BÖLÜM ${String(storyEp?.episode?.episode_number || 1).padStart(2, '0')}`
      : `${String(heroBundle?.category || 'SİNEMA').toUpperCase()} / STÜDYO 4.0`;
  const heroSubtitle =
    heroBundle?.provenance?.subtitle ||
    heroBundle?.summary ||
    storyEp?.premise ||
    'Konuya özgü 3B sahneler, doğal Türkçe seslendirme ve akıcı sinema kurgusu.';
  const heroImage =
    heroBundle?.selected_cover_url ||
    heroBundle?.banner_url ||
    (storyEp?.episode?.output_video_path && storyEp?.episode?.id
      ? `/api/v1/story/episodes/${storyEp.episode.id}/media/poster`
      : '') ||
    '';
  const heroTargetRef = heroBundle?.id || storyEp?.episode?.id || '';

  // Display 3 distinct cinema projects in the 01.png bottom-left 3-card shelf
  const recentCards = showcaseBundles.filter((b) => b.id !== heroBundle?.id).slice(0, 3);
  const displayCards = recentCards.length >= 3 ? recentCards : showcaseBundles.slice(0, 3);

  // Active & queued jobs for the 01.png bottom-right glass card
  const activeOrQueued = jobs.filter((j) =>
    ['RUNNING', 'LEASED', 'QUEUED', 'PAUSED', 'PAUSE_REQUESTED'].includes(j.status),
  );
  const queuePreview = (activeOrQueued.length > 0 ? activeOrQueued : jobs).slice(0, 3);

  const togglePause = async (e: React.MouseEvent, job: any) => {
    e.stopPropagation();
    try {
      if (job.status === 'PAUSED') {
        await api.resumeJob(job.id);
        notify('İş yeniden sıraya alındı.', 'ok');
      } else {
        await api.pauseJob(job.id);
        notify('Duraklatma isteği gönderildi.', 'info');
      }
      loadHome();
    } catch (err: any) {
      notify(err?.message || 'Durum güncellenemedi', 'error');
    }
  };

  return (
    <div data-testid="vf4-home-view">
      {/* FULL-BLEED CINEMA HERO (EXACT 01.PNG) */}
      <section className="vf4-hero" aria-label="Öne çıkan proje">
        {heroImage ? (
          <img src={heroImage} alt="" className="vf4-hero-media" />
        ) : (
          <div
            className="vf4-hero-media"
            style={{
              background:
                'radial-gradient(circle at 72% 32%, rgba(229,169,76,0.28) 0%, rgba(18,32,48,0.68) 42%, #08090C 100%)',
            }}
          />
        )}
        <div className="vf4-hero-scrim" aria-hidden="true" />
        <div className="vf4-hero-content">
          <div className="vf4-eyebrow">{heroEyebrow}</div>
          <h1 className="vf4-hero-title">{heroTitle}</h1>
          <p className="vf4-hero-sub">{heroSubtitle}</p>
          <div className="vf4-hero-actions">
            <button
              type="button"
              className="vf4-btn-primary"
              data-testid="hero-continue-btn"
              onClick={(e) => {
                if (heroTargetRef) onOpenEditor(heroTargetRef, e.currentTarget);
                else onOpenCreate();
              }}
            >
              <Play size={16} fill="currentColor" aria-hidden="true" />
              <span>Devam et</span>
            </button>
            <button
              type="button"
              className="vf4-btn-glass"
              data-testid="hero-scenes-btn"
              onClick={(e) => {
                if (heroTargetRef) onOpenEditor(heroTargetRef, e.currentTarget);
                else onOpenProjects();
              }}
            >
              <Layers size={16} aria-hidden="true" />
              <span>Sahneler</span>
            </button>
          </div>
        </div>
      </section>

      {/* LOWER TWO-COLUMN SPLIT (SON PROJELER + ÜRETİM KUYRUĞU) */}
      <section className="vf4-home-lower">
        <div>
          <div className="vf4-section-head">
            <h2 className="vf4-section-title">Son projeler</h2>
            <button type="button" className="vf4-link-btn" onClick={onOpenProjects}>
              <span>Tümü</span>
              <ChevronRight size={16} aria-hidden="true" />
            </button>
          </div>
          {loading && displayCards.length === 0 ? (
            <div className="vf4-cards-3">
              {[0, 1, 2].map((i) => (
                <div key={i} className="vf4-glass-card" style={{ height: 180, opacity: 0.45 }} />
              ))}
            </div>
          ) : displayCards.length === 0 ? (
            <div className="vf4-glass-card" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 16 }}>
              <div>
                <strong>Henüz tamamlanmış proje yok</strong>
                <p style={{ margin: '6px 0 0', color: 'var(--vf4-ink-2)', fontSize: '0.88rem' }}>
                  Yeni bir konudan 3B video üretin veya kendi videonuzu yükleyin.
                </p>
              </div>
              <button type="button" className="vf4-btn-primary sm" onClick={onOpenCreate}>
                Yeni video başlat
              </button>
            </div>
          ) : (
            <div className="vf4-cards-3">
              {displayCards.map((item) => (
                <CinemaProjectCard key={item.id} item={item} onOpen={onOpenEditor} />
              ))}
            </div>
          )}
        </div>

        {/* COMPACT GLASS QUEUE PANEL (EXACT 01.PNG RIGHT CARD) */}
        <aside className="vf4-glass-card" aria-label="Üretim kuyruğu">
          <div className="vf4-section-head" style={{ marginBottom: 4 }}>
            <h2 className="vf4-section-title" style={{ fontSize: '1.22rem' }}>
              Üretim kuyruğu
            </h2>
            <button type="button" className="vf4-link-btn" onClick={() => onOpenQueue()}>
              <span>Aç</span>
              <ChevronRight size={15} aria-hidden="true" />
            </button>
          </div>

          {queuePreview.length === 0 ? (
            <div style={{ paddingTop: 14, color: 'var(--vf4-ink-2)', fontSize: '0.88rem' }}>
              Kuyruk şu an boş. Tek GPU disipliniyle yeni üretim başlatabilirsiniz.
            </div>
          ) : (
            queuePreview.map((job) => {
              const isRunning = job.status === 'RUNNING' || job.status === 'LEASED';
              const isPaused = job.status === 'PAUSED';
              const isQueued = job.status === 'QUEUED';
              return (
                <div
                  key={job.id}
                  className="vf4-queue-mini-row"
                  style={{ cursor: 'pointer' }}
                  onClick={() => onOpenQueue(job.id)}
                  role="button"
                  tabIndex={0}
                  onKeyDown={(e) => e.key === 'Enter' && onOpenQueue(job.id)}
                >
                  {job.thumbnail_url ? (
                    <img src={job.thumbnail_url} alt="" className="vf4-queue-thumb" />
                  ) : (
                    <div
                      className="vf4-queue-thumb"
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        color: 'var(--vf4-ice)',
                        fontSize: '0.72rem',
                        fontWeight: 700,
                      }}
                    >
                      {job.queue_position ? `#${job.queue_position}` : '3B'}
                    </div>
                  )}
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontWeight: 600, fontSize: '0.94rem', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {job.title}
                    </div>
                    <div style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)', marginTop: 2 }}>
                      {isRunning ? job.current_stage : job.status_label_tr}
                    </div>
                    {(isRunning || job.progress_pct > 0) && (
                      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 7 }}>
                        <div className="vf4-progress-track">
                          <div className="vf4-progress-fill" style={{ width: `${Math.min(100, job.progress_pct || 0)}%` }} />
                        </div>
                        <span style={{ fontSize: '0.76rem', color: 'var(--vf4-ink-2)', fontVariantNumeric: 'tabular-nums' }}>
                          {Math.round(job.progress_pct || 0)}%
                        </span>
                      </div>
                    )}
                  </div>
                  {(isRunning || isQueued || isPaused) && (
                    <button
                      type="button"
                      className="vf4-icon-circle"
                      style={{ border: '1px solid var(--vf4-border)', width: 34, height: 34 }}
                      aria-label={isPaused ? 'İşi devam ettir' : 'İşi duraklat'}
                      onClick={(e) => togglePause(e, job)}
                    >
                      {isPaused ? <Play size={14} /> : <Pause size={14} />}
                    </button>
                  )}
                </div>
              );
            })
          )}
        </aside>
      </section>
    </div>
  );
};

/* ==========================================================================
   KEŞFET / TREND RADARI (02.PNG TOP-LEFT + P0-3 11 CATEGORIES + 5 HOOKS)
   ========================================================================== */
const ALL_11_CATS: Array<{ key: string; label: string }> = [
  { key: 'ALL', label: 'Tümü' },
  { key: 'bilim', label: 'Bilim' },
  { key: 'uzay', label: 'Uzay' },
  { key: 'teknoloji', label: 'Teknoloji' },
  { key: 'tarih', label: 'Tarih' },
  { key: 'doğa', label: 'Doğa' },
  { key: 'gizem', label: 'Gizem' },
  { key: 'spor', label: 'Spor' },
  { key: 'sinema', label: 'Sinema' },
  { key: 'oyun', label: 'Oyun' },
  { key: 'gündem', label: 'Gündem' },
  { key: 'diğer', label: 'Diğer' },
];

export const TrendRadarV4View: React.FC<{
  onDraftPrepared: (draft: PrefillDraftPayload) => void;
  onJobQueued: (jobId: string, title: string) => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ onDraftPrepared, onJobQueued, notify }) => {
  const [candidates, setCandidates] = useState<any[]>([]);
  const [evergreen, setEvergreen] = useState<any[]>([]);
  const [sources, setSources] = useState<any[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedApproachIdx, setSelectedApproachIdx] = useState(0);
  const [editableHook, setEditableHook] = useState('');
  const [loading, setLoading] = useState(true);
  const [fetchingLive, setFetchingLive] = useState(false);
  const [scanReport, setScanReport] = useState('');
  const scanLock = useRef(false);
  const autoScanDoneRef = useRef(false);
  const [regenBusyId, setRegenBusyId] = useState<string | null>(null);

  // Persistent filter states
  const [category, setCategory] = useState('ALL');
  const [region, setRegion] = useState('TR');
  const [language, setLanguage] = useState('ALL');
  const [timeWindow, setTimeWindow] = useState('24h');
  const [direction, setDirection] = useState('ALL');
  const [favoriteOnly, setFavoriteOnly] = useState(false);
  const [watchlistOnly, setWatchlistOnly] = useState(false);
  const [q, setQ] = useState('');
  const [importOpen, setImportOpen] = useState(false);
  const [importTitle, setImportTitle] = useState('');
  const [importUrl, setImportUrl] = useState('');

  const loadRadar = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getTrendRadar({
        category,
        region,
        language,
        time_window: timeWindow,
        trend_direction: direction,
        favorite_only: favoriteOnly,
        watchlist_only: watchlistOnly,
        q,
      });
      const list = (res.candidates || []).slice().sort((a:any,b:any)=>{
        const score=(c:any)=>Number(!!c.summary && c.summary.length>22 && !/Wikipedia görüntülenme|günlük arama trendi/i.test(c.summary));
        return score(b)-score(a);
      });
      setCandidates(list);
      setEvergreen(res.evergreen_ideas || []);
      setSources(res.sources || []);
      setSelectedId((prev) => (prev && list.some((c: any) => c.id === prev) ? prev : list[0]?.id || null));
    } catch (err: any) {
      notify(err?.message || 'Trend verisi alınamadı', 'error');
    } finally {
      setLoading(false);
    }
  }, [category, region, language, timeWindow, direction, favoriteOnly, watchlistOnly, q, notify]);

  useEffect(() => {
    loadRadar();
  }, [loadRadar]);

  const selected = candidates.find((c) => c.id === selectedId) || candidates[0] || null;
  const allApproaches: any[] = selected?.approaches || selected?.angles || [];
  const llmApproaches = allApproaches.filter((a: any) => a.generator_mode === 'local_llm');
  const approaches: any[] = llmApproaches.length > 0 ? llmApproaches : allApproaches;

  useEffect(() => {
    setSelectedApproachIdx(0);
    const allAps: any[] = selected?.approaches || selected?.angles || [];
    const llmAps = allAps.filter((a: any) => a.generator_mode === 'local_llm');
    const first = (llmAps.length > 0 ? llmAps : allAps)[0];
    setEditableHook(first?.opening_spoken_line || first?.hook_tr || '');
  }, [selected?.id, selected?.generator_mode]);

  const selectApproach = (idx: number) => {
    setSelectedApproachIdx(idx);
    const ap = approaches[idx];
    if (ap) setEditableHook(ap.opening_spoken_line || ap.hook_tr || '');
  };

  const handleFetchLive = async () => {
    if (scanLock.current) return;
    scanLock.current = true;
    setFetchingLive(true);
    try {
      const targetRegions = region === 'ALL' ? ['TR', 'GLOBAL'] : [region];
      const res = await api.fetchLiveTrends(targetRegions, true);
      const report = (res.sources || [])
        .map((s: any) => `${s.source_name} · ${s.status === 'LIVE_OK' ? `${s.item_count} kayıt` : s.status}`)
        .join(' | ');
      const filteredCount = Number(res.filtered_noise_count || 0);
      setScanReport(
        `${new Date().toLocaleTimeString('tr-TR')} · ${res.candidates_updated || 0} konu` +
          (filteredCount > 0 ? ` (${filteredCount} katalog/spam elendi)` : '') +
          (report ? ` · ${report}` : ''),
      );
      if (res.live_sources_ok > 0) sessionStorage.setItem('vf-radar-' + region, String(Date.now()));
      notify(`${res.candidates_updated || 0} güncel konu yenilendi.`, res.candidates_updated ? 'ok' : 'info');
      await loadRadar();
    } catch (err: any) {
      notify(err?.message || 'Canlı tarama hatası', 'error');
    } finally {
      scanLock.current = false;
      setFetchingLive(false);
    }
  };

  const latestScan = useRef(handleFetchLive);
  latestScan.current = handleFetchLive;
  useEffect(() => {
    const scan = () => {
      if (
        document.visibilityState === 'visible' &&
        Date.now() - Number(sessionStorage.getItem('vf-radar-' + region) || 0) > 15 * 60 * 1000
      ) {
        void latestScan.current();
      }
    };
    scan();
    const timer = window.setInterval(scan, 15 * 60 * 1000);
    return () => window.clearInterval(timer);
  }, [region]);

  useEffect(() => {
    if (
      !loading &&
      !autoScanDoneRef.current &&
      candidates.length === 0 &&
      sources.length > 0 &&
      !q.trim() &&
      !favoriteOnly &&
      !watchlistOnly &&
      timeWindow === '24h'
    ) {
      autoScanDoneRef.current = true;
      void latestScan.current();
    }
  }, [loading, candidates.length, sources.length, q, favoriteOnly, watchlistOnly, timeWindow]);

  const handleRegenerateHooks = async () => {
    if (!selected || regenBusyId) return;
    const targetId = selected.id;
    setRegenBusyId(targetId);
    try {
      const updated = await api.regenerateTrendHooks(targetId);
      setCandidates((prev) => prev.map((c) => (c.id === updated.id ? updated : c)));
      const first = (updated.approaches || [])[0];
      if (first) setEditableHook(first.opening_spoken_line || '');
      const isLlm = updated.generator_mode === 'local_llm' || first?.generator_mode === 'local_llm';
      notify(
        isLlm
          ? `Yerel AI (${updated.llm_model || 'Lemonade LLM'}) bu habere özel ${updated.approaches?.length || 0} Türkçe açılış üretti ve önbelleğe kaydetti.`
          : '5 yeni özgün anlatı yaklaşımı üretildi (yerel LLM meşgul/kapalı olduğu için hızlı yapısal mod kullanıldı).',
        'ok',
      );
    } catch (err: any) {
      notify(err?.message || 'Yaklaşımlar yenilenemedi', 'error');
    } finally {
      setRegenBusyId((cur) => (cur === targetId ? null : cur));
    }
  };

  const handlePatch = async (candId: string, patch: Record<string, unknown>) => {
    try {
      const updated = await api.patchTrendCandidate(candId, patch);
      setCandidates((prev) => prev.map((c) => (c.id === updated.id ? updated : c)));
    } catch (err: any) {
      notify(err?.message || 'Güncelleme başarısız', 'error');
    }
  };

  const handlePrepareDraft = () => {
    if (!selected) return;
    const ap = approaches[selectedApproachIdx] || {};
    onDraftPrepared({
      title: selected.title || selected.display_title_tr,
      subtitle: selected.display_title_tr || selected.summary?.slice(0, 140),
      summary: selected.summary || '',
      selectedHook: editableHook || ap.opening_spoken_line || '',
      trendId: selected.id,
      category: selected.category,
      format: ap.format === 'STORY_EPISODE' ? 'STORY_EPISODE' : 'SINGLE',
      targetDurationSec: ap.target_duration_sec || 45,
    });
    notify('Taslak hazır · Üretim formuna aktarıldı (henüz sıraya alınmadı).', 'info');
  };

  const handleImport = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await api.importManualTrends({ title: importTitle, url: importUrl || undefined, region: 'TR', language: 'tr' });
      setImportTitle('');
      setImportUrl('');
      setImportOpen(false);
      notify('Konu manuel olarak trend radarına eklendi.', 'ok');
      await loadRadar();
    } catch (err: any) {
      notify(err?.message || 'İçe aktarım hatası', 'error');
    }
  };

  return (
    <div className="vf4-page" data-testid="vf4-discover-view">
      <div className="vf4-page-header">
        <div>
          <h1 className="vf4-page-title">Trend Radarı</h1>
          <p className="vf4-page-sub">Bir haber seç, kaynak özetini incele ve açılışını taslağa aktar.</p>
        </div>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <button type="button" className="vf4-btn-glass sm" onClick={() => setImportOpen((v) => !v)}>
            <Upload size={14} aria-hidden="true" />
            <span>URL / Konu Ekle</span>
          </button>
          <button type="button" className="vf4-btn-primary sm" onClick={handleFetchLive} disabled={fetchingLive}>
            <RefreshCw size={14} aria-hidden="true" />
            <span>{fetchingLive ? 'Taranıyor...' : 'Canlı Yenile'}</span>
          </button>
        </div>
      </div>

      {scanReport && <p role="status">{scanReport}</p>}
      {importOpen && (
        <form onSubmit={handleImport} className="vf4-glass-card" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr auto', gap: 12, alignItems: 'end' }}>
          <div>
            <label style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)' }}>Konu Başlığı</label>
            <input className="vf4-input" value={importTitle} onChange={(e) => setImportTitle(e.target.value)} placeholder="Örn: Güneş Tutulması" required />
          </div>
          <div>
            <label style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)' }}>HTTPS Kaynak URL (isteğe bağlı)</label>
            <input className="vf4-input" value={importUrl} onChange={(e) => setImportUrl(e.target.value)} placeholder="https://..." />
          </div>
          <button type="submit" className="vf4-btn-primary sm">Ekle</button>
        </form>
      )}

      {/* 11 PRIMARY CATEGORY PILLS (02.PNG TOP-LEFT) */}
      <div className="vf4-pill-bar" role="tablist" aria-label="Trend kategorileri">
        {ALL_11_CATS.map((c) => (
          <button
            key={c.key}
            type="button"
            role="tab"
            aria-selected={category === c.key}
            className={`vf4-pill ${category === c.key ? 'active' : ''}`}
            onClick={() => setCategory(c.key)}
          >
            {c.label}
          </button>
        ))}
      </div>

      {/* PERSISTENT FILTER STRIP */}
      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
        <div style={{ position: 'relative', flex: '1 1 220px', maxWidth: 300 }}>
          <Search size={14} style={{ position: 'absolute', left: 12, top: 13, color: 'var(--vf4-ink-muted)' }} aria-hidden="true" />
          <input
            className="vf4-input"
            style={{ paddingLeft: 34 }}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Konu veya kaynak ara..."
            aria-label="Trend ara"
          />
        </div>
        <select className="vf4-select" style={{ width: 'auto' }} value={region} onChange={(e) => setRegion(e.target.value)} aria-label="Bölge">
          <option value="ALL">Tüm Bölgeler</option>
          <option value="TR">Türkiye (TR)</option>
          <option value="GLOBAL">Global</option>
          <option value="US">ABD (US)</option>
        </select>
        <select className="vf4-select" style={{ width: 'auto' }} value={language} onChange={(e) => setLanguage(e.target.value)} aria-label="Dil">
          <option value="ALL">Tüm Diller</option>
          <option value="tr">Türkçe</option>
          <option value="en">İngilizce</option>
        </select>
        <select className="vf4-select" style={{ width: 'auto' }} value={timeWindow} onChange={(e) => setTimeWindow(e.target.value)} aria-label="Zaman aralığı">
          <option value="ALL">Tüm Zamanlar</option>
          <option value="1h">Son 1 saat</option>
          <option value="6h">Son 6 saat</option>
          <option value="24h">Son 24 saat</option>
          <option value="7d">Son 7 gün</option>
        </select>
        <select className="vf4-select" style={{ width: 'auto' }} value={direction} onChange={(e) => setDirection(e.target.value)} aria-label="Trend yönü">
          <option value="ALL">Tüm Yönler</option>
          <option value="yükselen">Yükselen</option>
          <option value="zirvede">Zirvede</option>
          <option value="düşen">Düşen</option>
          <option value="bilinmiyor">İlk Gözlem (Bilinmiyor)</option>
        </select>
        <button type="button" className={`vf4-pill ${favoriteOnly ? 'active' : ''}`} onClick={() => setFavoriteOnly((v) => !v)}>
          <Star size={13} aria-hidden="true" /> Favoriler
        </button>
        <button type="button" className={`vf4-pill ${watchlistOnly ? 'active' : ''}`} onClick={() => setWatchlistOnly((v) => !v)}>
          <Bookmark size={13} aria-hidden="true" /> İzleme
        </button>
      </div>

      {/* MAIN 02.PNG SPLIT: FEATURED TOPICS GRID (LEFT) + HOOK INSPECTOR (RIGHT) */}
      <div className="vf4-split-radar">
        <div>
          <div className="vf4-section-head">
            <h2 className="vf4-section-title" style={{ fontSize: '1.15rem' }}>
              Öne çıkan konular ({candidates.length})
            </h2>
            <span style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-muted)' }}>
              {sources.filter((s) => s.status === 'live_ok').length}/{sources.length} canlı kaynak doğrulandı
            </span>
          </div>

          {loading ? (
            <div className="vf4-glass-card" style={{ color: 'var(--vf4-ink-2)' }}>Konular yükleniyor...</div>
          ) : candidates.length === 0 ? (
            <div className="vf4-glass-card">
              <p style={{ margin: 0, color: 'var(--vf4-ink-2)' }}>
                Seçili filtrelerle eşleşen canlı konu bulunamadı. "Canlı Yenile" ile kaynakları tarayabilir veya aşağıdan çevrimdışı kalıcı fikir seçebilirsiniz.
              </p>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 14 }}>
                {evergreen.map((ev) => (
                  <button
                    key={ev.id}
                    type="button"
                    className="vf4-btn-glass sm"
                    onClick={() =>
                      onDraftPrepared({
                        title: ev.title,
                        summary: ev.note,
                        category: ev.category,
                        format: ev.recommended_format,
                      })
                    }
                  >
                    {ev.title}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(220px, 1fr))', gap: 16 }}>
              {candidates.map((c) => {
                const isSel = selected?.id === c.id;
                return (
                  <div
                    key={c.id}
                    className={`vf4-selectable-row ${isSel ? 'selected' : ''}`}
                    style={{ padding: 14, display: 'flex', flexDirection: 'column', gap: 10 }}
                    onClick={() => setSelectedId(c.id)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => e.key === 'Enter' && setSelectedId(c.id)}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                      <span className="vf4-eyebrow" style={{ fontSize: '0.68rem', letterSpacing: '0.12em' }}>
                        {c.category_label_tr || c.category} · {c.region}
                      </span>
                      <div style={{ display: 'flex', gap: 4 }}>
                        <button
                          type="button"
                          className="vf4-icon-circle"
                          style={{ width: 26, height: 26 }}
                          aria-label="Favorilere ekle"
                          onClick={(e) => {
                            e.stopPropagation();
                            handlePatch(c.id, { favorite: !c.favorite });
                          }}
                        >
                          <Star size={13} fill={c.favorite ? 'var(--vf4-amber)' : 'none'} color={c.favorite ? 'var(--vf4-amber)' : 'currentColor'} />
                        </button>
                        <button
                          type="button"
                          className="vf4-icon-circle"
                          style={{ width: 26, height: 26 }}
                          aria-label="İzleme listesine ekle"
                          onClick={(e) => {
                            e.stopPropagation();
                            handlePatch(c.id, { watchlist: !c.watchlist });
                          }}
                        >
                          <Bookmark size={13} fill={c.watchlist ? 'var(--vf4-ice)' : 'none'} color={c.watchlist ? 'var(--vf4-ice)' : 'currentColor'} />
                        </button>
                      </div>
                    </div>
                    <div style={{ fontWeight: 650, fontSize: '0.98rem', lineHeight: 1.32, color: 'var(--vf4-ink)' }}>
                      {c.display_title_tr || c.title}
                    </div>
                    <div style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)', lineHeight: 1.4, display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
                      {c.summary}
                    </div>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 'auto', fontSize: '0.74rem', color: 'var(--vf4-ink-muted)' }}>
                      <span>
                        {c.source_name}
                        {c.generator_mode === 'local_llm' ? ' · AI' : ''}
                      </span>
                      <span style={{ color: 'var(--vf4-ice)', fontWeight: 600 }}>
                        {c.trend_direction === 'bilinmiyor' ? 'İlk gözlem' : c.trend_direction} · {Math.round(c.opportunity_score)}p
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* RIGHT INSPECTOR PANEL (02.PNG TOP-LEFT RIGHT CARD: >=5 HOOKS + EDIT + ENQUEUE) */}
        <aside className="vf4-glass-card" aria-label="Konu kancası seçici">
          {!selected ? (
            <div style={{ color: 'var(--vf4-ink-2)' }}>İncelemek için soldan bir konu seçin.</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 10 }}>
                <div>
                  <div className="vf4-eyebrow" style={{ fontSize: '0.7rem' }}>
                    {selected.source_name} · Güven %{Math.round((selected.confidence || 0.5) * 100)} ·{' '}
                    {selected.generator_mode === 'local_llm' ? 'Yerel model' : 'Kaynak verisi'}
                  </div>
                  <h3 style={{ margin: '6px 0 0', fontSize: '1.2rem', lineHeight: 1.26, color: 'var(--vf4-ink)' }}>
                    {selected.display_title_tr || selected.title}
                  </h3>
                  {selected.llm_title_tr && selected.llm_title_tr !== selected.title && (
                    <div style={{ fontSize: '0.74rem', color: 'var(--vf4-ink-muted)', marginTop: 3 }}>Kaynak başlık: {selected.title}</div>
                  )}
                </div>
                <select
                  className="vf4-select"
                  style={{ width: 122, padding: '6px 8px', fontSize: '0.78rem' }}
                  value={selected.category}
                  aria-label="Kategoriyi elle düzelt"
                  onChange={(e) => handlePatch(selected.id, { category: e.target.value })}
                >
                  {ALL_11_CATS.filter((x) => x.key !== 'ALL').map((c) => (
                    <option key={c.key} value={c.key}>{c.label}</option>
                  ))}
                </select>
              </div>

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <strong style={{ fontSize: '0.9rem', color: 'var(--vf4-ink)' }}>Konu kancası seç ({approaches.length} yaklaşım)</strong>
                <button
                  type="button"
                  className="vf4-btn-glass sm"
                  style={{ height: 30, padding: '0 11px', fontSize: '0.76rem', borderColor: 'var(--vf4-amber-ring)', color: 'var(--vf4-amber)' }}
                  disabled={Boolean(regenBusyId)}
                  onClick={handleRegenerateHooks}
                  data-testid="trend-ai-regen-btn"
                >
                  <Sparkles size={13} aria-hidden="true" />
                  <span>{regenBusyId === selected.id ? 'AI yazıyor (~20 sn)...' : 'AI ile Özgün Kanca Üret'}</span>
                </button>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {!approaches.length && (
                  <p style={{ fontSize: 13, color: 'var(--vf4-ink-2)' }}>
                    Bu konu için kanca listesi henüz oluşmadı; üstteki "AI ile Özgün Kanca Üret" düğmesine basın.
                  </p>
                )}
                {approaches.map((ap, idx) => (
                  <button
                    key={ap.approach_id || idx}
                    type="button"
                    className={`vf4-selectable-row ${selectedApproachIdx === idx ? 'selected' : ''}`}
                    style={{ textAlign: 'left', padding: '10px 12px', color: 'var(--vf4-ink)' }}
                    onClick={() => selectApproach(idx)}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.72rem', color: 'var(--vf4-amber)', fontWeight: 650 }}>
                      <span>{ap.style_label_tr || `Yaklaşım ${idx + 1}`}</span>
                      <span>{ap.target_duration_sec || 45} sn</span>
                    </div>
                    <div style={{ fontSize: '0.88rem', fontWeight: 650, marginTop: 4, color: 'var(--vf4-ink)', lineHeight: 1.32 }}>
                      {ap.title || ap.title_tr}
                    </div>
                    <div style={{ fontSize: '0.79rem', color: 'var(--vf4-ink-2)', marginTop: 4, lineHeight: 1.42 }}>
                      “{ap.opening_spoken_line || ap.hook_tr}”
                    </div>
                  </button>
                ))}
              </div>

              <div>
                <label htmlFor="vf4-hook-editor" style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)', display: 'block', marginBottom: 5 }}>
                  Açılış cümlesi (üretim öncesi düzenleyebilirsiniz)
                </label>
                <textarea
                  id="vf4-hook-editor"
                  className="vf4-textarea"
                  rows={3}
                  value={editableHook}
                  onChange={(e) => setEditableHook(e.target.value)}
                />
                {approaches[selectedApproachIdx]?.first_visual && (
                  <div style={{ fontSize: '0.76rem', color: 'var(--vf4-ink-muted)', marginTop: 6 }}>
                    İlk sahne görseli: {approaches[selectedApproachIdx].first_visual}
                  </div>
                )}
              </div>

              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                <button type="button" className="vf4-btn-primary sm" onClick={handlePrepareDraft} data-testid="trend-prepare-draft-btn">
                  Konuyu ve açılışı plana aktar
                </button>
              </div>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
};
