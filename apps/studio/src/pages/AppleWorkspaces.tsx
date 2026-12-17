import React, { useCallback, useEffect, useState } from 'react';
import {
  Check,
  FolderSearch,
  Image as ImageIcon,
  Layers,
  Play,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  TrendingUp,
  Volume2,
} from 'lucide-react';
import { api } from '../lib/api';
import { NewVideoPrefill, NewVideoWizardPage } from './NewVideoWizardPage';
import { ContentFactoryHub } from './ContentFactoryHub';
import { StoryStudioPage, StoryTimelinePage } from './StoryAndVoiceStudio';
import { PublishCenterV4View, StudioProfileSettingsV4View } from './StudioV4PublishAndWorkspace';
import { PublishAutomationHub } from './AutomationVoiceSystemHub';
import { VoxCPM2VoiceStudio } from './VoxCPM2VoiceStudio';
import { AccountsAndSetupPage } from './AccountsAndSetupPage';
import { QueueManagerPage } from './QueueManagerPage';
import { ChannelsPage, ModelsPage } from './ChannelsModelsSystem';
import { AnalyticsPage } from './PublishingAnalytics';

type NotifyFn = (
  msg: string,
  tone?: 'ok' | 'error' | 'info',
  undo?: { label: string; onUndo: () => Promise<void> | void },
) => void;

/* --------------------------------------------------------------------------
   1. ANA SAYFA (Son Videolar · Bu Hafta Ne İşe Yaradı · Hızlı Başlangıç)
   -------------------------------------------------------------------------- */
export const AppleHomePage: React.FC<{
  onOpenNewVideo: (prefill?: NewVideoPrefill) => void;
  onOpenLibrary: () => void;
  onOpenQueue: (jobId?: string) => void;
  onOpenEditor: (ref: string) => void;
  notify: NotifyFn;
}> = ({ onOpenNewVideo, onOpenLibrary, onOpenQueue, onOpenEditor }) => {
  const [bundles, setBundles] = useState<any[]>([]);
  const [digest, setDigest] = useState<any | null>(null);

  useEffect(() => {
    api.listBundles('ALL', false).then((r) => setBundles((r.bundles || []).slice(0, 6))).catch(() => {});
    api.getWeeklyDigest().then(setDigest).catch(() => {});
  }, []);

  return (
    <div className="ap5-page-pad" data-testid="page-home" style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      <div className="ap5-card" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
        <div>
          <div style={{ fontSize: 16, fontWeight: 650 }}>Bugün ne üretelim?</div>
          <div style={{ color: 'var(--ap5-label-2)', fontSize: 12.5, marginTop: 3 }}>
            Kanca, senaryo, ses, 2D/3D sahne ve altyazıyı tek yerden hazırlayın — mevcut yerel modellerle %100 cihazınızda.
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="ap5-btn plain" onClick={onOpenLibrary}>Kütüphaneyi Aç</button>
          <button type="button" className="ap5-btn primary" onClick={() => onOpenNewVideo()}>
            <Plus size={14} /> Yeni Video Başlat
          </button>
        </div>
      </div>

      {digest && (
        <section>
          <div className="ap5-section-h">
            <h2>Bu hafta ne işe yaradı</h2>
            <span>{digest.ready_videos_count} hazır video · Ort. {digest.avg_qc_score}/100 puan</span>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 12 }}>
            <div className="ap5-card">
              <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)', fontWeight: 600 }}>En Yüksek Puanlı Video</div>
              <div style={{ fontSize: 14, fontWeight: 650, marginTop: 4 }}>{digest.top_video?.title || 'Henüz video yok'}</div>
              {digest.top_video && (
                <div style={{ color: 'var(--ap5-green)', fontSize: 12, marginTop: 4, fontWeight: 600 }}>
                  {digest.top_video.qc_score}/100 · {Math.round(Number(digest.top_video.duration_sec || 0))} sn
                </div>
              )}
            </div>
            <div className="ap5-card">
              <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)', fontWeight: 600 }}>Öne Çıkan Çıkarımlar</div>
              <ul style={{ margin: '6px 0 0', paddingLeft: 16, fontSize: 12.2, color: 'var(--ap5-label-2)', lineHeight: 1.5 }}>
                {(digest.insights || []).slice(0, 2).map((line: string, i: number) => (
                  <li key={i}>{line}</li>
                ))}
              </ul>
            </div>
            <div className="ap5-card">
              <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)', fontWeight: 600 }}>Sıradaki 3 Konu Önerisi</div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 6 }}>
                {(digest.recommended_next_topics || []).slice(0, 3).map((t: any) => (
                  <button
                    key={t.id}
                    type="button"
                    className="ap5-btn plain"
                    style={{ justifyContent: 'space-between', width: '100%' }}
                    onClick={() => onOpenNewVideo({ title: t.title, category: t.category })}
                  >
                    <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{t.title}</span>
                    <span style={{ color: 'var(--ap5-blue)' }}>Üret</span>
                  </button>
                ))}
              </div>
            </div>
          </div>
        </section>
      )}

      <section>
        <div className="ap5-section-h">
          <h2>Son Videolar</h2>
          <button type="button" className="ap5-btn plain" style={{ height: 22, fontSize: 11.5 }} onClick={onOpenLibrary}>
            Tümü
          </button>
          <button type="button" className="ap5-btn plain" style={{ height: 22, fontSize: 11.5 }} onClick={() => onOpenQueue()}>
            Üretim Kuyruğu
          </button>
        </div>
        <div className="ap5-poster-grid">
          {bundles.map((b) => (
            <button key={b.id} type="button" className="ap5-tile" onClick={() => onOpenEditor(b.id)}>
              <div className="ap5-poster">
                {b.selected_cover_url ? <img src={b.selected_cover_url} alt={b.title} /> : null}
                <span className="ap5-dur">
                  {Math.floor(Number(b.duration_sec || 0) / 60)}:{String(Math.round(Number(b.duration_sec || 0)) % 60).padStart(2, '0')}
                </span>
              </div>
              <div className="ap5-cap">{b.title}</div>
              <div className="ap5-meta">
                <i className="ap5-dot" />
                <span>Hazır</span>
              </div>
            </button>
          ))}
        </div>
      </section>
    </div>
  );
};

/* --------------------------------------------------------------------------
   2. YENİ VİDEO HUB (Birleşik 3 Adımlı Stüdyo · Hikâye Serisi)
   -------------------------------------------------------------------------- */
export const AppleCreateHubPage: React.FC<{
  subMode: 'wizard' | 'story';
  prefill: NewVideoPrefill | null;
  storySubView: 'studio' | 'timeline';
  setStorySubView: (v: 'studio' | 'timeline') => void;
  selectedStoryEpId: string;
  setSelectedStoryEpId: (id: string) => void;
  onJobQueued: (jobId?: string) => void;
  onOpenLibrary: () => void;
  onOpenPublish: () => void;
  onOpenVoice: () => void;
  notify: NotifyFn;
}> = ({
  subMode,
  prefill,
  storySubView,
  setStorySubView,
  selectedStoryEpId,
  setSelectedStoryEpId,
  onJobQueued,
  onOpenLibrary,
  onOpenPublish,
  onOpenVoice,
  notify,
}) => {
  if (subMode === 'story') {
    return (
      <div className="ap5-page-pad">
        {storySubView === 'studio' ? (
          <StoryStudioPage
            lang="tr"
            selectedEpisodeId={selectedStoryEpId}
            onSelectEpisode={setSelectedStoryEpId}
            notify={notify}
            navigate={(tab: string) => {
              if (tab === 'story_timeline') setStorySubView('timeline');
              else if (tab === 'voice_studio') onOpenVoice();
              else if (tab === 'queue') onJobQueued();
              else onOpenLibrary();
            }}
          />
        ) : (
          <StoryTimelinePage
            lang="tr"
            selectedEpisodeId={selectedStoryEpId}
            onSelectEpisode={setSelectedStoryEpId}
            notify={notify}
            navigate={(tab: string) => {
              if (tab === 'story_studio') setStorySubView('studio');
              else if (tab === 'voice_studio') onOpenVoice();
              else if (tab === 'queue') onJobQueued();
              else onOpenLibrary();
            }}
          />
        )}
      </div>
    );
  }

  return (
    <div className="ap5-page-pad">
      <NewVideoWizardPage prefill={prefill} onJobQueued={onJobQueued} onOpenPublish={onOpenPublish} notify={notify} />
    </div>
  );
};

/* --------------------------------------------------------------------------
   3. KAPAK STÜDYOSU (3 Tıklama Odaklı Kapak Adayı Üret & Seç)
   -------------------------------------------------------------------------- */
export const AppleCoverStudioPage: React.FC<{ notify: NotifyFn }> = ({ notify }) => {
  const [bundles, setBundles] = useState<any[]>([]);
  const [selectedId, setSelectedId] = useState<string>('');
  const [headline, setHeadline] = useState('');
  const [kicker, setKicker] = useState('YENİ ARAŞTIRMA');
  const [busy, setBusy] = useState(false);

  const loadBundles = useCallback(async () => {
    const r = await api.listBundles('ALL', false);
    const list = r.bundles || [];
    setBundles(list);
    if (!selectedId && list.length > 0) {
      setSelectedId(list[0].id);
      setHeadline(list[0].title || '');
    }
  }, [selectedId]);

  useEffect(() => {
    loadBundles().catch(() => {});
  }, [loadBundles]);

  const current = bundles.find((b) => b.id === selectedId) || bundles[0];
  const candidates: any[] = current?.cover_candidates || current?.cover_candidates_json || [];

  const handleGenerateCovers = async () => {
    if (!current) return;
    setBusy(true);
    try {
      await api.bundleThumbnailStudio(current.id, {
        headline: headline || current.title,
        kicker,
      });
      await loadBundles();
      notify('3 yeni kapak adayı üretildi.', 'ok');
    } catch (e: any) {
      notify(e?.message || 'Kapak üretilemedi', 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ap5-page-pad" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div className="ap5-card" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 180px auto', gap: 10, alignItems: 'end' }}>
        <div>
          <label className="vf4-label">Video Seç</label>
          <select
            className="vf4-input"
            value={current?.id || ''}
            onChange={(e) => {
              const id = e.target.value;
              setSelectedId(id);
              const found = bundles.find((b) => b.id === id);
              if (found) setHeadline(found.title || '');
            }}
          >
            {bundles.map((b) => (
              <option key={b.id} value={b.id}>{b.title}</option>
            ))}
          </select>
        </div>
        <div>
          <label className="vf4-label">Kapak Başlığı</label>
          <input className="vf4-input" value={headline} onChange={(e) => setHeadline(e.target.value)} />
        </div>
        <div>
          <label className="vf4-label">Üst Rozet</label>
          <input className="vf4-input" value={kicker} onChange={(e) => setKicker(e.target.value)} />
        </div>
        <button type="button" className="ap5-btn primary" disabled={busy || !current} onClick={handleGenerateCovers}>
          <ImageIcon size={14} /> {busy ? 'Üretiliyor...' : '3 Kapak Üret'}
        </button>
      </div>

      {current && (
        <div className="ap5-poster-grid" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(195px, 1fr))' }}>
          {candidates.map((c: any, idx: number) => {
            const covUrl = c.url || `/api/v1/bundles/${encodeURIComponent(current.id)}/asset/cover_${idx + 1}`;
            const covIdx = c.index || idx + 1;
            return (
              <button
                key={covIdx}
                type="button"
                className={`ap5-tile ${c.selected ? 'sel' : ''}`}
                onClick={async () => {
                  const res = await api.selectBundleCover(current.id, covIdx);
                  await loadBundles();
                  notify(`Kapak #${covIdx} aktif edildi`, 'ok', {
                    label: 'Geri al',
                    onUndo: async () => {
                      await api.selectBundleCover(current.id, Number(res.previous_index || 1));
                      await loadBundles();
                    },
                  });
                }}
              >
                <div className="ap5-poster">
                  <img src={covUrl} alt={`Kapak ${covIdx}`} />
                  <span className="ap5-dur">Puan {Math.round(Number(c.score || 90))}</span>
                </div>
                <div className="ap5-cap">{c.label || `Kapak Adayı ${covIdx}`}</div>
                <div className="ap5-meta">
                  <i className={`ap5-dot ${c.selected ? '' : 'gray'}`} />
                  <span>{c.selected ? 'Aktif Kapak' : 'Seçmek için tıkla'}</span>
                </div>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
};

/* --------------------------------------------------------------------------
   4. MARKA KASASI & STOK / YEREL B-ROLL HAVUZU
   -------------------------------------------------------------------------- */
export const AppleBrandVaultPage: React.FC<{
  onOpenQueue: (jobId?: string) => void;
  onOpenLibrary: () => void;
  notify: NotifyFn;
}> = ({ onOpenQueue, onOpenLibrary, notify }) => {
  const [tab, setTab] = useState<'broll' | 'vault'>('broll');
  const [cfg, setCfg] = useState<any | null>(null);
  const [localDir, setLocalDir] = useState('');
  const [pexelsKey, setPexelsKey] = useState('');
  const [pixabayKey, setPixabayKey] = useState('');
  const [query, setQuery] = useState('ocean deep light');
  const [results, setResults] = useState<any[]>([]);
  const [searching, setSearching] = useState(false);

  const loadBRoll = useCallback(async () => {
    const c = await api.getBRollConfig();
    setCfg(c);
    setLocalDir(c.local_broll_dir || '');
  }, []);

  useEffect(() => {
    loadBRoll().catch(() => {});
  }, [loadBRoll]);

  const handleSaveCfg = async () => {
    try {
      const saved = await api.saveBRollConfig({
        local_broll_dir: localDir,
        pexels_api_key: pexelsKey || undefined,
        pixabay_api_key: pixabayKey || undefined,
      });
      setCfg(saved);
      setPexelsKey('');
      setPixabayKey('');
      notify('B-Roll kaynak ayarları DPAPI ile kaydedildi.', 'ok');
    } catch (e: any) {
      notify(e?.message || 'Kaydedilemedi', 'error');
    }
  };

  const handleSearch = async () => {
    setSearching(true);
    try {
      const r = await api.searchBRoll({ query, orientation: 'portrait', limit: 8 });
      setResults(r.items || []);
      notify(`${(r.items || []).length} B-Roll sonucu bulundu.`, 'info');
    } catch (e: any) {
      notify(e?.message || 'Arama başarısız', 'error');
    } finally {
      setSearching(false);
    }
  };

  return (
    <div className="ap5-page-pad" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div className="ap5-seg" style={{ alignSelf: 'flex-start' }}>
        <button type="button" className={`ap5-seg-btn ${tab === 'broll' ? 'on' : ''}`} onClick={() => setTab('broll')}>
          Stok & Yerel B-Roll Havuzu
        </button>
        <button type="button" className={`ap5-seg-btn ${tab === 'vault' ? 'on' : ''}`} onClick={() => setTab('vault')}>
          Kanal DNA & Ses/Görsel Kasası
        </button>
      </div>

      {tab === 'broll' ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="ap5-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <strong>Yerel B-Roll Klasörü ve Ücretsiz Stok Sağlayıcılar (Mevcut 2D/3D Hatta Ek)</strong>
              <span style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>
                Yerel: {cfg?.local_media_count ?? 0} dosya · Pexels: {cfg?.pexels_configured ? 'Bağlı' : 'Opsiyonel'} · Pixabay: {cfg?.pixabay_configured ? 'Bağlı' : 'Opsiyonel'}
              </span>
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: '1.5fr 1fr 1fr auto', gap: 8, alignItems: 'end' }}>
              <div>
                <label className="vf4-label">Yerel B-Roll Klasörü</label>
                <input className="vf4-input" value={localDir} onChange={(e) => setLocalDir(e.target.value)} />
              </div>
              <div>
                <label className="vf4-label">Pexels API Anahtarı (İsteğe bağlı)</label>
                <input className="vf4-input" type="password" autoComplete="new-password" placeholder={cfg?.pexels_configured ? 'Kayıtlı (DPAPI)' : 'Anahtar yapıştırın'} value={pexelsKey} onChange={(e) => setPexelsKey(e.target.value)} />
              </div>
              <div>
                <label className="vf4-label">Pixabay API Anahtarı (İsteğe bağlı)</label>
                <input className="vf4-input" type="password" autoComplete="new-password" placeholder={cfg?.pixabay_configured ? 'Kayıtlı (DPAPI)' : 'Anahtar yapıştırın'} value={pixabayKey} onChange={(e) => setPixabayKey(e.target.value)} />
              </div>
              <button type="button" className="ap5-btn primary" onClick={handleSaveCfg}>Kaydet</button>
            </div>
          </div>

          <div className="ap5-card" style={{ display: 'flex', gap: 8 }}>
            <input className="vf4-input" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Sahne görseli veya B-Roll ara..." />
            <button type="button" className="ap5-btn primary" disabled={searching} onClick={handleSearch}>
              <Search size={14} /> {searching ? 'Aranıyor...' : 'B-Roll Ara'}
            </button>
          </div>

          {results.length > 0 && (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(220px, 1fr))', gap: 12 }}>
              {results.map((it) => (
                <div key={it.id} className="ap5-card">
                  <div style={{ fontSize: 11, color: 'var(--ap5-blue)', fontWeight: 600 }}>{it.source.toUpperCase()} · {it.kind}</div>
                  <div style={{ fontSize: 13, fontWeight: 600, marginTop: 4 }}>{it.title}</div>
                  <div style={{ fontSize: 11, color: 'var(--ap5-label-2)', marginTop: 4, wordBreak: 'break-all' }}>{it.path}</div>
                </div>
              ))}
            </div>
          )}
        </div>
      ) : (
        <ContentFactoryHub onOpenProjects={onOpenLibrary} onOpenQueue={onOpenQueue} notify={notify} />
      )}
    </div>
  );
};

export const AppleStoryWorkspacePage: React.FC<{
  subView: 'studio' | 'timeline';
  setSubView: (v: 'studio' | 'timeline') => void;
  selectedStoryEpId: string;
  setSelectedStoryEpId: (id: string) => void;
  onJobQueued: (jobId?: string) => void;
  onOpenLibrary: () => void;
  onOpenVoice: () => void;
  notify: NotifyFn;
}> = ({
  subView,
  setSubView,
  selectedStoryEpId,
  setSelectedStoryEpId,
  onJobQueued,
  onOpenLibrary,
  onOpenVoice,
  notify,
}) => (
  <div className="ap5-page-pad">
    {subView === 'studio' ? (
      <StoryStudioPage
        lang="tr"
        selectedEpisodeId={selectedStoryEpId}
        onSelectEpisode={setSelectedStoryEpId}
        notify={notify}
        navigate={(tab: string, param?: string) => {
          if (tab === 'story_timeline') setSubView('timeline');
          else if (tab === 'voice_studio') onOpenVoice();
          else if (tab === 'queue') onJobQueued(param);
          else onOpenLibrary();
        }}
      />
    ) : (
      <StoryTimelinePage
        lang="tr"
        selectedEpisodeId={selectedStoryEpId}
        onSelectEpisode={setSelectedStoryEpId}
        notify={notify}
        navigate={(tab: string, param?: string) => {
          if (tab === 'story_studio') setSubView('studio');
          else if (tab === 'voice_studio') onOpenVoice();
          else if (tab === 'queue') onJobQueued(param);
          else onOpenLibrary();
        }}
      />
    )}
  </div>
);

export const AppleQueueWorkspacePage: React.FC<{
  hardwareLive: any | null;
  onRefreshTelemetry: () => void;
  onOpenEditor: (ref: string) => void;
  initialQueueJobId?: string | null;
  notify: NotifyFn;
}> = ({ hardwareLive, onRefreshTelemetry, onOpenEditor, initialQueueJobId, notify }) => {
  const [pruning, setPruning] = useState(false);

  const handleCleanupCache = async () => {
    setPruning(true);
    try {
      const r = await api.cleanupWorkCache();
      onRefreshTelemetry();
      notify(`${r.removed_dirs} geçici render klasörü temizlendi (${r.freed_mb} MB açıldı).`, 'ok');
    } catch (e: any) {
      notify(e?.message || 'Önbellek temizlenemedi', 'error');
    } finally {
      setPruning(false);
    }
  };

  return (
    <div className="ap5-page-pad" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div className="ap5-card" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
        <div>
          <strong>Donanım & Geçici Render Alanı</strong>
          <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>
            {hardwareLive?.gpu?.gpu_name || 'RTX 3060 Ti'} · {hardwareLive?.gpu?.temp_c ?? '—'}°C · VRAM{' '}
            {hardwareLive?.gpu?.vram_used_gb ?? 0} / {hardwareLive?.gpu?.vram_total_gb ?? 8} GB · Geçici work alanı:{' '}
            {hardwareLive?.work_cache_mb ?? 0} MB
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="ap5-btn plain" onClick={onRefreshTelemetry}>
            <RefreshCw size={13} /> Yenile
          </button>
          <button type="button" className="ap5-btn plain" disabled={pruning} onClick={handleCleanupCache}>
            <FolderSearch size={13} /> {pruning ? 'Temizleniyor...' : 'Yarım Kalan Önbelleği Temizle'}
          </button>
        </div>
      </div>
      <QueueManagerPage initialJobId={initialQueueJobId} onOpenEditor={onOpenEditor} notify={notify} />
    </div>
  );
};

/* --------------------------------------------------------------------------
   5. TAKVİM & YAYIN (7 Günlük Görsel Izgara + Yayın Merkezi + Otomasyon + Analiz)
   -------------------------------------------------------------------------- */
const DAYS = ['Pazartesi', 'Salı', 'Çarşamba', 'Perşembe', 'Cuma', 'Cumartesi', 'Pazar'];
const SLOTS = ['12:00', '18:00', '21:00'];

export const AppleCalendarPublishPage: React.FC<{
  subTab: 'calendar' | 'publish' | 'automation' | 'analytics';
  onOpenEditor: (ref: string) => void;
  onStopsChanged: () => void;
  notify: NotifyFn;
}> = ({ subTab, onOpenEditor, onStopsChanged, notify }) => {
  const [bundles, setBundles] = useState<any[]>([]);
  const [slotMap, setSlotMap] = useState<Record<string, string>>({});

  useEffect(() => {
    api.listBundles('ALL', false).then((r) => setBundles(r.bundles || [])).catch(() => {});
  }, []);

  if (subTab === 'publish') {
    return (
      <div className="ap5-page-pad">
        <PublishCenterV4View onOpenEditor={onOpenEditor} onStopsChanged={onStopsChanged} notify={notify} />
      </div>
    );
  }
  if (subTab === 'automation') {
    return (
      <div className="ap5-page-pad">
        <PublishAutomationHub initialSubTab="automation_center" onStopsChanged={onStopsChanged} notify={notify} />
      </div>
    );
  }
  if (subTab === 'analytics') {
    return <AppleAnalyticsPage notify={notify} />;
  }

  return (
    <div className="ap5-page-pad" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div className="ap5-card" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div>
          <div style={{ fontSize: 15, fontWeight: 650 }}>Haftalık Görsel Yayın Takvimi</div>
          <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>
            Türkiye en yüksek izlenme saatleri (12:00 · 18:00 · 21:00). Yayın kilidi açıkken dış paylaşım yapılmaz, slotlar yerel plan olarak hazırlanır.
          </div>
        </div>
        <span style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>{bundles.length} hazır video</span>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(7, minmax(120px, 1fr))', gap: 8, overflowX: 'auto' }}>
        {DAYS.map((day) => (
          <div key={day} className="ap5-card" style={{ padding: 10, display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div style={{ fontSize: 12.5, fontWeight: 650, textAlign: 'center', paddingBottom: 4, borderBottom: '0.5px solid var(--ap5-sep)' }}>{day}</div>
            {SLOTS.map((slot) => {
              const key = `${day}-${slot}`;
              const assignedId = slotMap[key] || '';
              return (
                <div key={key} style={{ background: 'var(--ap5-content)', borderRadius: 8, padding: 6, border: '0.5px solid var(--ap5-sep)' }}>
                  <div style={{ fontSize: 11, fontWeight: 600, color: 'var(--ap5-blue)', marginBottom: 4 }}>{slot}</div>
                  <select
                    className="vf4-input"
                    style={{ padding: '4px 6px', fontSize: 11 }}
                    value={assignedId}
                    onChange={(e) => {
                      const val = e.target.value;
                      setSlotMap((prev) => ({ ...prev, [key]: val }));
                      if (val) notify(`${day} ${slot} slotu planlandı`, 'ok');
                    }}
                  >
                    <option value="">Boş slot</option>
                    {bundles.map((b) => (
                      <option key={b.id} value={b.id}>{b.title}</option>
                    ))}
                  </select>
                </div>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
};

/* --------------------------------------------------------------------------
   6. ANALİZ ("Bu Hafta Ne İşe Yaradı" + Tam Analitik)
   -------------------------------------------------------------------------- */
export const AppleAnalyticsPage: React.FC<{ notify: NotifyFn }> = ({ notify }) => {
  const [digest, setDigest] = useState<any | null>(null);

  useEffect(() => {
    api.getWeeklyDigest().then(setDigest).catch(() => {});
  }, []);

  return (
    <div className="ap5-page-pad" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {digest && (
        <div className="ap5-card">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
            <TrendingUp size={16} color="var(--ap5-blue)" />
            <strong style={{ fontSize: 14.5 }}>Haftalık Özet · Bu Hafta Ne İşe Yaradı</strong>
          </div>
          <div className="ap5-list" style={{ marginBottom: 10 }}>
            <div className="ap5-row"><span>Hazır Video</span><span>{digest.ready_videos_count}</span></div>
            <div className="ap5-row"><span>Ortalama Kalite Puanı</span><span>{digest.avg_qc_score}/100</span></div>
            <div className="ap5-row"><span>İdeal Süre Ortalaması</span><span>{digest.ideal_duration_sec} sn</span></div>
          </div>
          <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12.5, color: 'var(--ap5-label-2)', lineHeight: 1.55 }}>
            {(digest.insights || []).map((x: string, i: number) => <li key={i}>{x}</li>)}
          </ul>
        </div>
      )}
      <AnalyticsPage notify={notify} />
    </div>
  );
};

/* --------------------------------------------------------------------------
   7. SES STÜDYOSU (3-Sürgülü Mikser + Türkçe Telaffuz Sözlüğü + Ses Klonlama)
   -------------------------------------------------------------------------- */
export const AppleVoiceStudioPage: React.FC<{ notify: NotifyFn }> = ({ notify }) => (
  <VoxCPM2VoiceStudio notify={notify} />
);

/* --------------------------------------------------------------------------
   8. AYARLAR & SİSTEM (Hesaplar · Kuyruk & Önbellek · Kanallar · Modeller · Görünüm)
   -------------------------------------------------------------------------- */
export const AppleSettingsPage: React.FC<{
  tab: 'accounts' | 'queue' | 'channels' | 'models' | 'system';
  themePref: 'system' | 'dark' | 'light';
  onThemePrefChange: (p: 'system' | 'dark' | 'light') => void;
  hardwareLive: any | null;
  onRefreshTelemetry: () => void;
  onOpenWizard: () => void;
  onOpenEditor: (ref: string) => void;
  initialQueueJobId?: string | null;
  notify: NotifyFn;
}> = ({
  tab,
  themePref,
  onThemePrefChange,
  hardwareLive,
  onRefreshTelemetry,
  onOpenWizard,
  onOpenEditor,
  initialQueueJobId,
  notify,
}) => {
  const [devMode, setDevMode] = useState(false);
  const [pruning, setPruning] = useState(false);

  const handleCleanupCache = async () => {
    setPruning(true);
    try {
      const r = await api.cleanupWorkCache();
      onRefreshTelemetry();
      notify(`${r.removed_dirs} geçici render klasörü temizlendi (${r.freed_mb} MB açıldı).`, 'ok');
    } catch (e: any) {
      notify(e?.message || 'Önbellek temizlenemedi', 'error');
    } finally {
      setPruning(false);
    }
  };

  if (tab === 'accounts') {
    return (
      <div className="ap5-page-pad">
        <AccountsAndSetupPage notify={notify} />
      </div>
    );
  }
  if (tab === 'queue') {
    return (
      <div className="ap5-page-pad" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div className="ap5-card" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
          <div>
            <strong>Donanım & Geçici Render Alanı</strong>
            <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>
              {hardwareLive?.gpu?.gpu_name || 'RTX 3060 Ti'} · {hardwareLive?.gpu?.temp_c ?? '—'}°C · VRAM{' '}
              {hardwareLive?.gpu?.vram_used_gb ?? 0} / {hardwareLive?.gpu?.vram_total_gb ?? 8} GB · Geçici work alanı:{' '}
              {hardwareLive?.work_cache_mb ?? 0} MB
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="button" className="ap5-btn plain" onClick={onRefreshTelemetry}>
              <RefreshCw size={13} /> Yenile
            </button>
            <button type="button" className="ap5-btn plain" disabled={pruning} onClick={handleCleanupCache}>
              <FolderSearch size={13} /> {pruning ? 'Temizleniyor...' : 'Yarım Kalan Önbelleği Temizle'}
            </button>
          </div>
        </div>
        <QueueManagerPage initialJobId={initialQueueJobId} onOpenEditor={onOpenEditor} notify={notify} />
      </div>
    );
  }
  if (tab === 'channels') {
    return (
      <div className="ap5-page-pad">
        <ChannelsPage notify={notify} />
      </div>
    );
  }
  if (tab === 'models') {
    return (
      <div className="ap5-page-pad">
        <ModelsPage notify={notify} />
      </div>
    );
  }

  return (
    <div className="ap5-page-pad" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div className="ap5-card" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
        <div>
          <strong>Görünüm</strong>
          <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>
            Apple HIG gereği varsayılan olarak Windows açık/koyu ayarını izler; isterseniz aşağıdan sabitleyebilirsiniz.
          </div>
        </div>
        <div className="ap5-seg">
          <button type="button" className={`ap5-seg-btn ${themePref === 'system' ? 'on' : ''}`} onClick={() => onThemePrefChange('system')}>Sistem</button>
          <button type="button" className={`ap5-seg-btn ${themePref === 'dark' ? 'on' : ''}`} onClick={() => onThemePrefChange('dark')}>Koyu</button>
          <button type="button" className={`ap5-seg-btn ${themePref === 'light' ? 'on' : ''}`} onClick={() => onThemePrefChange('light')}>Açık</button>
        </div>
      </div>

      <div className="ap5-card" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
        <div>
          <strong>Disk & Bakım</strong>
          <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>
            Geçici render klasör boyutu: {hardwareLive?.work_cache_mb ?? 0} MB (bitmiş kütüphane videolarına dokunulmaz).
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="ap5-btn plain" onClick={onOpenWizard}>İlk Açılış Sihirbazı</button>
          <button type="button" className="ap5-btn plain" disabled={pruning} onClick={handleCleanupCache}>
            {pruning ? 'Temizleniyor...' : 'Geçici Dosyaları Temizle'}
          </button>
        </div>
      </div>

      <div className="ap5-card" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div>
          <strong>Geliştirici Modu</strong>
          <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>
            SBOM, ticari lisans dökümleri, n8n BYO iş akışları ve ileri düzey sistem tarama araçlarını gösterir.
          </div>
        </div>
        <button type="button" className={`ap5-btn ${devMode ? 'primary' : 'plain'}`} onClick={() => setDevMode((v) => !v)}>
          <Layers size={14} /> {devMode ? 'Açık' : 'Kapalı'}
        </button>
      </div>

      {devMode && (
        <StudioProfileSettingsV4View initialSection="defaults" onOpenWizard={onOpenWizard} notify={notify} />
      )}
    </div>
  );
};
