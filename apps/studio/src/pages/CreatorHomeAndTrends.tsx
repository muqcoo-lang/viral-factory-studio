import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  CalendarClock,
  Clapperboard,
  Download,
  ExternalLink,
  Film,
  Mic,
  Play,
  Radar,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  ShieldQuestion,
  Sparkles,
  Upload,
  WifiOff,
  Wrench,
} from 'lucide-react';
import { api, resetSessionCache } from '../lib/api';
import {
  applySliceError,
  applySliceSuccess,
  createInitialSlice,
  formatShortTime,
  ResourceSlice,
  statusBadgeLabel,
} from '../lib/asyncState';
import { TopNavId } from '../lib/i18n';

interface NavHelpers {
  goTab: (tab: TopNavId, subTab?: string) => void;
  sendTrendToCreate: (title: string, summary: string, format: 'SINGLE' | 'STORY_EPISODE') => void;
  openBundleDrawer: (bundle: any) => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
  onStopsRefreshed?: () => void;
}

export const CreatorHomePage: React.FC<NavHelpers> = ({
  goTab,
  sendTrendToCreate,
  openBundleDrawer,
  notify,
  onStopsRefreshed,
}) => {
  const [bundlesSlice, setBundlesSlice] = useState<ResourceSlice<any[]>>(() => createInitialSlice());
  const [trendsSlice, setTrendsSlice] = useState<ResourceSlice<{ candidates: any[]; sources: any[]; fetchedAt?: string | null; isCached?: boolean }>>(() =>
    createInitialSlice(),
  );
  const [seriesSlice, setSeriesSlice] = useState<ResourceSlice<any[]>>(() => createInitialSlice());
  const [autoSlice, setAutoSlice] = useState<ResourceSlice<{ emergency_stops: any; rules: any[] }>>(() =>
    createInitialSlice(),
  );
  const [resSlice, setResSlice] = useState<ResourceSlice<any>>(() => createInitialSlice());
  const [refreshing, setRefreshing] = useState(false);

  const reqSeqRef = useRef(0);

  const loadAll = useCallback(async (forceReconnect = false) => {
    const seq = ++reqSeqRef.current;
    if (forceReconnect) resetSessionCache();
    setRefreshing(true);

    const pBundles = api
      .listBundles()
      .then((res) => {
        if (!res || !Array.isArray(res.bundles)) {
          throw Object.assign(new Error('Yayın paketleri yanıtı geçersiz'), { status: 502, code: 'MALFORMED_JSON' });
        }
        setBundlesSlice((prev) => applySliceSuccess(prev, seq, res.bundles, (arr) => arr.length === 0));
      })
      .catch((err) => setBundlesSlice((prev) => applySliceError(prev, seq, err)));

    const pTrends = api
      .getTrendRadar()
      .then((res) => {
        if (!res || typeof res !== 'object') {
          throw Object.assign(new Error('Trend radarı yanıtı geçersiz'), { status: 502, code: 'MALFORMED_JSON' });
        }
        const sources = Array.isArray(res.sources) ? res.sources : [];
        const candidates = Array.isArray(res.candidates) ? res.candidates : [];
        const latestSuccess = sources
          .map((s: any) => s.last_fetched_at || s.last_success_at)
          .filter(Boolean)
          .sort()
          .pop() || null;
        setTrendsSlice((prev) =>
          applySliceSuccess(
            prev,
            seq,
            { candidates, sources, fetchedAt: latestSuccess, isCached: res.is_cached !== false },
            (v) => v.candidates.length === 0 && v.sources.length === 0,
            latestSuccess || undefined,
          ),
        );
      })
      .catch((err) => setTrendsSlice((prev) => applySliceError(prev, seq, err)));

    const pSeries = api
      .getStorySeries()
      .then((res) => {
        const list = Array.isArray(res?.series) ? res.series : [];
        setSeriesSlice((prev) => applySliceSuccess(prev, seq, list, (arr) => arr.length === 0));
      })
      .catch((err) => setSeriesSlice((prev) => applySliceError(prev, seq, err)));

    const pAuto = api
      .getAutomationOverview()
      .then((res) => {
        if (!res || typeof res !== 'object' || !res.emergency_stops) {
          throw Object.assign(new Error('Otomasyon güvenlik durumu okunamadı'), { status: 502, code: 'MALFORMED_JSON' });
        }
        setAutoSlice((prev) =>
          applySliceSuccess(
            prev,
            seq,
            { emergency_stops: res.emergency_stops, rules: Array.isArray(res.rules) ? res.rules : [] },
            undefined,
            res.verified_at_utc || res.emergency_stops.verified_at_utc,
          ),
        );
      })
      .catch((err) => setAutoSlice((prev) => applySliceError(prev, seq, err)));

    const pRes = api
      .getResources()
      .then((res) => {
        if (!res || typeof res !== 'object') {
          throw Object.assign(new Error('Kaynak ölçümü alınamadı'), { status: 502, code: 'MALFORMED_JSON' });
        }
        setResSlice((prev) => applySliceSuccess(prev, seq, res, undefined, res.measured_at_utc));
      })
      .catch((err) => setResSlice((prev) => applySliceError(prev, seq, err)));

    await Promise.all([pBundles, pTrends, pSeries, pAuto, pRes]);
    if (seq === reqSeqRef.current) {
      setRefreshing(false);
      onStopsRefreshed?.();
    }
  }, [onStopsRefreshed]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const bundles = bundlesSlice.data || [];
  const heroBundle = bundles[0] || null;
  const trends = (trendsSlice.data?.candidates || []).slice(0, 6);
  const sources = trendsSlice.data?.sources || [];
  const workingSources = sources.filter((s: any) => String(s.status || s.health_status || '').toLowerCase() === 'live_ok').length;
  const totalSources = sources.length;
  const series = seriesSlice.data || [];

  const activeRules = (autoSlice.data?.rules || []).filter((r: any) => r.enabled && !r.paused && r.next_run_utc);
  const nextRule = activeRules.sort((a: any, b: any) => String(a.next_run_utc).localeCompare(String(b.next_run_utc)))[0] || null;

  // Fail-closed lock evaluation
  const lockData = autoSlice.data?.emergency_stops;
  const lockVerified = autoSlice.status === 'fresh' && lockData && lockData.publish_lock_status !== 'unknown';
  const lockClosed = lockVerified && lockData.publish_stopped === true;
  const lockOpen = lockVerified && lockData.publish_stopped === false;

  // Honest GPU/RAM telemetry (reads nested gpu.vram_used_mb OR top-level gpu_vram_used_mb, NEVER says "Hazır" when null!)
  const resData = resSlice.data;
  const gpuUsedMb = resData?.gpu_vram_used_mb ?? resData?.gpu?.vram_used_mb ?? null;
  const gpuTotalMb = resData?.gpu_vram_total_mb ?? resData?.gpu?.vram_total_mb ?? null;
  const diskFreeGb = resData?.disk_free_gb ?? resData?.media_disk_free_gb ?? resData?.app_disk_free_gb ?? null;

  const hasAnyOutage = [bundlesSlice, trendsSlice, autoSlice, resSlice].some(
    (s) => s.status === 'offline' || s.status === 'unauthorized' || s.status === 'stale',
  );

  // Bundles KPI display
  let bundlesDisplayValue = '...';
  if (bundlesSlice.status === 'fresh' || bundlesSlice.status === 'stale') {
    bundlesDisplayValue = String(bundles.length);
  } else if (bundlesSlice.status === 'empty') {
    bundlesDisplayValue = '0';
  } else if (bundlesSlice.status === 'unauthorized') {
    bundlesDisplayValue = 'Yetkisiz';
  } else if (bundlesSlice.status === 'offline') {
    bundlesDisplayValue = 'Çevrimdışı';
  }

  // GPU KPI display
  let gpuDisplayValue = '...';
  if (resSlice.status === 'offline') gpuDisplayValue = 'Çevrimdışı';
  else if (resSlice.status === 'unauthorized') gpuDisplayValue = 'Yetkisiz';
  else if (resSlice.status === 'fresh' || resSlice.status === 'stale') {
    gpuDisplayValue = gpuUsedMb != null ? `${Math.round(gpuUsedMb)}${gpuTotalMb ? ` / ${Math.round(gpuTotalMb)}` : ''} MB` : 'Ölçülmedi';
  }

  return (
    <div className="stack-lg">
      {/* HONEST OUTAGE / STALE / UNAUTHORIZED STATUS BANNER */}
      {hasAnyOutage && (
        <div
          role="alert"
          data-testid="home-outage-banner"
          className="panel row-between"
          style={{ borderColor: 'var(--warning)', background: 'var(--warning-soft)' }}
        >
          <div className="row" style={{ gap: 10 }}>
            <WifiOff size={18} color="var(--warning)" aria-hidden="true" />
            <div>
              <strong>
                {autoSlice.status === 'unauthorized' || bundlesSlice.status === 'unauthorized'
                  ? 'Oturum Yetkisi Doğrulanamadı (401)'
                  : 'Kontrol Sunucusuyla Bağlantı Sorunu — Eski veya Doğrulanmamış Durum'}
              </strong>
              <div style={{ fontSize: 12.5 }}>
                Doğrulanamayan veriler sıfır olarak gösterilmez; yayın kilidi doğrulanana kadar harici yayın engellenir.
              </div>
            </div>
          </div>
          <button
            type="button"
            className="btn btn-sm btn-primary"
            onClick={() => loadAll(true)}
            disabled={refreshing}
          >
            <RefreshCw size={13} aria-hidden="true" /> Yeniden Doğrula
          </button>
        </div>
      )}

      {/* NETFLIX-INSPIRED CINEMA HERO SHOWCASE — CLEAR FIRST-GLANCE HIERARCHY */}
      <section className="cs3-hero" aria-label="Öne Çıkan Stüdyo Yapımı">
        {heroBundle?.banner_url && (
          <img src={heroBundle.banner_url} alt="" className="cs3-hero-bg" />
        )}
        <div className="cs3-hero-scrim" />
        <div className="cs3-hero-content">
          <div className="row" style={{ gap: 8 }}>
            <span className="cs3-hero-eyebrow">
              <Sparkles size={13} aria-hidden="true" /> CREATOR STUDIO 3.0 · YEREL SİNEMA MOTORU
            </span>
            {nextRule ? (
              <span className="badge badge-info">
                <CalendarClock size={12} aria-hidden="true" /> Sıradaki İş: {nextRule.name} ({nextRule.next_5_runs?.[0]?.local || nextRule.next_run_utc.slice(0, 16)})
              </span>
            ) : (
              <span className="badge">Sıradaki zamanlanmış iş yok</span>
            )}
          </div>

          <h1 className="cs3-hero-title">
            {heroBundle ? heroBundle.title : 'Tek Panelden 3B Viral Video & Hikâye Stüdyosu'}
          </h1>
          <p className="cs3-hero-desc">
            {heroBundle
              ? `Son Proje (${heroBundle.content_type === 'STORY_EPISODE' ? 'Hikâye Bölümü' : heroBundle.content_type === 'MANUAL_UPLOAD' ? 'Manuel Yükleme' : 'Tekil Viral'}) · ${heroBundle.resolution} · ${heroBundle.duration_sec} sn · Kapak, banner ve doğrulanabilir ZIP hazır.`
              : 'Duygulu Türkçe seslendirme, yerel ses klonlama, kaynak takipli trend radarı ve tek tıkla 1080×1920 3B video üretimi.'}
          </p>

          {/* CONTEXTUAL SINGLE PRIMARY CTA ("Devam Et" if latest project exists, else "Üret") */}
          <div className="row" style={{ marginTop: 6 }}>
            {heroBundle ? (
              <>
                <button type="button" className="btn btn-primary" onClick={() => openBundleDrawer(heroBundle)}>
                  <Play size={15} aria-hidden="true" /> Devam Et — Önizle & Kapak Stüdyosu
                </button>
                <a className="btn" href={heroBundle.export_zip_url} download>
                  <Download size={15} aria-hidden="true" /> Yayın Paketini İndir (ZIP)
                </a>
                <button type="button" className="btn" onClick={() => goTab('create', 'single')}>
                  <Clapperboard size={15} aria-hidden="true" /> Yeni Üret
                </button>
              </>
            ) : (
              <button type="button" className="btn btn-primary" onClick={() => goTab('create', 'single')}>
                <Clapperboard size={15} aria-hidden="true" /> Yeni Video Üret
              </button>
            )}
            <button type="button" className="btn" onClick={() => goTab('create', 'story')}>
              <Film size={15} aria-hidden="true" /> Hikâye Stüdyosu
            </button>
          </div>

          {/* QUICK ACTION PILLS */}
          <div className="row" style={{ marginTop: 8 }}>
            <button type="button" className="btn btn-sm" onClick={() => goTab('trends')}>
              <Radar size={13} aria-hidden="true" /> Trend Radarı
            </button>
            <button type="button" className="btn btn-sm" onClick={() => goTab('library', 'upload')}>
              <Upload size={13} aria-hidden="true" /> Video Yükle (MP4/MOV)
            </button>
            <button type="button" className="btn btn-sm" onClick={() => goTab('settings', 'voice')}>
              <Mic size={13} aria-hidden="true" /> Ses Tasarla (VoxCPM2)
            </button>
            <button type="button" className="btn btn-sm" onClick={() => goTab('settings', 'system_center')}>
              <Wrench size={13} aria-hidden="true" /> Sistem Merkezi
            </button>
          </div>
        </div>

        <div className="cs3-hero-poster-wrap">
          {heroBundle?.selected_cover_url ? (
            <button
              type="button"
              className="cs3-poster-trigger"
              onClick={() => openBundleDrawer(heroBundle)}
              aria-label={`${heroBundle.title} kapak ve önizleme çekmecesini aç`}
            >
              <img
                src={heroBundle.selected_cover_url}
                alt={heroBundle.title}
                className="cs3-hero-poster"
              />
            </button>
          ) : (
            <div className="panel panel-glass stack-sm" style={{ width: 220, textAlign: 'center' }}>
              <Clapperboard size={34} style={{ margin: '8px auto', color: 'var(--accent)' }} aria-hidden="true" />
              <strong>1080×1920 3B Render</strong>
              <span className="muted" style={{ fontSize: 12 }}>Blender 4.5 LTS + Voice Director 3.0</span>
            </div>
          )}
        </div>
      </section>

      {/* HONEST TELEMETRY & FAIL-CLOSED SAFETY KPI STRIP */}
      <section className="grid-4" aria-label="Sistem ve Güvenlik Özeti">
        <div className="kpi-card">
          <div className="row-between">
            <div className="kpi-label">Yayın Paketleri</div>
            <span data-testid="kpi-bundles-status" className={`badge ${bundlesSlice.status === 'fresh' || bundlesSlice.status === 'empty' ? 'badge-ok' : 'badge-warn'}`}>
              {statusBadgeLabel(bundlesSlice.status)}
            </span>
          </div>
          <div className="kpi-value" data-testid="kpi-bundles-value">{bundlesDisplayValue}</div>
          <div className="kpi-sub">
            Son doğrulama: {formatShortTime(bundlesSlice.lastVerifiedAt)}
          </div>
        </div>

        <div className="kpi-card">
          <div className="row-between">
            <div className="kpi-label">Trend Kaynakları</div>
            <span className={`badge ${trendsSlice.status === 'fresh' ? 'badge-info' : 'badge-warn'}`}>
              {trendsSlice.status === 'fresh'
                ? trendsSlice.data?.isCached
                  ? 'Önbellek'
                  : 'Güncel'
                : statusBadgeLabel(trendsSlice.status)}
            </span>
          </div>
          <div className="kpi-value" data-testid="kpi-trends-value">
            {trendsSlice.status === 'offline'
              ? 'Çevrimdışı'
              : trendsSlice.status === 'unauthorized'
                ? 'Yetkisiz'
                : trendsSlice.status === 'loading'
                  ? '...'
                  : `${workingSources}/${totalSources}`}
          </div>
          <div className="kpi-sub" data-testid="kpi-trends-sub">
            {trendsSlice.status === 'fresh' || trendsSlice.status === 'stale' || trendsSlice.status === 'empty'
              ? `${workingSources}/${totalSources} kaynak çalışıyor · Son: ${formatShortTime(trendsSlice.data?.fetchedAt || trendsSlice.lastVerifiedAt)}`
              : 'Kaynak durumu doğrulanamadı'}
          </div>
        </div>

        <div className="kpi-card">
          <div className="row-between">
            <div className="kpi-label">Yerel GPU / Disk</div>
            <span className={`badge ${resSlice.status === 'fresh' ? 'badge-ok' : 'badge-warn'}`}>
              {statusBadgeLabel(resSlice.status)}
            </span>
          </div>
          <div className="kpi-value" data-testid="kpi-gpu-value">{gpuDisplayValue}</div>
          <div className="kpi-sub">
            {diskFreeGb != null
              ? `${Number(diskFreeGb).toFixed(1)} GB boş · Ölçüm: ${formatShortTime(resSlice.lastVerifiedAt)}`
              : `Disk ölçülmedi · ${formatShortTime(resSlice.lastVerifiedAt)}`}
          </div>
        </div>

        {/* P2 #5 FIX: Semantic <button> so Security KPI Card is 100% keyboard reachable & focus-visible! */}
        <button
          type="button"
          data-testid="kpi-lock-card"
          className={`kpi-card kpi-card-btn ${lockOpen ? 'kpi-danger' : !lockClosed ? 'kpi-warn' : ''}`}
          onClick={() => goTab('publish_auto', 'automation_center')}
        >
          <div className="row-between" style={{ width: '100%' }}>
            <span className="kpi-label">Güvenlik Kilidi</span>
            <span className={`badge ${lockClosed ? 'badge-ok' : lockOpen ? 'badge-danger' : 'badge-warn'}`}>
              {lockClosed ? 'Doğrulandı' : lockOpen ? 'Açık' : 'Bilinmiyor'}
            </span>
          </div>
          <div className="kpi-value" style={{ fontSize: 15.5, display: 'flex', alignItems: 'center', gap: 6, marginTop: 8 }}>
            {lockClosed ? (
              <><ShieldCheck size={18} color="var(--success)" aria-hidden="true" /> Harici Yayın Kapalı</>
            ) : lockOpen ? (
              <><ShieldAlert size={18} color="var(--danger)" aria-hidden="true" /> Harici Yayın Açık</>
            ) : (
              <><ShieldQuestion size={18} color="var(--warning)" aria-hidden="true" /> Durum Bilinmiyor — Yayın Engelli</>
            )}
          </div>
          <div className="kpi-sub">
            Son doğrulama: {formatShortTime(autoSlice.lastVerifiedAt)} · 3 durdurma kontrolü →
          </div>
        </button>
      </section>

      {/* POSTER SHELF 1: LATEST BUNDLES (SINGLE, STORY & UPLOADS) */}
      <section aria-label="Son Üretimler ve Yayın Paketleri">
        <div className="cs3-shelf-head">
          <h2 className="cs3-shelf-title">Son Üretimler & Yayın Paketleri</h2>
          <div className="row">
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => loadAll(false)}>
              <RefreshCw size={13} aria-hidden="true" /> Yenile
            </button>
            <button type="button" className="btn btn-sm" onClick={() => goTab('library')}>
              Tüm Kütüphane
            </button>
          </div>
        </div>
        {bundlesSlice.status === 'loading' ? (
          <div className="panel muted" aria-live="polite">Yayın paketleri yükleniyor...</div>
        ) : bundlesSlice.status === 'offline' || bundlesSlice.status === 'unauthorized' ? (
          <div className="panel row-between" role="alert">
            <span>
              {bundlesSlice.status === 'unauthorized'
                ? 'Yayın arşivi görüntülemek için yerel oturum yetkisi doğrulanamadı.'
                : 'Arşiv sunucusuna ulaşılamadı; kayıtlı paketleriniz silinmedi, bağlantı düzelince yenileyin.'}
            </span>
            <button type="button" className="btn btn-primary btn-sm" onClick={() => loadAll(true)}>
              Yeniden Dene
            </button>
          </div>
        ) : bundles.length === 0 ? (
          <div className="panel row-between">
            <span className="muted">Henüz yayın paketi yok. İlk Tekil Viral videonuzu üretin veya kendi videonuzu yükleyin.</span>
            <button type="button" className="btn btn-primary btn-sm" onClick={() => goTab('create', 'single')}>
              Üretime Başla
            </button>
          </div>
        ) : (
          <div className="cs3-poster-rail">
            {bundles.slice(0, 8).map((b) => (
              <button
                key={b.id}
                type="button"
                className="cs3-poster-card"
                onClick={() => openBundleDrawer(b)}
              >
                <img src={b.selected_cover_url} alt={b.title} className="cs3-poster-img" loading="lazy" />
                <div className="cs3-poster-meta">
                  <div className="cs3-poster-name" title={b.title}>{b.title}</div>
                  <div className="row-between" style={{ fontSize: 11.5 }}>
                    <span className={`badge ${b.content_type === 'STORY_EPISODE' ? 'badge-accent' : 'badge-info'}`}>
                      {b.content_type === 'STORY_EPISODE' ? 'HİKÂYE' : b.content_type === 'MANUAL_UPLOAD' ? 'YÜKLEME' : 'TEKİL'}
                    </span>
                    <span className="mono muted">{b.duration_sec}s</span>
                  </div>
                </div>
              </button>
            ))}
          </div>
        )}
      </section>

      {/* POSTER SHELF 2: TREND OPPORTUNITIES (EXPLICITLY LABELED CACHE VS LIVE) */}
      <section aria-label="Trend Fırsatları">
        <div className="cs3-shelf-head">
          <div className="row">
            <h2 className="cs3-shelf-title">Trend Fırsatları</h2>
            <span className="badge badge-info">
              {trendsSlice.data?.isCached ? 'Önbellek Kaydı' : 'Doğrulanmış Tarama'}
            </span>
          </div>
          <button type="button" className="btn btn-sm" onClick={() => goTab('trends')}>
            Trend Radarını Aç →
          </button>
        </div>
        {trends.length === 0 ? (
          <div className="panel muted">
            {trendsSlice.status === 'offline'
              ? 'Trend radarına ulaşılamadı.'
              : 'Henüz kayıtlı trend adayı yok; Trend Radarından tarama başlatabilirsiniz.'}
          </div>
        ) : (
          <div className="grid-3">
            {trends.map((t) => (
              <div key={t.id} className="panel stack-sm">
                <div className="row-between">
                  <span className="badge badge-info">{t.category}</span>
                  <span className="badge badge-ok mono">Skor {t.opportunity_score}</span>
                </div>
                <strong style={{ fontSize: 15 }}>{t.title}</strong>
                <p className="muted" style={{ margin: 0, fontSize: 12.5 }}>{t.summary}</p>
                <div className="row-between" style={{ marginTop: 4 }}>
                  <span className="muted" style={{ fontSize: 11.5 }}>{t.source_name}</span>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => sendTrendToCreate(t.title, t.summary, t.recommended_format)}
                  >
                    Üretime Gönder
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* SERIES SHELF */}
      {series.length > 0 && (
        <section aria-label="Etkileşimli Hikâye Serileri">
          <div className="cs3-shelf-head">
            <h2 className="cs3-shelf-title">Etkileşimli Hikâye Serileri</h2>
            <button type="button" className="btn btn-sm" onClick={() => goTab('create', 'story')}>
              Hikâye Stüdyosunu Aç →
            </button>
          </div>
          <div className="grid-2">
            {series.map((s) => (
              <div key={s.id} className="panel stack-sm">
                <div className="row-between">
                  <strong style={{ fontSize: 16 }}>{s.title}</strong>
                  <span className="badge badge-accent">{s.genre} · {s.episodes?.length || 0} Bölüm</span>
                </div>
                <p className="muted" style={{ margin: 0, fontSize: 13 }}>{s.premise}</p>
                <div className="row">
                  <button type="button" className="btn btn-primary btn-sm" onClick={() => goTab('create', 'story')}>
                    Bölümleri & Oylamayı Yönet
                  </button>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
};

/* ==========================================================================
   ACTIVE TREND RADAR PAGE (HONEST SOURCE STATUS, CACHE BADGE, 5 SUB-SCORES)
   ========================================================================== */
export const ActiveTrendRadarPage: React.FC<{
  sendTrendToCreate: (title: string, summary: string, format: 'SINGLE' | 'STORY_EPISODE') => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ sendTrendToCreate, notify }) => {
  const [radarSlice, setRadarSlice] = useState<ResourceSlice<any>>(() => createInitialSlice());
  const [fetching, setFetching] = useState(false);
  const [justScannedLive, setJustScannedLive] = useState(false);
  const [region, setRegion] = useState('ALL');
  const [language, setLanguage] = useState('ALL');
  const [fmt, setFmt] = useState('ALL');
  const [q, setQ] = useState('');
  const [importOpen, setImportOpen] = useState(false);
  const [csvText, setCsvText] = useState('');
  const [manualUrl, setManualUrl] = useState('');
  const [manualTitle, setManualTitle] = useState('');
  const [importError, setImportError] = useState('');
  const [ytKey, setYtKey] = useState('');
  const seqRef = useRef(0);

  const load = useCallback(async (fromLiveScan = false) => {
    const seq = ++seqRef.current;
    try {
      const res = await api.getTrendRadar({ region, fmt, q });
      setJustScannedLive(fromLiveScan);
      setRadarSlice((prev) =>
        applySliceSuccess(
          prev,
          seq,
          res,
          (r) => !(r?.candidates?.length) && !(r?.sources?.length),
        ),
      );
    } catch (e: any) {
      setRadarSlice((prev) => applySliceError(prev, seq, e));
      notify(e.message || 'Trend verileri alınamadı', 'error');
    }
  }, [region, fmt, q, notify]);

  useEffect(() => {
    load(false);
  }, [region, fmt]);

  const handleFetchLive = async () => {
    setFetching(true);
    try {
      const res = await api.fetchLiveTrends(['TR', 'GLOBAL'], true);
      notify(`${res.live_sources_ok}/${res.total_sources || res.sources?.length || '?'} canlı kaynaktan ${res.total_items_fetched} konu tarandı.`, 'ok');
      await load(true);
    } catch (e: any) {
      notify(e.message || 'Canlı tarama hatası', 'error');
    } finally {
      setFetching(false);
    }
  };

  const handleImport = async () => {
    setImportError('');
    if (!csvText.trim() && !manualTitle.trim() && !manualUrl.trim()) {
      setImportError('En az bir CSV satırı, konu başlığı veya HTTPS kaynak URL girin.');
      return;
    }
    if (manualUrl.trim() && !manualUrl.trim().startsWith('https://')) {
      setImportError('Yalnızca geçerli HTTPS adresleri kabul edilir.');
      return;
    }
    try {
      const res = await api.importManualTrends({
        csv_text: csvText || undefined,
        url: manualUrl || undefined,
        title: manualTitle || undefined,
        region: region === 'ALL' ? 'TR' : region,
        language: language === 'ALL' ? 'tr' : language,
      });
      notify(`${res.imported_count} manuel trend adayı içe aktarıldı.`, 'ok');
      setCsvText('');
      setManualUrl('');
      setManualTitle('');
      setImportOpen(false);
      await load(false);
    } catch (e: any) {
      setImportError(e.message || 'İçe aktarım başarısız');
      notify(e.message || 'İçe aktarım başarısız', 'error');
    }
  };

  const handleSaveYtKey = async () => {
    try {
      await api.saveYouTubeApiKey(ytKey);
      notify('YouTube Data API v3 anahtarı kaydedildi.', 'ok');
      setYtKey('');
      await load(false);
    } catch (e: any) {
      notify(e.message || 'API anahtarı kaydedilemedi', 'error');
    }
  };

  const data = radarSlice.data;
  const sources = data?.sources || [];
  const workingCount = sources.filter((s: any) => String(s.status || '').toLowerCase() === 'live_ok').length;
  const filteredCandidates = (data?.candidates || []).filter((c: any) =>
    language === 'ALL' ? true : String(c.language || '').toLowerCase() === language.toLowerCase(),
  );

  return (
    <div className="stack-lg">
      <div className="page-header">
        <div>
          <div className="row" style={{ gap: 8 }}>
            <h1 className="page-title">Aktif Trend Radarı</h1>
            <span className={`badge ${justScannedLive ? 'badge-ok' : 'badge-info'}`}>
              {justScannedLive ? 'Canlı Tarama Sonucu' : 'Önbellek Görünümü (Canlı Tarama Bekliyor)'}
            </span>
          </div>
          <p className="page-sub">
            Kaynak başına gerçek durum, son başarı, hata, örnek sayısı ve açıklanabilir 5 alt-skor. Önbellek verisi canlı etiketlenmez.
          </p>
        </div>
        <div className="row">
          <button type="button" className="btn" onClick={() => setImportOpen((v) => !v)}>
            <Upload size={14} aria-hidden="true" /> CSV / URL İçe Aktar
          </button>
          <button type="button" className="btn btn-primary" disabled={fetching} onClick={handleFetchLive}>
            <RefreshCw size={14} aria-hidden="true" /> {fetching ? 'Canlı Taranıyor...' : 'Canlı Trendleri Tara'}
          </button>
        </div>
      </div>

      {/* PER-SOURCE REAL STATUS TABLE (STATUS, LAST SUCCESS, ERROR, SAMPLE COUNT, LINK) */}
      <div className="panel stack-sm">
        <div className="row-between">
          <strong style={{ fontSize: 14 }}>
            Veri Kaynakları ({workingCount}/{sources.length} çalışıyor · Doğrulama: {formatShortTime(radarSlice.lastVerifiedAt)})
          </strong>
          <div className="row">
            <label htmlFor="yt-api-key-input" className="sr-only">İsteğe bağlı YouTube API v3 Anahtarı</label>
            <input
              id="yt-api-key-input"
              type="password"
              placeholder="İsteğe bağlı YouTube API v3 Anahtarı..."
              value={ytKey}
              onChange={(e) => setYtKey(e.target.value)}
              style={{ width: 240, padding: '5px 10px', fontSize: 12 }}
            />
            <button type="button" className="btn btn-sm" onClick={handleSaveYtKey} disabled={!ytKey.trim()}>
              YT Anahtarı Kaydet
            </button>
          </div>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Kaynak</th>
                <th>Durum</th>
                <th>Örnek</th>
                <th>Son Başarı</th>
                <th>Hata / Not</th>
                <th>Bağlantı</th>
              </tr>
            </thead>
            <tbody>
              {sources.length === 0 ? (
                <tr><td colSpan={6} className="muted">Kaynak kaydı bulunamadı ({statusBadgeLabel(radarSlice.status)}).</td></tr>
              ) : (
                sources.map((s: any) => (
                  <tr key={s.source_key}>
                    <td><strong>{s.display_name}</strong></td>
                    <td>
                      <span className={`badge ${s.status === 'live_ok' ? 'badge-ok' : s.status === 'needs_api_key' ? 'badge-warn' : s.status === 'ready' ? 'badge-info' : 'badge-danger'}`}>
                        <Activity size={11} aria-hidden="true" /> {String(s.status || 'unknown').toUpperCase()}
                      </span>
                    </td>
                    <td className="mono">{s.sample_count ?? '—'}</td>
                    <td className="mono" style={{ fontSize: 12 }}>{s.last_fetched_at ? formatShortTime(s.last_fetched_at) : 'Henüz yok'}</td>
                    <td style={{ fontSize: 12 }} className="muted">{s.last_error || 'Sorun yok'}</td>
                    <td>
                      {s.source_url ? (
                        <a href={s.source_url} target="_blank" rel="noreferrer" className="btn btn-sm btn-ghost">
                          <ExternalLink size={12} aria-hidden="true" /> Aç
                        </a>
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
        <div style={{ fontSize: 12 }} className="muted">
          TikTok ve Instagram için ticari ToS uyumu gereği izinsiz kazıma yapılmaz; CSV veya HTTPS URL ile manuel içe aktarım kullanılır.
        </div>
      </div>

      {importOpen && (
        <div className="panel panel-glass stack-md">
          <strong style={{ fontSize: 15 }}>Manuel CSV veya HTTPS URL İçe Aktarım</strong>
          <div className="grid-2">
            <div>
              <label htmlFor="manual-trend-url">HTTPS Kaynak URL (opsiyonel)</label>
              <input
                id="manual-trend-url"
                type="url"
                value={manualUrl}
                onChange={(e) => setManualUrl(e.target.value)}
                aria-invalid={Boolean(importError)}
                aria-describedby={importError ? 'manual-trend-error' : undefined}
                placeholder="https://..."
              />
            </div>
            <div>
              <label htmlFor="manual-trend-title">Konu Başlığı</label>
              <input
                id="manual-trend-title"
                type="text"
                value={manualTitle}
                onChange={(e) => setManualTitle(e.target.value)}
                aria-invalid={Boolean(importError)}
                aria-describedby={importError ? 'manual-trend-error' : undefined}
                placeholder="Örn: 2026 Kuantum İşlemci Atılımı"
              />
            </div>
          </div>
          <div>
            <label htmlFor="manual-trend-csv">CSV Satırları (title,volume,category,url)</label>
            <textarea
              id="manual-trend-csv"
              rows={3}
              value={csvText}
              onChange={(e) => setCsvText(e.target.value)}
              placeholder={'title,volume,category,url\nDerin Uzay Teleskobu Keşfi,45000,Uzay & Keşif,https://...'}
            />
          </div>
          {importError && (
            <div id="manual-trend-error" role="alert" className="badge badge-danger">
              <AlertTriangle size={12} aria-hidden="true" /> {importError}
            </div>
          )}
          <div className="row">
            <button type="button" className="btn btn-primary btn-sm" onClick={handleImport}>İçe Aktar</button>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => setImportOpen(false)}>Kapat</button>
          </div>
        </div>
      )}

      {/* FILTERS (REGION + LANGUAGE + FORMAT + SEARCH) */}
      <div className="panel row">
        <label htmlFor="radar-search" className="sr-only">Trend ara</label>
        <input
          id="radar-search"
          type="text"
          placeholder="Trend başlığı veya özet ara..."
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && load(false)}
          style={{ maxWidth: 280 }}
        />
        <label htmlFor="radar-region" className="sr-only">Bölge filtresi</label>
        <select id="radar-region" value={region} onChange={(e) => setRegion(e.target.value)} style={{ maxWidth: 160 }}>
          <option value="ALL">Tüm Bölgeler</option>
          <option value="TR">Türkiye (TR)</option>
          <option value="US">ABD (US)</option>
          <option value="GLOBAL">Küresel (GLOBAL)</option>
        </select>
        <label htmlFor="radar-lang" className="sr-only">Dil filtresi</label>
        <select id="radar-lang" value={language} onChange={(e) => setLanguage(e.target.value)} style={{ maxWidth: 140 }}>
          <option value="ALL">Tüm Diller</option>
          <option value="tr">Türkçe (TR)</option>
          <option value="en">İngilizce (EN)</option>
        </select>
        <label htmlFor="radar-fmt" className="sr-only">Format filtresi</label>
        <select id="radar-fmt" value={fmt} onChange={(e) => setFmt(e.target.value)} style={{ maxWidth: 180 }}>
          <option value="ALL">Tüm Formatlar</option>
          <option value="SINGLE">Tekil Viral (SINGLE)</option>
          <option value="STORY_EPISODE">Hikâye Bölümü</option>
        </select>
        <button type="button" className="btn btn-sm" onClick={() => load(false)}>Filtrele</button>
      </div>

      {/* OPPORTUNITY CARDS WITH 5 EXPLAINABLE SUB-SCORES & REVIEW FLAGS */}
      <div className="grid-2">
        {filteredCandidates.slice(0, 24).map((c: any) => {
          const bd = c.score_breakdown || {};
          const needsReview = c.needs_manual_review || (Array.isArray(c.risk_flags) && c.risk_flags.length > 0);
          return (
            <div key={c.id} className="panel stack-sm">
              <div className="row-between">
                <div className="row" style={{ gap: 6 }}>
                  <span className="badge badge-info">{c.region}</span>
                  <span className="badge">{String(c.language || 'tr').toUpperCase()}</span>
                  <span className="badge">{c.category}</span>
                  <span className={`badge ${c.recommended_format === 'STORY_EPISODE' ? 'badge-accent' : 'badge-ok'}`}>
                    {c.recommended_format === 'STORY_EPISODE' ? 'HİKÂYE' : 'TEKİL'}
                  </span>
                </div>
                <span className="badge badge-ok mono">Fırsat {c.opportunity_score}/100</span>
              </div>

              <div className="row-between">
                <strong style={{ fontSize: 16 }}>{c.title}</strong>
                {c.source_url && (
                  <a href={c.source_url} target="_blank" rel="noreferrer" className="btn btn-sm btn-ghost" aria-label={`${c.title} kaynağını aç`}>
                    <ExternalLink size={13} aria-hidden="true" />
                  </a>
                )}
              </div>
              <p className="muted" style={{ margin: 0, fontSize: 13 }}>{c.summary}</p>

              {/* 5 SEPARATE EXPLAINABLE SUB-SCORES */}
              <div className="row" style={{ gap: 6, fontSize: 11.5 }}>
                <span className="badge mono">Güncellik: {bd.freshness ?? '—'}</span>
                <span className="badge mono">Yükselme: {bd.velocity ?? '—'}</span>
                <span className="badge mono">Kanal Uyumu: {bd.channel_fit ?? '—'}</span>
                <span className="badge mono">Doygunluk: {bd.saturation ?? '—'}</span>
                <span className="badge mono">Kaynak Güveni: {bd.source_trust ?? '—'}</span>
                <span className={`badge mono ${(c.confidence ?? 0) < 0.55 ? 'badge-warn' : 'badge-ok'}`}>
                  Güven: {Math.round((c.confidence ?? 0.5) * 100)}%
                </span>
              </div>

              {needsReview && (
                <div className="badge badge-warn">
                  <AlertTriangle size={12} aria-hidden="true" /> Lisans/Doğruluk İncelemesi Gerekli: {(c.risk_flags || ['manual_review']).join(', ')}
                </div>
              )}

              <div className="row" style={{ fontSize: 12 }}>
                <span className="badge">Kaynak: {c.source_name}</span>
                {c.momentum_delta_pct != null ? (
                  <span className={`badge ${c.momentum_delta_pct >= 0 ? 'badge-ok' : 'badge-warn'} mono`}>
                    Doğrulanmış İvme: {c.momentum_delta_pct >= 0 ? '+' : ''}{c.momentum_delta_pct}% ({c.snapshot_count} gözlem)
                  </span>
                ) : (
                  <span className="badge badge-warn">İlk Gözlem (Veri yetersiz — düşük güven)</span>
                )}
              </div>

              {Array.isArray(c.angles) && c.angles.length > 0 && (
                <div className="stack-sm" style={{ marginTop: 6, paddingTop: 10, borderTop: '1px solid var(--border-subtle)' }}>
                  <div style={{ fontSize: 11.5, fontWeight: 700 }} className="muted">ÖZGÜN ÜRETİM AÇILARI</div>
                  {c.angles.map((ang: any) => (
                    <div key={ang.angle_id} className="row-between" style={{ fontSize: 12.5 }}>
                      <span>
                        <strong>{ang.title_tr}</strong> <span className="muted">({ang.target_duration_sec}s)</span>
                      </span>
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        onClick={() => sendTrendToCreate(ang.title_tr, ang.hook_tr, ang.format)}
                      >
                        Üret
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* CLEARLY SEPARATED OFFLINE EVERGREEN IDEAS */}
      {Array.isArray(data?.evergreen_ideas) && (
        <div className="panel stack-sm">
          <div className="row-between">
            <strong style={{ fontSize: 14 }}>Çevrimdışı Kalıcı Fikirler (Evergreen — Canlı Trend Değildir)</strong>
            <span className="badge">OFFLINE_EVERGREEN</span>
          </div>
          <div className="grid-2">
            {data.evergreen_ideas.map((ev: any) => (
              <div key={ev.id} className="row-between" style={{ padding: 10, borderRadius: 10, background: 'var(--bg-elevated)' }}>
                <div>
                  <strong>{ev.title}</strong>
                  <div className="muted" style={{ fontSize: 12 }}>{ev.note}</div>
                </div>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => sendTrendToCreate(ev.title, ev.note, ev.recommended_format)}
                >
                  Seç
                </button>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
