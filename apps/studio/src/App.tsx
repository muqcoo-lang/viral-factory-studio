import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Bell,
  BookOpen,
  Check,
  ChevronLeft,
  ChevronRight,
  Clapperboard,
  Cpu,
  Film,
  GitBranch,
  Layers,
  Lock,
  Mic,
  Newspaper,
  Pause,
  Play,
  Plus,
  Search,
  Settings,
  Sparkles,
  TrendingUp,
  Unlock,
  Upload,
  X,
} from 'lucide-react';
import { api, ensureSession, resetSessionCache } from './lib/api';
import { HardwareSetupWizardV7 } from './components/HardwareSetupWizardV7';
import { NewVideoPrefill, NewVideoWizardPage } from './pages/NewVideoWizardPage';
import { TopicVideo } from './pages/TopicVideo';
import { UnifiedSceneEditorV4View } from './pages/StudioV4QueueAndEditor';
import { AppleLibraryPage, LibraryFilterKey } from './pages/AppleLibraryPage';
import { CharacterLibraryPage } from './pages/CharacterLibraryPage';
import { ModelManagerV6Page } from './pages/ModelManagerV6Page';
import { ResourceMonitorV6Page } from './pages/ResourceMonitorV6Page';
import { ResearchRoomsV7 } from './pages/ResearchRoomsV7';
import { CartoonStudioV7 } from './pages/CartoonStudioV7';
import { ProductionStudioV7 } from './pages/ProductionStudioV7';
import { VoiceCatalogV7 } from './pages/VoiceCatalogV7';
import { QueueEditorQCV7 } from './pages/QueueEditorQCV7';
import { AIProvidersSettingsV7 } from './pages/AIProvidersSettingsV7';
import {
  AppleBrandVaultPage,
  AppleCalendarPublishPage,
  AppleCoverStudioPage,
  AppleHomePage,
  AppleStoryWorkspacePage,
} from './pages/AppleWorkspaces';

export type AppRouteKey =
  | 'trendler'
  | 'dizi'
  | 'cizgi-film'
  | 'interaktif'
  | 'diger-turler'
  | 'uretim'
  | 'ses'
  | 'kuyruk'
  | 'kutuphane'
  | 'ayarlar'
  // Preserved legacy deep-link routes
  | 'ana-sayfa'
  | 'yeni-video'
  | 'hikayeler'
  | 'karakterler'
  | 'modeller'
  | 'kaynaklar'
  | 'kapak'
  | 'takvim'
  | 'editor';

interface ParsedRoute {
  key: AppRouteKey;
  param?: string;
  legacyHint?: string;
}

interface ToastItem {
  id: number;
  msg: string;
  tone: 'ok' | 'error' | 'info';
  undo?: { label: string; onUndo: () => Promise<void> | void };
}

function parseHashRoute(): ParsedRoute {
  if (typeof window === 'undefined') return { key: 'trendler' };
  const raw = (window.location.hash || '').replace(/^#\/?/, '').trim();
  if (!raw) return { key: 'trendler' };
  const [seg, ...rest] = raw.split('/');
  const low = seg.toLowerCase();
  const param = rest.length ? decodeURIComponent(rest.join('/')) : undefined;

  if (low === 'ai-video' || low === '2d-animasyon' || low === '3d-animasyon' || low === 'gercekci-video' || low === 'fabrika') {
    return { key: 'uretim', param };
  }
  if (low === 'yayin' || low === 'otomasyon' || low === 'analiz') {
    return { key: 'kutuphane', legacyHint: low, param };
  }
  if (low === 'kasa') return { key: 'kutuphane', legacyHint: 'vault', param };
  if (low === 'hesaplar' || low === 'kanallar') return { key: 'ayarlar', legacyHint: low, param };

  const directKeys = new Set<AppRouteKey>([
    'trendler',
    'dizi',
    'cizgi-film',
    'interaktif',
    'diger-turler',
    'uretim',
    'ses',
    'kuyruk',
    'kutuphane',
    'ayarlar',
    'ana-sayfa',
    'yeni-video',
    'hikayeler',
    'karakterler',
    'modeller',
    'kaynaklar',
    'kapak',
    'takvim',
    'editor',
  ]);
  if (directKeys.has(low as AppRouteKey)) {
    return { key: low as AppRouteKey, param };
  }
  return { key: 'trendler' };
}

function postNativeMessage(payload: Record<string, unknown>): void {
  try {
    (window as any).chrome?.webview?.postMessage?.(payload);
  } catch {
    // Web browser mode without WebView2 host
  }
}

export const App: React.FC = () => {
  const initialParsed = useMemo(() => parseHashRoute(), []);
  const [route, setRoute] = useState<ParsedRoute>(initialParsed);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth < 860 : false,
  );
  const [themePref, setThemePref] = useState<'system' | 'dark' | 'light'>('system');

  // Contextual sub-states
  const [libSection, setLibSection] = useState<'library' | 'publish' | 'covers'>(() =>
    initialParsed.legacyHint === 'yayin' || initialParsed.legacyHint === 'otomasyon' || initialParsed.legacyHint === 'analiz'
      ? 'publish'
      : initialParsed.legacyHint === 'vault'
      ? 'covers'
      : 'library',
  );
  const [libFilter, setLibFilter] = useState<LibraryFilterKey>('ALL');
  const [calSub, setCalSub] = useState<'calendar' | 'publish' | 'automation' | 'analytics'>('publish');
  const [coverSub, setCoverSub] = useState<'cover' | 'vault'>('cover');
  const [storySubView, setStorySubView] = useState<'studio' | 'timeline'>('studio');
  const [selectedStoryEpId, setSelectedStoryEpId] = useState('');

  // Shared v7 transfer draft from Research Rooms -> Production Studio
  const [transferDraft, setTransferDraft] = useState<any | null>(null);
  const [newVideoPrefill, setNewVideoPrefill] = useState<NewVideoPrefill | null>(null);
  const [selectedQueueJobId, setSelectedQueueJobId] = useState<string | null>(initialParsed.param || null);
  const [editorReturnRoute, setEditorReturnRoute] = useState<AppRouteKey>('kutuphane');
  const [inspectorOpenOnLib, setInspectorOpenOnLib] = useState(false);

  // Live Hardware Telemetry + Active Job + Stops
  const [hardwareLive, setHardwareLive] = useState<any | null>(null);
  const [stops, setStops] = useState<any | null>(null);
  const [libraryCounts, setLibraryCounts] = useState<{ active: number; total: number }>({ active: 0, total: 0 });
  const prevActiveJobIdRef = useRef<string | null>(null);

  // First-Run Hardware Setup Wizard + Modals
  const [wizardOpen, setWizardOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchRes, setSearchRes] = useState<any | null>(null);
  const [notifOpen, setNotifOpen] = useState(false);
  const [notifications, setNotifications] = useState<{ unread_count: number; items: any[] }>({ unread_count: 0, items: [] });

  // Manual Upload Modal
  const [uploadOpen, setUploadOpen] = useState(false);
  const [uploadTitle, setUploadTitle] = useState('');
  const [uploadSub, setUploadSub] = useState('Manuel yüklenen video içeriği');
  const [uploadTranscode, setUploadTranscode] = useState(false);
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadBusy, setUploadBusy] = useState(false);

  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const notify = useCallback(
    (msg: string, tone: 'ok' | 'error' | 'info' = 'info', undo?: { label: string; onUndo: () => Promise<void> | void }) => {
      const id = Date.now() + Math.random();
      setToasts((prev) => [{ id, msg, tone, undo }, ...prev].slice(0, 4));
      window.setTimeout(() => {
        setToasts((prev) => prev.filter((t) => t.id !== id));
      }, 5200);
    },
    [],
  );

  // Sync HTML data-theme with Windows system theme
  useEffect(() => {
    const mq = window.matchMedia?.('(prefers-color-scheme: light)');
    const apply = () => {
      const resolved = themePref === 'system' ? (mq?.matches ? 'light' : 'dark') : themePref;
      document.documentElement.setAttribute('data-theme', resolved);
    };
    apply();
    mq?.addEventListener?.('change', apply);
    return () => mq?.removeEventListener?.('change', apply);
  }, [themePref]);

  // First-run onboarding check (opens Guided Hardware Setup Wizard on brand-new PCs only)
  useEffect(() => {
    let mounted = true;
    api
      .getV7Providers()
      .then((cfg) => {
        if (mounted && cfg && cfg.onboarding_completed === false) {
          const dismissed = typeof sessionStorage !== 'undefined' && sessionStorage.getItem('vf7_wizard_dismissed') === '1';
          if (!dismissed) setWizardOpen(true);
        }
      })
      .catch(() => {});
    return () => {
      mounted = false;
    };
  }, []);

  const navigate = useCallback((key: AppRouteKey, param?: string) => {
    const nextHash = param ? `#/${key}/${encodeURIComponent(param)}` : `#/${key}`;
    if (window.location.hash !== nextHash) {
      window.location.hash = nextHash;
    }
    setRoute({ key, param });
    setNotifOpen(false);
  }, []);

  useEffect(() => {
    const onHashChange = () => {
      const parsed = parseHashRoute();
      if (parsed.key === 'kuyruk' && parsed.param) setSelectedQueueJobId(parsed.param);
      setRoute(parsed);
    };
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  const openQueue = useCallback(
    (jobId?: string) => {
      if (jobId) setSelectedQueueJobId(jobId);
      navigate('kuyruk', jobId);
    },
    [navigate],
  );

  const openEditor = useCallback(
    (projectRef: string) => {
      if (route.key !== 'editor') setEditorReturnRoute(route.key);
      navigate('editor', projectRef);
    },
    [navigate, route.key],
  );

  const handleTransferDraftToProduction = useCallback(
    (draft: any) => {
      setTransferDraft(draft);
      notify(`"${draft?.title || 'Senaryo'}" Üretim Stüdyosuna aktarıldı.`, 'ok');
      navigate('uretim');
    },
    [navigate, notify],
  );

  const refreshPulse = useCallback(async () => {
    try {
      await ensureSession();
    } catch {
      resetSessionCache();
      return;
    }
    const [hwR, notifR, autoR, bunR] = await Promise.allSettled([
      api.getHardwareLive(),
      api.getNotifications(),
      api.getAutomationOverview(),
      api.listBundles('ALL', true),
    ]);
    if (hwR.status === 'fulfilled') {
      const hw = hwR.value;
      setHardwareLive(hw);
      const job = hw?.active_job;
      if (job) {
        prevActiveJobIdRef.current = job.id;
        postNativeMessage({
          type: 'taskbar-progress',
          state: 'normal',
          progressPct: Math.round(Number(job.progress_pct || 0)),
          title: job.title || 'Video üretiliyor',
        });
      } else {
        if (prevActiveJobIdRef.current) {
          postNativeMessage({
            type: 'notify',
            title: 'Viral Factory AI Studio 7.0',
            message: 'Video üretimi tamamlandı.',
          });
          prevActiveJobIdRef.current = null;
        }
        postNativeMessage({ type: 'taskbar-progress', state: 'none', progressPct: 0 });
      }
    }
    if (notifR.status === 'fulfilled') {
      setNotifications({
        unread_count: Number(notifR.value?.unread_count || 0),
        items: notifR.value?.items || [],
      });
    }
    if (autoR.status === 'fulfilled') {
      setStops(autoR.value?.emergency_stops || null);
    }
    if (bunR.status === 'fulfilled') {
      const list = bunR.value?.bundles || [];
      const active = list.filter((x: any) => !x.is_trashed && !x.is_archived).length;
      setLibraryCounts({ active, total: list.length });
    }
  }, []);

  useEffect(() => {
    void refreshPulse();
    const t = window.setInterval(() => void refreshPulse(), 4000);
    return () => window.clearInterval(t);
  }, [refreshPulse]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setSearchOpen((v) => !v);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'n') {
        e.preventDefault();
        navigate('uretim');
      } else if (e.key === 'Escape') {
        setSearchOpen(false);
        setNotifOpen(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [navigate]);

  useEffect(() => {
    if (!searchOpen) return;
    const q = searchQuery.trim();
    if (!q) {
      setSearchRes(null);
      return;
    }
    const timer = window.setTimeout(() => {
      api.globalSearch(q).then(setSearchRes).catch(() => setSearchRes(null));
    }, 180);
    return () => window.clearTimeout(timer);
  }, [searchOpen, searchQuery]);

  const handleUploadSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!uploadFile || uploadBusy) return;
    setUploadBusy(true);
    try {
      const fd = new FormData();
      fd.append('title', uploadTitle.trim() || uploadFile.name);
      fd.append('subtitle', uploadSub);
      fd.append('transcode_vertical', String(uploadTranscode));
      fd.append('video_file', uploadFile);
      const res = await api.uploadManualVideo(fd);
      setUploadOpen(false);
      setUploadFile(null);
      setUploadTitle('');
      if (res?.accepted || res?.job_id) {
        notify('Video tek-slot kuyrukta işleniyor.', 'ok');
        openQueue(res.job_id);
      } else {
        notify('Video kütüphaneye eklendi.', 'ok');
        void refreshPulse();
        navigate('kutuphane');
      }
    } catch (err: any) {
      notify(err?.message || 'Yükleme başarısız', 'error');
    } finally {
      setUploadBusy(false);
    }
  };

  // EXACTLY 9 CLEAN APPLE AP5 SIDEBAR ITEMS (4 Research Rooms + 3 Production Studios + 2 Publish/System Hubs)
  const navGroups: Array<{
    group: string;
    items: Array<{ key: AppRouteKey; label: string; icon: React.ReactNode; testId: string; count?: number; liveDot?: boolean }>;
  }> = [
    {
      group: 'Araştırma & Senaryo',
      items: [
        { key: 'trendler', label: 'Trend Araştırma', icon: <TrendingUp size={15} />, testId: 'nav-discover' },
        { key: 'dizi', label: 'Dizi Stüdyosu', icon: <BookOpen size={15} />, testId: 'nav-series' },
        { key: 'cizgi-film', label: 'Çizgi Film Stüdyosu', icon: <Clapperboard size={15} />, testId: 'nav-cartoon' },
        { key: 'interaktif', label: 'İnteraktif Hikâye', icon: <GitBranch size={15} />, testId: 'nav-interactive' },
        { key: 'diger-turler', label: 'Diğer Türler', icon: <Newspaper size={15} />, testId: 'nav-other-genres' },
      ],
    },
    {
      group: 'Üretim & Post-Prodüksiyon',
      items: [
        { key: 'uretim', label: 'Üretim Stüdyosu', icon: <Sparkles size={15} />, testId: 'nav-production' },
        { key: 'ses', label: 'Ses Kataloğu', icon: <Mic size={15} />, testId: 'nav-voice' },
        {
          key: 'kuyruk',
          label: 'Kuyruk & AI Editör',
          icon: <Layers size={15} />,
          testId: 'nav-queue',
          count: Number(hardwareLive?.queued_count || 0) + (hardwareLive?.active_job ? 1 : 0),
          liveDot: Boolean(hardwareLive?.active_job),
        },
      ],
    },
    {
      group: 'Yayın & Sistem',
      items: [
        { key: 'kutuphane', label: 'Kütüphane & Yayın', icon: <Film size={15} />, testId: 'nav-projects', count: libraryCounts.active },
        { key: 'ayarlar', label: 'AI Motorları & Ayarlar', icon: <Settings size={15} />, testId: 'nav-settings' },
      ],
    },
  ];

  const toolbarMeta = useMemo(() => {
    switch (route.key) {
      case 'trendler':
        return { title: 'Trend Araştırma', sub: 'Gündem araştırması & AI senaryo yazımı' };
      case 'dizi':
        return { title: 'Dizi Stüdyosu', sub: 'Dizi İncili, karakterler & bölüm senaryoları' };
      case 'cizgi-film':
        return { title: 'Çizgi Film Stüdyosu', sub: 'Karakter kadrosu, ses atamaları & düzenlenebilir karşılıklı diyaloglar' };
      case 'interaktif':
        return { title: 'İnteraktif Hikâye', sub: 'Sosyal seçimli bölümler & dallanan seçim ağacı' };
      case 'diger-turler':
        return { title: 'Diğer Türler', sub: 'Spor · Magazin · Haber · Belgesel (Fact-Sheet)' };
      case 'uretim':
        return { title: 'Üretim Stüdyosu', sub: 'Slaytsız 2D · 3D · Realistik (Wan 2.2 / Bulut AI)' };
      case 'ses':
        return { title: 'Ses Kataloğu', sub: 'Önizlemeli Yerel VoxCPM2 & Bulut Sesler' };
      case 'kuyruk':
        return { title: 'Kuyruk & AI Editör', sub: 'Tek-slot kuyruk, SFX, Cerrahi QC & Donanım' };
      case 'kutuphane':
        return { title: 'Kütüphane & Yayın', sub: `${libraryCounts.active} video · ${stops?.publish_stopped === false ? 'Yayın açık' : 'Yayın kilitli'}` };
      case 'ayarlar':
        return { title: 'AI Motorları & Ayarlar', sub: '3 Slotlu Router, Donanım Sihirbazı & Telegram Botu' };
      case 'karakterler':
        return { title: 'Karakter Kütüphanesi', sub: 'Karakter Tutarlılık İncili (Character Bible)' };
      case 'yeni-video':
        return { title: 'Klasik Video Sihirbazı', sub: 'Gelişmiş sahne kilidi görünümü' };
      case 'editor':
        return { title: 'Sahne Editörü', sub: 'Kurgu & QC' };
      default:
        return { title: 'Viral Factory 7.0', sub: 'Evrensel AI Video Stüdyosu' };
    }
  }, [route.key, libraryCounts.active, stops?.publish_stopped]);

  const activeJob = hardwareLive?.active_job || null;
  const activePct = activeJob ? Math.max(4, Math.min(99, Math.round(Number(activeJob.progress_pct || 0)))) : 0;
  const lockClosed = stops?.publish_stopped !== false;

  return (
    <div className={`ap5-window ${sidebarCollapsed ? 'collapsed' : ''}`}>
      {/* TRANSLUCENT APPLE AP5 SIDEBAR — EXACTLY 9 ITEMS */}
      <aside className="ap5-sidebar" aria-label="Yan Menü" data-testid="left-sidebar">
        <div className="ap5-brand-row">
          <button type="button" className="ap5-brand-btn" onClick={() => navigate('trendler')} aria-label="Viral Factory 7.0">
            <span className="ap5-app-mark" aria-hidden="true">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round">
                <path d="M4 5l8 14 8-14" />
              </svg>
            </span>
            {!sidebarCollapsed && <span>Viral Factory 7</span>}
          </button>
          <button
            type="button"
            className="ap5-icon-btn"
            data-testid="sidebar-collapse-btn"
            aria-label={sidebarCollapsed ? 'Menüyü genişlet' : 'Menüyü daralt'}
            onClick={() => setSidebarCollapsed((c) => !c)}
          >
            {sidebarCollapsed ? <ChevronRight size={15} /> : <ChevronLeft size={15} />}
          </button>
        </div>

        <nav className="ap5-nav-scroll" aria-label="Ana Navigasyon">
          {navGroups.map((g) => (
            <div key={g.group}>
              {!sidebarCollapsed && <div className="ap5-group-title">{g.group}</div>}
              {g.items.map((it) => {
                const active = route.key === it.key;
                return (
                  <button
                    key={it.key}
                    type="button"
                    data-testid={it.testId}
                    className={`ap5-nav-item ${active ? 'active' : ''}`}
                    aria-current={active ? 'page' : undefined}
                    title={sidebarCollapsed ? it.label : undefined}
                    onClick={() => navigate(it.key)}
                  >
                    <span className="ap5-nav-icon">{it.icon}</span>
                    {!sidebarCollapsed && <span>{it.label}</span>}
                    {!sidebarCollapsed && typeof it.count === 'number' && (
                      <span className="ap5-nav-count">{it.count}</span>
                    )}
                    {!sidebarCollapsed && it.liveDot && <span className="ap5-nav-dot" aria-label="Aktif iş" />}
                  </button>
                );
              })}
            </div>
          ))}
        </nav>

        {/* UNIVERSAL LIVE TELEMETRY & QUEUE CARD (NO HARDCODED GPU MODEL) */}
        {!sidebarCollapsed && (
          <div
            className="ap5-render-card"
            data-testid="sidebar-render-card"
            role="button"
            tabIndex={0}
            onClick={() => openQueue(activeJob?.id)}
            onKeyDown={(e) => e.key === 'Enter' && openQueue(activeJob?.id)}
            title="Kuyruk & Donanım Monitörünü aç"
          >
            <div className="ap5-render-top">
              <span>{activeJob ? 'Üretiliyor' : hardwareLive?.queue_paused ? 'Duraklatıldı' : 'Hazır'}</span>
              <span style={{ color: activeJob ? 'var(--ap5-blue)' : 'var(--ap5-green)' }}>
                {activeJob ? `%${activePct}` : `${hardwareLive?.queued_count || 0} sırada`}
              </span>
            </div>
            <div className="ap5-render-sub">
              {activeJob ? `${activeJob.title} · ${activeJob.current_stage || 'İşleniyor'}` : lockClosed ? 'Kuyruk boş · Yayın kilitli' : 'Kuyruk boş · Harici yayın açık'}
            </div>
            <div className="ap5-bar">
              <i style={{ width: `${activeJob ? activePct : 0}%` }} />
            </div>
            <div className="ap5-render-meta">
              <span>{hardwareLive?.gpu?.gpu_name || 'Donanım'} · {hardwareLive?.gpu?.temp_c ?? '—'}°C</span>
              <span>
                {hardwareLive?.gpu?.vram_total_gb
                  ? `VRAM ${String(hardwareLive?.gpu?.vram_used_gb ?? 0).replace('.', ',')} / ${hardwareLive.gpu.vram_total_gb} GB`
                  : 'Bulut / CPU'}
              </span>
            </div>
            {activeJob && (
              <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 6 }}>
                <button
                  type="button"
                  className="ap5-btn danger"
                  style={{ height: 22, padding: '0 8px', fontSize: 11 }}
                  onClick={async (e) => {
                    e.stopPropagation();
                    await api.cancelJob(activeJob.id);
                    notify('Anlık iptal sinyali gönderildi.', 'info');
                    void refreshPulse();
                  }}
                >
                  İptal
                </button>
              </div>
            )}
          </div>
        )}
      </aside>

      {/* RIGHT CONTENT COLUMN */}
      <div className="ap5-content-col">
        <header className="ap5-toolbar">
          <div className="ap5-tb-title">{toolbarMeta.title}</div>
          <div className="ap5-tb-sub">{toolbarMeta.sub}</div>

          {route.key === 'kutuphane' && (
            <div className="ap5-seg" role="tablist" aria-label="Kütüphane ve Yayın Bölümleri" style={{ marginLeft: 8 }}>
              {(
                [
                  ['library', 'Kütüphane'],
                  ['publish', 'Takvim & Yayın'],
                  ['covers', 'Kapak & Kasa'],
                ] as const
              ).map(([k, lbl]) => (
                <button key={k} type="button" className={`ap5-seg-btn ${libSection === k ? 'on' : ''}`} onClick={() => setLibSection(k)}>
                  {lbl}
                </button>
              ))}
            </div>
          )}

          {route.key === 'kutuphane' && libSection === 'library' && (
            <div className="ap5-seg" role="tablist" aria-label="Kütüphane Filtresi" style={{ marginLeft: 6 }}>
              {(
                [
                  ['ALL', 'Tümü'],
                  ['READY', 'Hazır'],
                  ['FAVORITES', 'Favoriler'],
                  ['ARCHIVED', 'Arşiv'],
                  ['TRASH', 'Çöp'],
                ] as const
              ).map(([k, lbl]) => (
                <button key={k} type="button" className={`ap5-seg-btn ${libFilter === k ? 'on' : ''}`} onClick={() => setLibFilter(k)}>
                  {lbl}
                </button>
              ))}
            </div>
          )}

          {route.key === 'kutuphane' && libSection === 'covers' && (
            <div className="ap5-seg" role="tablist" aria-label="Kapak ve Kasa Alt Görünüm" style={{ marginLeft: 6 }}>
              {(
                [
                  ['cover', 'Kapak Stüdyosu'],
                  ['vault', 'Marka Kasası'],
                ] as const
              ).map(([k, lbl]) => (
                <button key={k} type="button" className={`ap5-seg-btn ${coverSub === k ? 'on' : ''}`} onClick={() => setCoverSub(k)}>
                  {lbl}
                </button>
              ))}
            </div>
          )}

          <div className="ap5-tb-right">
            <button type="button" className="ap5-search-btn" onClick={() => setSearchOpen(true)} aria-label="Ara (Ctrl+K)">
              <Search size={14} />
              <span>Ara</span>
              <kbd>Ctrl K</kbd>
            </button>

            <button
              type="button"
              className="ap5-icon-btn"
              onClick={() => setWizardOpen(true)}
              aria-label="Donanım & AI Kurulum Sihirbazı"
              title="Donanım & AI Kurulum Sihirbazı"
            >
              <Cpu size={15} />
            </button>

            <button type="button" className="ap5-icon-btn" onClick={() => setUploadOpen(true)} aria-label="Video Yükle" title="Bilgisayardan Video Yükle">
              <Upload size={15} />
            </button>

            <button type="button" className="ap5-icon-btn" onClick={() => setNotifOpen((v) => !v)} aria-label="Bildirimler" title="Bildirimler">
              <Bell size={15} />
              {notifications.unread_count > 0 && <span className="ap5-badge-dot" />}
            </button>

            <button
              type="button"
              className="ap5-icon-btn"
              data-testid="bottom-lock-pill"
              onClick={() => {
                setLibSection('publish');
                navigate('kutuphane');
              }}
              aria-label={lockClosed ? 'Yayın kilitli' : 'Harici yayın açık'}
              title={lockClosed ? 'Yayın kilitli — güvenli mod' : 'Harici yayın açık'}
            >
              {lockClosed ? <Lock size={15} /> : <Unlock size={15} color="var(--ap5-orange)" />}
            </button>

            <button type="button" className="ap5-btn primary" onClick={() => navigate('uretim')}>
              <Plus size={14} />
              <span>Yeni Üretim</span>
            </button>
          </div>
        </header>

        <main id="main-content" className={`ap5-main ${route.key === 'kutuphane' && libSection === 'library' ? 'flush' : ''}`} tabIndex={-1}>
          {/* 4 RESEARCH & SCRIPT ROOMS */}
          {route.key === 'trendler' && (
            <ResearchRoomsV7 room="trend_research" onTransferToProduction={handleTransferDraftToProduction} notify={notify} />
          )}
          {route.key === 'dizi' && (
            <ResearchRoomsV7 room="series_studio" onTransferToProduction={handleTransferDraftToProduction} notify={notify} />
          )}
          {route.key === 'cizgi-film' && (
            <CartoonStudioV7 onTransferToProduction={handleTransferDraftToProduction} notify={notify} />
          )}
          {route.key === 'interaktif' && (
            <ResearchRoomsV7 room="interactive_story" onTransferToProduction={handleTransferDraftToProduction} notify={notify} />
          )}
          {route.key === 'diger-turler' && (
            <ResearchRoomsV7 room="other_genres" onTransferToProduction={handleTransferDraftToProduction} notify={notify} />
          )}

          {/* UNIFIED SLAYTSIZ PRODUCTION STUDIO */}
          {route.key === 'uretim' && (
            <ProductionStudioV7
              prefillDraft={transferDraft}
              onJobQueued={(jid) => {
                void refreshPulse();
                openQueue(jid);
              }}
              onOpenCharacters={() => navigate('karakterler')}
              onOpenProviders={() => navigate('ayarlar')}
              notify={notify}
            />
          )}

          {/* PREVIEWABLE VOICE CATALOG + VOXCPM2 STUDIO */}
          {route.key === 'ses' && <VoiceCatalogV7 notify={notify} />}

          {/* QUEUE + AI EDITOR + SURGICAL QC + RESOURCE MONITOR */}
          {route.key === 'kuyruk' && (
            <QueueEditorQCV7
              hardwareLive={hardwareLive}
              onRefreshTelemetry={() => void refreshPulse()}
              onOpenEditor={openEditor}
              initialQueueJobId={selectedQueueJobId}
              notify={notify}
            />
          )}

          {/* LIBRARY + PUBLISH + COVERS HUB */}
          {route.key === 'kutuphane' && libSection === 'library' && (
            <AppleLibraryPage
              filter={libFilter}
              searchQuery=""
              onCountChange={setLibraryCounts}
              onInspectorVisibleChange={setInspectorOpenOnLib}
              onOpenEditor={openEditor}
              onOpenUpload={() => setUploadOpen(true)}
              onOpenQueue={openQueue}
              hardwareLive={hardwareLive}
              notify={notify}
            />
          )}
          {route.key === 'kutuphane' && libSection === 'publish' && (
            <AppleCalendarPublishPage
              subTab={calSub}
              onOpenEditor={openEditor}
              onStopsChanged={() => void refreshPulse()}
              notify={notify}
            />
          )}
          {route.key === 'kutuphane' && libSection === 'covers' &&
            (coverSub === 'vault' ? (
              <AppleBrandVaultPage onOpenQueue={openQueue} onOpenLibrary={() => setLibSection('library')} notify={notify} />
            ) : (
              <AppleCoverStudioPage notify={notify} />
            ))}

          {/* 3-SLOT AI PROVIDERS, COST GUARD, TELEGRAM BOT, MODELS & SYSTEM SETTINGS */}
          {route.key === 'ayarlar' && (
            <AIProvidersSettingsV7 showComponents={route.param === "kurulum"}
              themePref={themePref}
              onThemePrefChange={setThemePref}
              hardwareLive={hardwareLive}
              onRefreshTelemetry={() => void refreshPulse()}
              onOpenHardwareWizard={() => setWizardOpen(true)}
              onOpenEditor={openEditor}
              initialQueueJobId={selectedQueueJobId}
              notify={notify}
            />
          )}

          {/* PRESERVED DEEP-LINK ROUTES */}
          {route.key === 'ana-sayfa' && (
            <AppleHomePage
              onOpenNewVideo={() => navigate('uretim')}
              onOpenLibrary={() => navigate('kutuphane')}
              onOpenQueue={openQueue}
              onOpenEditor={openEditor}
              notify={notify}
            />
          )}
          {route.key === 'yeni-video' && (
            <div className="ap5-page-pad" style={{ display: 'grid', gap: 16 }}>
              <TopicVideo onQueued={openQueue} prefill={newVideoPrefill} />
              <NewVideoWizardPage
                prefill={newVideoPrefill}
                onJobQueued={(jid) => {
                  void refreshPulse();
                  openQueue(jid);
                }}
                onOpenPublish={() => {
                  setLibSection('publish');
                  navigate('kutuphane');
                }}
                notify={notify}
              />
            </div>
          )}
          {route.key === 'hikayeler' && (
            <AppleStoryWorkspacePage
              subView={storySubView}
              setSubView={setStorySubView}
              selectedStoryEpId={selectedStoryEpId}
              setSelectedStoryEpId={setSelectedStoryEpId}
              onJobQueued={(jid) => {
                void refreshPulse();
                openQueue(jid);
              }}
              onOpenLibrary={() => navigate('kutuphane')}
              onOpenVoice={() => navigate('ses')}
              notify={notify}
            />
          )}
          {route.key === 'karakterler' && (
            <div className="ap5-page-pad">
              <CharacterLibraryPage notify={notify} />
            </div>
          )}
          {route.key === 'modeller' && (
            <div className="ap5-page-pad">
              <ModelManagerV6Page notify={notify} />
            </div>
          )}
          {route.key === 'kaynaklar' && (
            <div className="ap5-page-pad">
              <ResourceMonitorV6Page notify={notify} />
            </div>
          )}
          {route.key === 'kapak' && <AppleCoverStudioPage notify={notify} />}
          {route.key === 'takvim' && (
            <AppleCalendarPublishPage
              subTab={calSub}
              onOpenEditor={openEditor}
              onStopsChanged={() => void refreshPulse()}
              notify={notify}
            />
          )}
          {route.key === 'editor' && (
            <div className="ap5-page-pad">
              <UnifiedSceneEditorV4View
                projectRef={route.param || ''}
                onBack={() => navigate(editorReturnRoute)}
                onJobQueued={(jid) => {
                  void refreshPulse();
                  openQueue(jid);
                }}
                notify={notify}
              />
            </div>
          )}
        </main>
      </div>

      {/* NOTIFICATION POPOVER */}
      {notifOpen && (
        <div className="ap5-popover" role="dialog" aria-label="Bildirimler">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
            <strong>Bildirimler ({notifications.unread_count})</strong>
            <button
              type="button"
              className="ap5-btn plain"
              style={{ height: 24, fontSize: 11.5 }}
              onClick={async () => {
                await api.markNotificationsRead();
                void refreshPulse();
              }}
            >
              Tümünü okundu say
            </button>
          </div>
          {notifications.items.length === 0 ? (
            <div style={{ color: 'var(--ap5-label-2)', fontSize: 12.5 }}>Henüz bildirim yok.</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {notifications.items.slice(0, 10).map((n) => (
                <button
                  key={n.id}
                  type="button"
                  className="ap5-btn plain"
                  style={{ height: 'auto', padding: '8px 10px', flexDirection: 'column', alignItems: 'flex-start', textAlign: 'left' }}
                  onClick={() => {
                    if (n.job_id) openQueue(n.job_id);
                    setNotifOpen(false);
                  }}
                >
                  <span style={{ fontSize: 11, color: n.read ? 'var(--ap5-label-2)' : 'var(--ap5-blue)' }}>{n.stage || n.event_type}</span>
                  <span style={{ fontSize: 12.2, whiteSpace: 'normal' }}>{n.message}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {/* COMMAND PALETTE (CTRL+K) */}
      {searchOpen && (
        <div className="ap5-modal-backdrop" onClick={() => setSearchOpen(false)}>
          <div className="ap5-modal" role="dialog" aria-modal="true" aria-label="Komut Paleti ve Arama" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 12 }}>
              <Search size={16} />
              <input
                type="search"
                autoFocus
                className="vf4-input"
                placeholder="Video, iş, trend ara veya hızlı komut seç..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
              />
              <button type="button" className="ap5-icon-btn" onClick={() => setSearchOpen(false)} aria-label="Kapat">
                <X size={15} />
              </button>
            </div>
            {!searchQuery.trim() ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div style={{ fontSize: 11, fontWeight: 600, color: 'var(--ap5-label-3)', padding: '2px 4px' }}>Hızlı Komutlar</div>
                <button type="button" className="ap5-btn plain" style={{ justifyContent: 'space-between' }} onClick={() => { setSearchOpen(false); navigate('uretim'); }}>
                  <span>Slaytsız Üretim Stüdyosunu Aç</span><span>Ctrl+N</span>
                </button>
                <button type="button" className="ap5-btn plain" style={{ justifyContent: 'space-between' }} onClick={() => { setSearchOpen(false); setWizardOpen(true); }}>
                  <span>Donanım &amp; AI Kurulum Sihirbazı</span><span>v7.0</span>
                </button>
                <button
                  type="button"
                  className="ap5-btn plain"
                  style={{ justifyContent: 'space-between' }}
                  onClick={async () => {
                    setSearchOpen(false);
                    if (hardwareLive?.queue_paused) {
                      await api.resumeGlobalQueue();
                      notify('Üretim kuyruğu sürdürülüyor.', 'ok');
                    } else {
                      await api.pauseGlobalQueue();
                      notify('Üretim kuyruğu duraklatıldı.', 'info');
                    }
                    void refreshPulse();
                  }}
                >
                  <span>{hardwareLive?.queue_paused ? 'Kuyruğu Sürdür' : 'Kuyruğu Duraklat'}</span>
                  {hardwareLive?.queue_paused ? <Play size={13} /> : <Pause size={13} />}
                </button>
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 340, overflowY: 'auto' }}>
                {(searchRes?.projects || []).map((b: any) => (
                  <button key={b.id} type="button" className="ap5-btn plain" style={{ justifyContent: 'space-between' }} onClick={() => { setSearchOpen(false); openEditor(b.id); }}>
                    <span>{b.title}</span><span style={{ color: 'var(--ap5-label-2)' }}>Kütüphane</span>
                  </button>
                ))}
                {(searchRes?.jobs || []).map((j: any) => (
                  <button key={j.id} type="button" className="ap5-btn plain" style={{ justifyContent: 'space-between' }} onClick={() => { setSearchOpen(false); openQueue(j.id); }}>
                    <span>{j.title}</span><span style={{ color: 'var(--ap5-label-2)' }}>Kuyruk · {j.status}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* MANUAL VIDEO UPLOAD MODAL */}
      {uploadOpen && (
        <div className="ap5-modal-backdrop" onClick={() => !uploadBusy && setUploadOpen(false)}>
          <form className="ap5-modal" onClick={(e) => e.stopPropagation()} onSubmit={handleUploadSubmit} role="dialog" aria-modal="true" aria-label="Video Yükle">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
              <strong style={{ fontSize: 15 }}>Bilgisayardan Video Yükle</strong>
              <button type="button" className="ap5-icon-btn" onClick={() => setUploadOpen(false)} aria-label="Kapat"><X size={15} /></button>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div>
                <label className="vf4-label">Video Başlığı</label>
                <input className="vf4-input" required value={uploadTitle} onChange={(e) => setUploadTitle(e.target.value)} />
              </div>
              <div>
                <label className="vf4-label">Açıklama</label>
                <input className="vf4-input" value={uploadSub} onChange={(e) => setUploadSub(e.target.value)} />
              </div>
              <div>
                <label className="vf4-label">Video Dosyası (MP4 / MOV / MKV)</label>
                <input type="file" accept="video/*" required onChange={(e) => setUploadFile(e.target.files?.[0] || null)} />
              </div>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5 }}>
                <input type="checkbox" checked={uploadTranscode} onChange={(e) => setUploadTranscode(e.target.checked)} />
                9:16 Dikey formata dönüştür
              </label>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 4 }}>
                <button type="button" className="ap5-btn plain" disabled={uploadBusy} onClick={() => setUploadOpen(false)}>İptal</button>
                <button type="submit" className="ap5-btn primary" disabled={uploadBusy || !uploadFile}>
                  {uploadBusy ? 'Yükleniyor...' : 'Yükle'}
                </button>
              </div>
            </div>
          </form>
        </div>
      )}

      {/* FIRST-RUN HARDWARE & AUTO-SETUP WIZARD V7 */}
      <HardwareSetupWizardV7 onOpenComponents={() => { setWizardOpen(false);navigate('ayarlar','kurulum'); }}
        open={wizardOpen}
        onClose={() => {
          try { sessionStorage.setItem('vf7_wizard_dismissed', '1'); } catch {}
          setWizardOpen(false);
        }}
        onCompleted={() => {
          void refreshPulse();
        }}
        notify={notify}
      />

      {/* FIXED TOP-RIGHT FROSTED TOAST STACK */}
      {toasts.length > 0 && (
        <div className={`ap5-toast-stack ${route.key === 'kutuphane' && inspectorOpenOnLib ? 'inspector-open' : ''}`} aria-live="polite">
          {toasts.map((t) => (
            <div key={t.id} className={`ap5-toast ${t.tone}`}>
              <div className="ap5-toast-ico">
                {t.tone === 'error' ? <X size={14} /> : <Check size={14} strokeWidth={2.4} />}
              </div>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontWeight: 600 }}>{t.msg}</div>
              </div>
              {t.undo && (
                <button
                  type="button"
                  style={{ border: 0, background: 'transparent', color: 'var(--ap5-blue)', fontWeight: 600, cursor: 'pointer', padding: '2px 4px', whiteSpace: 'nowrap' }}
                  onClick={async () => {
                    const fn = t.undo?.onUndo;
                    setToasts((prev) => prev.filter((x) => x.id !== t.id));
                    if (fn) await fn();
                  }}
                >
                  {t.undo.label}
                </button>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
