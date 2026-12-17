import React, { useEffect, useRef, useState } from 'react';
import {
  CheckCircle2,
  Clapperboard,
  Download,
  Film,
  Image as ImageIcon,
  Layers,
  ListVideo,
  Sparkles,
  Upload,
  X,
} from 'lucide-react';
import { api } from '../lib/api';
import { Lang, ScreenId } from '../lib/i18n';
import { ContentStudioPage, QueuePage } from './OverviewAndStudio';
import { StoryStudioPage, StoryTimelinePage } from './StoryAndVoiceStudio';
import { LibraryPage, QualityControlPage } from './LibraryAndQC';

/* ==========================================================================
   LIQUID GLASS BUNDLE / COVER / BANNER / METADATA CINEMA DRAWER
   ========================================================================== */
export const BundleCinemaDrawer: React.FC<{
  bundle: any;
  onClose: () => void;
  onUpdated: (b: any) => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ bundle, onClose, onUpdated, notify }) => {
  const [saving, setSaving] = useState(false);
  const [repairingAudio, setRepairingAudio] = useState(false);
  const [title, setTitle] = useState(bundle.title || '');
  const [ytTitle, setYtTitle] = useState(bundle.platform_metadata?.youtube_shorts?.title || bundle.title || '');
  const [ytDesc, setYtDesc] = useState(bundle.platform_metadata?.youtube_shorts?.description || '');
  const [igCaption, setIgCaption] = useState(bundle.platform_metadata?.instagram_reels?.caption || '');
  const [ttCaption, setTtCaption] = useState(bundle.platform_metadata?.tiktok?.caption || '');
  const [selectedIdx, setSelectedIdx] = useState<number>(() => {
    const found = (bundle.cover_candidates || []).find((c: any) => c.selected);
    return found ? found.index : 1;
  });
  const [cropGuide, setCropGuide] = useState<'none' | 'youtube_shorts' | 'instagram_reels' | 'tiktok'>('youtube_shorts');
  const [multiCutBusy, setMultiCutBusy] = useState(false);
  const [multiCutRes, setMultiCutRes] = useState<any | null>(null);
  const [nleBusy, setNleBusy] = useState(false);
  const [nleRes, setNleRes] = useState<any | null>(null);
  const [thumbStudioBusy, setThumbStudioBusy] = useState(false);
  const [thumbStudioRes, setThumbStudioRes] = useState<any | null>(null);
  const [mobileThumbTest, setMobileThumbTest] = useState(false);

  const handleSave = async (newCoverIdx?: number) => {
    setSaving(true);
    const idx = newCoverIdx ?? selectedIdx;
    try {
      const updated = await api.updateBundle(bundle.id, {
        title,
        selected_cover_index: idx,
        platform_metadata: {
          ...(bundle.platform_metadata || {}),
          youtube_shorts: {
            ...(bundle.platform_metadata?.youtube_shorts || {}),
            title: ytTitle,
            description: ytDesc,
          },
          instagram_reels: {
            ...(bundle.platform_metadata?.instagram_reels || {}),
            caption: igCaption,
          },
          tiktok: {
            ...(bundle.platform_metadata?.tiktok || {}),
            caption: ttCaption,
          },
        },
      });
      setSelectedIdx(idx);
      onUpdated(updated);
      notify('Kapak ve platform metadatası güncellendi.', 'ok');
    } catch (e: any) {
      notify(e.message || 'Güncelleme başarısız', 'error');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="cs3-backdrop" onClick={onClose}>
      <div
        className="cs3-drawer stack-md"
        role="dialog"
        aria-modal="true"
        aria-labelledby="drawer-bundle-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="row-between">
          <div>
            <span className="badge badge-accent">{bundle.content_type}</span>
            <h2 id="drawer-bundle-title" className="panel-title" style={{ fontSize: 20, marginTop: 6 }}>{bundle.title}</h2>
            <span className="muted mono" style={{ fontSize: 12 }}>
              {bundle.resolution} · {bundle.duration_sec} sn · SHA-256: {String(bundle.video_sha256 || '').slice(0, 14)}
            </span>
          </div>
          <div className="row">
            <button
              type="button"
              className="btn btn-sm"
              disabled={repairingAudio}
              onClick={async () => {
                setRepairingAudio(true);
                try {
                  const res = await api.repairBundleAudio(bundle.id);
                  const tp = res?.after?.true_peak_dbtp;
                  const lufs = res?.after?.integrated_lufs;
                  notify(`Ses dinamikleri onarıldı (${lufs ?? -14} LUFS · ${tp ?? -1.5} dBTP).`, 'ok');
                } catch (e: any) {
                  notify(e.message || 'Ses limiter onarımı başarısız', 'error');
                } finally {
                  setRepairingAudio(false);
                }
              }}
            >
              {repairingAudio ? 'Onarılıyor...' : 'Ses Limiter Onar (-14 LUFS)'}
            </button>
            <a className="btn btn-primary btn-sm" href={bundle.export_zip_url} download>
              <Download size={14} aria-hidden="true" /> Yayın Paketini İndir (ZIP)
            </a>
            <button type="button" className="btn btn-sm btn-ghost" onClick={onClose} aria-label="Önizleme çekmecesini kapat">
              <X size={16} aria-hidden="true" />
            </button>
          </div>
        </div>

        <div className="grid-2">
          {/* 9:16 CINEMA VIDEO PLAYER + PLATFORM SAFE-ZONE CROP PREVIEW */}
          <div className="stack-sm">
            <div className="row-between">
              <strong style={{ fontSize: 12.5 }}>Platform Kırpma & Güvenli Alan Önizleme</strong>
              <div className="row" style={{ gap: 4 }}>
                {(
                  [
                    ['none', 'Temiz'],
                    ['youtube_shorts', 'Shorts'],
                    ['instagram_reels', 'Reels'],
                    ['tiktok', 'TikTok'],
                  ] as const
                ).map(([k, lbl]) => (
                  <button
                    key={k}
                    type="button"
                    className={`btn btn-sm ${cropGuide === k ? 'btn-primary' : 'btn-ghost'}`}
                    onClick={() => setCropGuide(k)}
                    aria-pressed={cropGuide === k}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
            </div>
            <div className="cs3-crop-frame">
              <video
                src={bundle.video_url}
                poster={bundle.selected_cover_url}
                controls
                playsInline
                style={{ width: '100%', display: 'block', maxHeight: 500, background: '#05060a' }}
              />
              {cropGuide !== 'none' && (
                <div className="cs3-crop-guide" aria-label={`${cropGuide} güvenli alan rehberi`}>
                  <div style={{ position: 'absolute', top: 0, left: 0, right: 0, height: '10%', background: 'rgba(201,51,56,0.22)', borderBottom: '1px dashed rgba(255,255,255,0.5)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 10, fontWeight: 700, color: '#fff', letterSpacing: '0.06em' }}>
                    ÜST ARAYÜZ BÖLGESİ ({cropGuide.replace('_', ' ').toUpperCase()})
                  </div>
                  <div style={{ position: 'absolute', right: 0, top: '34%', bottom: '18%', width: '18%', background: 'rgba(244,185,66,0.2)', borderLeft: '1px dashed rgba(244,185,66,0.8)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 9, fontWeight: 700, color: '#fef08a', writingMode: 'vertical-rl' }}>
                    BEĞENİ / YORUM
                  </div>
                  <div style={{ position: 'absolute', left: 0, right: 0, bottom: 0, height: cropGuide === 'tiktok' ? '22%' : '18%', background: 'rgba(201,51,56,0.22)', borderTop: '1px dashed rgba(255,255,255,0.5)', display: 'flex', alignItems: 'flex-start', justifyContent: 'center', paddingTop: 6, fontSize: 9.5, fontWeight: 700, color: '#fff', letterSpacing: '0.05em' }}>
                    ALT AÇIKLAMA &amp; KANAL BUTONU (YAZI KOYMAYIN)
                  </div>
                </div>
              )}
            </div>
            {bundle.qc_summary?.total_score != null && (
              <div className="row-between panel" style={{ padding: '10px 14px' }}>
                <span>Bağımsız QC Skoru</span>
                <span className="badge badge-ok mono">
                  {bundle.qc_summary.total_score}/100 · {bundle.qc_summary.decision || 'PASSED'}
                </span>
              </div>
            )}

            {/* POST-PRODUCTION STUDIO 4.1: MULTI-CUT + NLE FCPXML + SMART THUMBNAILS */}
            <div className="panel stack-sm" style={{ padding: 12 }}>
              <strong style={{ fontSize: 12.5 }}>Post-Prodüksiyon Stüdyosu 4.1 (Tek Tıkla Dışa Aktarım)</strong>
              <div className="row" style={{ flexWrap: 'wrap', gap: 6 }}>
                <button
                  type="button"
                  className="btn btn-sm"
                  data-testid="drawer-multicut-btn"
                  disabled={multiCutBusy}
                  onClick={async () => {
                    setMultiCutBusy(true);
                    try {
                      const r = await api.bundleMultiCut(bundle.id);
                      setMultiCutRes(r);
                      notify(`Multi-Cut hazır (${r.cuts?.length || 0} format: 20sn Teaser, 9:16, 16:9).`, 'ok');
                    } catch (e: any) {
                      notify(e?.message || 'Multi-Cut oluşturulamadı', 'error');
                    } finally {
                      setMultiCutBusy(false);
                    }
                  }}
                >
                  {multiCutBusy ? 'Kesiliyor...' : 'Multi-Cut (Teaser + 9:16 + 16:9)'}
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  data-testid="drawer-nle-btn"
                  disabled={nleBusy}
                  onClick={async () => {
                    setNleBusy(true);
                    try {
                      const r = await api.bundleExportNLE(bundle.id);
                      setNleRes(r);
                      notify('DaVinci / Premiere / CapCut FCPXML + Stem paketi hazır.', 'ok');
                    } catch (e: any) {
                      notify(e?.message || 'NLE paketi oluşturulamadı', 'error');
                    } finally {
                      setNleBusy(false);
                    }
                  }}
                >
                  {nleBusy ? 'Hazırlanıyor...' : 'NLE Kurgu Paketi (FCPXML ZIP)'}
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  data-testid="drawer-thumbstudio-btn"
                  disabled={thumbStudioBusy}
                  onClick={async () => {
                    setThumbStudioBusy(true);
                    try {
                      const r = await api.bundleThumbnailStudio(bundle.id, { headline: title || bundle.title });
                      setThumbStudioRes(r);
                      notify(`Akıllı Kapak Stüdyosu ${r.layouts?.length || 3} kapak üretti.`, 'ok');
                    } catch (e: any) {
                      notify(e?.message || 'Akıllı kapaklar üretilemedi', 'error');
                    } finally {
                      setThumbStudioBusy(false);
                    }
                  }}
                >
                  {thumbStudioBusy ? 'Tasarlanıyor...' : 'Akıllı Kapak Stüdyosu (3 Düzen)'}
                </button>
              </div>

              {multiCutRes?.cuts && (
                <div className="row" style={{ flexWrap: 'wrap', gap: 6, paddingTop: 4 }}>
                  {multiCutRes.cuts.map((c: any, idx: number) => (
                    <a key={idx} className="btn btn-sm btn-primary" href={c.download_url || c.preview_url} download style={{ fontSize: 11 }}>
                      <Download size={12} /> {c.label || c.cut_key}
                    </a>
                  ))}
                </div>
              )}

              {nleRes?.download_url && (
                <div style={{ paddingTop: 4 }}>
                  <a className="btn btn-sm btn-primary" href={nleRes.download_url} download style={{ fontSize: 11.5 }}>
                    <Download size={12} /> {nleRes.zip_filename || 'NLE_FCPXML_Paket.zip'} İndir
                  </a>
                </div>
              )}

              {thumbStudioRes?.layouts && (
                <div className="stack-sm" style={{ paddingTop: 6 }}>
                  <div className="row-between">
                    <span style={{ fontSize: 11.5, fontWeight: 600 }}>Akıllı Kapak Önerileri</span>
                    <button
                      type="button"
                      className={`btn btn-sm ${mobileThumbTest ? 'btn-primary' : 'btn-ghost'}`}
                      onClick={() => setMobileThumbTest((v) => !v)}
                    >
                      {mobileThumbTest ? 'Normal Boyut' : '%25 Mobil Okunabilirlik Testi'}
                    </button>
                  </div>
                  <div className="grid-3">
                    {thumbStudioRes.layouts.map((ly: any, idx: number) => (
                      <div key={idx} style={{ textAlign: 'center' }}>
                        <img
                          src={ly.preview_url}
                          alt={ly.label || `Kapak ${idx + 1}`}
                          style={{
                            width: mobileThumbTest ? '42%' : '100%',
                            borderRadius: 8,
                            border: '1px solid var(--border-subtle)',
                            transition: 'width 180ms ease',
                          }}
                        />
                        <div style={{ fontSize: 10.5, marginTop: 3 }} className="muted">
                          {ly.label || ly.layout} · {ly.readability_score ?? ly.contrast_ratio ?? ''}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* 3 SCORED COVER CANDIDATES + BANNERS + METADATA */}
          <div className="stack-md">
            <div className="stack-sm">
              <strong style={{ fontSize: 13.5 }}><ImageIcon size={14} aria-hidden="true" /> 9:16 Kapak Adayları (Tıkla & Seç)</strong>
              <div className="grid-3">
                {(bundle.cover_candidates || []).map((c: any) => (
                  <button
                    key={c.index}
                    type="button"
                    onClick={() => handleSave(c.index)}
                    aria-pressed={selectedIdx === c.index}
                    style={{
                      padding: 0,
                      background: 'var(--bg-surface)',
                      color: 'inherit',
                      borderRadius: 10,
                      overflow: 'hidden',
                      cursor: 'pointer',
                      border: selectedIdx === c.index ? '2px solid var(--accent)' : '1px solid var(--border-subtle)',
                      position: 'relative',
                    }}
                  >
                    <img src={c.url} alt={c.label} style={{ width: '100%', aspectRatio: '9/16', objectFit: 'cover', display: 'block' }} />
                    <div style={{ padding: '5px 7px', fontSize: 11 }} className="row-between">
                      <span className="mono">Skor {c.score}</span>
                      {selectedIdx === c.index && <CheckCircle2 size={13} color="var(--accent)" aria-hidden="true" />}
                    </div>
                  </button>
                ))}
              </div>
            </div>

            {bundle.banner_url && (
              <div className="stack-sm">
                <strong style={{ fontSize: 13 }}>16:9 Hero / Seri Banner Önizleme</strong>
                <img
                  src={bundle.banner_url}
                  alt="Hero Banner"
                  style={{ width: '100%', borderRadius: 10, border: '1px solid var(--border-subtle)' }}
                />
              </div>
            )}

            <div className="stack-sm">
              <label>YouTube Shorts Başlığı</label>
              <input type="text" value={ytTitle} onChange={(e) => setYtTitle(e.target.value)} />
              <label>YouTube Açıklaması</label>
              <textarea rows={2} value={ytDesc} onChange={(e) => setYtDesc(e.target.value)} />
              <label>Instagram Reels Metni</label>
              <textarea rows={2} value={igCaption} onChange={(e) => setIgCaption(e.target.value)} />
              <label>TikTok Metni</label>
              <input type="text" value={ttCaption} onChange={(e) => setTtCaption(e.target.value)} />
              <div className="row">
                <button type="button" className="btn btn-primary btn-sm" disabled={saving} onClick={() => handleSave()}>
                  {saving ? 'Kaydediliyor...' : 'Metadata & Kapağı Kaydet'}
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

/* ==========================================================================
   UNIFIED CREATE HUB (`Üret`: Single 3.0 | Story | Timeline | Classic | Queue)
   ========================================================================== */
export const UnifiedCreateHub: React.FC<{
  lang: Lang;
  initialSubTab?: string;
  prefillTopic?: { title: string; summary: string; format: 'SINGLE' | 'STORY_EPISODE' } | null;
  selectedEpisodeId?: string;
  onSelectEpisode: (id: string) => void;
  openBundleDrawer: (bundle: any) => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ lang, initialSubTab, prefillTopic, selectedEpisodeId, onSelectEpisode, openBundleDrawer, notify }) => {
  const [tab, setTab] = useState<string>(initialSubTab || 'single');
  const [topicTitle, setTopicTitle] = useState(prefillTopic?.title || 'Mariana Çukuru: Zifiri Karanlığın Kendi Işığı');
  const [subtitle, setSubtitle] = useState(prefillTopic?.summary || 'Okyanusun 10.900 metre altında güneşsiz yaşamın sırrı');
  const [voiceEngine, setVoiceEngine] = useState('voxcpm2');
  const [voiceVariant, setVoiceVariant] = useState('dramatik');
  const [voiceProfileId, setVoiceProfileId] = useState('');
  const [profile, setProfile] = useState<'animatic' | 'final'>('final');
  const [topicMode, setTopicMode] = useState<'manual' | 'radar' | 'auto'>('manual');
  const [radarPicks, setRadarPicks] = useState<any[]>([]);
  const [formError, setFormError] = useState('');
  const [clones, setClones] = useState<any[]>([]);
  const [rendering, setRendering] = useState(false);

  useEffect(() => {
    if (initialSubTab) setTab(initialSubTab);
  }, [initialSubTab]);

  useEffect(() => {
    if (prefillTopic) {
      setTopicTitle(prefillTopic.title);
      setSubtitle(prefillTopic.summary);
      setTab(prefillTopic.format === 'STORY_EPISODE' ? 'story' : 'single');
    }
  }, [prefillTopic]);

  useEffect(() => {
    api.listVoiceClones().then((r) => setClones(r.profiles || [])).catch(() => {});
    api.getTrendRadar().then((r) => setRadarPicks((r.candidates || []).slice(0, 6))).catch(() => {});
  }, []);

  const handleAutoPickTopic = () => {
    const eligible = radarPicks.filter((c) => Number(c.opportunity_score || 0) >= 65 && Number(c.confidence ?? 0.5) >= 0.5);
    const chosen = eligible[0] || radarPicks[0];
    if (!chosen) {
      notify('Otomatik seçim için uygun eşik üzerinde trend adayı bulunamadı.', 'error');
      return;
    }
    setTopicTitle(chosen.title);
    setSubtitle(chosen.summary || 'Otomatik seçilen yüksek skorlu konu');
    notify(`Eşik üstü konu seçildi: "${chosen.title}" (Skor ${chosen.opportunity_score}).`, 'ok');
  };

  const handleProduceSingle = async () => {
    setFormError('');
    if (topicTitle.trim().length < 3) {
      setFormError('Video konusu en az 3 karakter olmalıdır.');
      return;
    }
    setRendering(true);
    try {
      const res = await api.produceSingleVideo({
        topic_title: topicTitle,
        subtitle,
        voice_engine: voiceEngine,
        voice_variant: voiceVariant,
        voice_profile_id: voiceProfileId || null,
        profile,
      });
      notify(`Tekil Viral Video üretildi (${res.duration_sec}s, QC ${res.qc?.total_score || '-'}).`, 'ok');
      if (res.bundle) {
        const list = await api.listBundles();
        const found = (list.bundles || []).find((b: any) => b.id === res.bundle.id);
        if (found) openBundleDrawer(found);
      }
    } catch (e: any) {
      notify(e.message || 'Video üretimi başarısız', 'error');
    } finally {
      setRendering(false);
    }
  };

  return (
    <div className="stack-md">
      <div className="cs3-subtabs">
        <button type="button" className={`cs3-subtab ${tab === 'single' ? 'active' : ''}`} onClick={() => setTab('single')}>
          <Sparkles size={14} /> Tekil Viral Video (3.0 Sinema)
        </button>
        <button type="button" className={`cs3-subtab ${tab === 'story' ? 'active' : ''}`} onClick={() => setTab('story')}>
          <Film size={14} /> Etkileşimli Hikâye Stüdyosu
        </button>
        <button type="button" className={`cs3-subtab ${tab === 'timeline' ? 'active' : ''}`} onClick={() => setTab('timeline')}>
          <Layers size={14} /> Sahne Zaman Çizelgesi
        </button>
        <button type="button" className={`cs3-subtab ${tab === 'classic' ? 'active' : ''}`} onClick={() => setTab('classic')}>
          <Clapperboard size={14} /> Klasik İçerik Stüdyosu
        </button>
        <button type="button" className={`cs3-subtab ${tab === 'queue' ? 'active' : ''}`} onClick={() => setTab('queue')}>
          <ListVideo size={14} /> İş Kuyruğu
        </button>
      </div>

      {tab === 'single' && (
        <div className="panel stack-md">
          <div className="row-between">
            <div>
              <h2 className="panel-title">Birleşik 3B Sinema Motoru — Tekil Viral Video Üret</h2>
              <p className="page-sub">
                Konu gir, Trend Radarından konu bul veya eşik üstü otomatik seç — tek akışta 3B render, Voice Director, 3 kapak ve ZIP üret.
              </p>
            </div>
            <div className="row" role="group" aria-label="Konu Seçim Yolu">
              <button type="button" className={`btn btn-sm ${topicMode === 'manual' ? 'btn-primary' : ''}`} onClick={() => setTopicMode('manual')}>
                Konu Gir
              </button>
              <button type="button" className={`btn btn-sm ${topicMode === 'radar' ? 'btn-primary' : ''}`} onClick={() => setTopicMode('radar')}>
                Konu Bul (Radar)
              </button>
              <button type="button" className={`btn btn-sm ${topicMode === 'auto' ? 'btn-primary' : ''}`} onClick={() => { setTopicMode('auto'); handleAutoPickTopic(); }}>
                Otomatik Seç
              </button>
            </div>
          </div>

          {topicMode === 'radar' && (
            <div className="panel stack-sm" style={{ background: 'var(--bg-elevated)' }}>
              <strong style={{ fontSize: 13 }}>Trend Radarından Konu Seç ({radarPicks.length} aday)</strong>
              <div className="grid-2">
                {radarPicks.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    className="btn"
                    style={{ justifyContent: 'space-between', textAlign: 'left' }}
                    onClick={() => {
                      setTopicTitle(p.title);
                      setSubtitle(p.summary || 'Trend radarı konusu');
                      setTopicMode('manual');
                    }}
                  >
                    <span>{p.title}</span>
                    <span className="badge badge-ok mono">{p.opportunity_score}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="grid-2">
            <div>
              <label htmlFor="single-topic-title">Video Konusu / Başlığı</label>
              <input
                id="single-topic-title"
                type="text"
                value={topicTitle}
                onChange={(e) => setTopicTitle(e.target.value)}
                aria-invalid={Boolean(formError)}
                aria-describedby={formError ? 'single-topic-error' : undefined}
              />
            </div>
            <div>
              <label htmlFor="single-topic-sub">Kısa Alt Başlık / Kanca Özeti</label>
              <input id="single-topic-sub" type="text" value={subtitle} onChange={(e) => setSubtitle(e.target.value)} />
            </div>
          </div>
          {formError && (
            <div id="single-topic-error" role="alert" className="badge badge-danger">{formError}</div>
          )}

          <details className="cs3-details">
            <summary>Gelişmiş Ayarlar (Ses Motoru, Voice Director Tonu, Klon Ses, Çözünürlük)</summary>
            <div className="grid-4" style={{ marginTop: 12 }}>
              <div>
                <label htmlFor="single-voice-engine">Türkçe Ses Motoru</label>
                <select id="single-voice-engine" value={voiceEngine} onChange={(e) => setVoiceEngine(e.target.value)}>
                  <option value="voxcpm2">VoxCPM2 48 kHz (Yerel GPU · Tek Ses Motoru)</option>
                </select>
              </div>
              <div>
                <label htmlFor="single-voice-variant">Voice Director Tonu</label>
                <select id="single-voice-variant" value={voiceVariant} onChange={(e) => setVoiceVariant(e.target.value)}>
                  <option value="dramatik">Dramatik Sinematik (Önerilen)</option>
                  <option value="yuksek_enerji">Yüksek Enerjili Belgesel</option>
                  <option value="normal">Doğal Dengeli</option>
                </select>
              </div>
              <div>
                <label htmlFor="single-voice-clone">Kendi Klon Sesin (Opsiyonel)</label>
                <select id="single-voice-clone" value={voiceProfileId} onChange={(e) => setVoiceProfileId(e.target.value)}>
                  <option value="">Yerleşik Anlatıcı Sesi</option>
                  {clones.filter((c) => !c.revoked).map((c) => (
                    <option key={c.id} value={c.id}>{c.display_name} ({c.engine_name})</option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="single-profile">Çözünürlük Profili</label>
                <select id="single-profile" value={profile} onChange={(e) => setProfile(e.target.value as any)}>
                  <option value="final">Final 1080×1920 30fps</option>
                  <option value="animatic">Hızlı Animatik 360×640 15fps</option>
                </select>
              </div>
            </div>
          </details>

          <div className="row" aria-live="polite">
            <button type="button" className="btn btn-primary" disabled={rendering} onClick={handleProduceSingle}>
              <Clapperboard size={15} aria-hidden="true" /> {rendering ? '3B Render & Voice Director Çalışıyor...' : 'Tekil Viral Video Üret'}
            </button>
          </div>
        </div>
      )}

      {tab === 'story' && (
        <StoryStudioPage
          lang={lang}
          selectedEpisodeId={selectedEpisodeId}
          onSelectEpisode={onSelectEpisode}
          notify={notify}
          navigate={(s: ScreenId) => {
            if (s === 'story_timeline') setTab('timeline');
            else if (s === 'queue') setTab('queue');
          }}
        />
      )}
      {tab === 'timeline' && (
        <StoryTimelinePage
          lang={lang}
          selectedEpisodeId={selectedEpisodeId}
          onSelectEpisode={onSelectEpisode}
          notify={notify}
          navigate={(s: ScreenId) => {
            if (s === 'story_studio') setTab('story');
          }}
        />
      )}
      {tab === 'classic' && (
        <ContentStudioPage
          notify={notify}
          navigate={(s: ScreenId) => {
            if (s === 'queue') setTab('queue');
          }}
        />
      )}
      {tab === 'queue' && (
        <QueuePage
          notify={notify}
          navigate={(s: ScreenId) => {
            if (s === 'story_studio') setTab('story');
            else if (s === 'story_timeline') setTab('timeline');
            else if (s === 'studio') setTab('single');
            else setTab('queue');
          }}
        />
      )}
    </div>
  );
};

/* ==========================================================================
   UNIFIED LIBRARY HUB (`Kütüphane`: Bundles + Manual Upload + Archive + QC)
   ========================================================================== */
export const UnifiedLibraryHub: React.FC<{
  lang: Lang;
  initialSubTab?: string;
  selectedProdId?: string;
  onSelectProd: (id: string) => void;
  openBundleDrawer: (bundle: any) => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ lang, initialSubTab, selectedProdId, onSelectProd, openBundleDrawer, notify }) => {
  const [tab, setTab] = useState(initialSubTab || 'bundles');
  const [bundles, setBundles] = useState<any[]>([]);
  const [filterType, setFilterType] = useState('ALL');

  // Manual Upload state
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [narration, setNarration] = useState<File | null>(null);
  const [upTitle, setUpTitle] = useState('');
  const [upSub, setUpSub] = useState('Manuel yüklenen video içeriği');
  const [transcode, setTranscode] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadRes, setUploadRes] = useState<any>(null);

  useEffect(() => {
    if (initialSubTab) setTab(initialSubTab);
  }, [initialSubTab]);

  const loadBundles = async () => {
    try {
      const r = await api.listBundles(filterType);
      setBundles(r.bundles || []);
    } catch (e: any) {
      notify(e.message || 'Paketler yüklenemedi', 'error');
    }
  };

  useEffect(() => {
    loadBundles();
  }, [filterType]);

  const handleManualUpload = async () => {
    if (!file) return;
    setUploading(true);
    try {
      const fd = new FormData();
      fd.append('title', upTitle.trim() || file.name.replace(/\.[^.]+$/, ''));
      fd.append('subtitle', upSub);
      fd.append('transcode_vertical', String(transcode));
      if (narration) fd.append('narration_file', narration);
      fd.append('video_file', file);
      const res = await api.uploadManualVideo(fd);
      setUploadRes(res);
      notify('Video doğrulandı, 3 kapak adayı ve ZIP yayın paketi oluşturuldu.', 'ok');
      setFile(null); setNarration(null);
      setUpTitle('');
      await loadBundles();
    } catch (e: any) {
      notify(e.message || 'Video yükleme başarısız', 'error');
    } finally {
      setUploading(false);
    }
  };

  return (
    <div className="stack-md">
      <div className="cs3-subtabs">
        <button type="button" className={`cs3-subtab ${tab === 'bundles' ? 'active' : ''}`} onClick={() => setTab('bundles')}>
          <Film size={14} /> Yayın Paketleri & Kapak Stüdyosu ({bundles.length})
        </button>
        <button type="button" className={`cs3-subtab ${tab === 'upload' ? 'active' : ''}`} onClick={() => setTab('upload')}>
          <Upload size={14} /> Manuel Video Yükle (MP4/MOV)
        </button>
        <button type="button" className={`cs3-subtab ${tab === 'archive' ? 'active' : ''}`} onClick={() => setTab('archive')}>
          Üretim Arşivi
        </button>
        <button type="button" className={`cs3-subtab ${tab === 'qc' ? 'active' : ''}`} onClick={() => setTab('qc')}>
          Kalite Kontrol (QC)
        </button>
      </div>

      {tab === 'bundles' && (
        <div className="stack-md">
          <div className="row-between">
            <div className="row">
              {['ALL', 'SINGLE', 'STORY_EPISODE', 'MANUAL_UPLOAD'].map((ft) => (
                <button
                  key={ft}
                  type="button"
                  className={`btn btn-sm ${filterType === ft ? 'btn-primary' : ''}`}
                  onClick={() => setFilterType(ft)}
                >
                  {ft === 'ALL' ? 'Tümü' : ft === 'SINGLE' ? 'Tekil Viral' : ft === 'STORY_EPISODE' ? 'Hikâye' : 'Manuel Yükleme'}
                </button>
              ))}
            </div>
            <button type="button" className="btn btn-sm btn-primary" onClick={() => setTab('upload')}>
              <Upload size={13} /> Yeni Video Yükle
            </button>
          </div>

          <div className="cs3-poster-rail">
            {bundles.map((b) => (
              <article key={b.id} className="cs3-poster-card" onClick={() => openBundleDrawer(b)}>
                <img src={b.selected_cover_url} alt={b.title} className="cs3-poster-img" loading="lazy" />
                <div className="cs3-poster-meta">
                  <div className="cs3-poster-name" title={b.title}>{b.title}</div>
                  <div className="row-between" style={{ fontSize: 11.5 }}>
                    <span className="badge badge-accent">{b.content_type}</span>
                    <span className="mono muted">{b.duration_sec}s</span>
                  </div>
                </div>
              </article>
            ))}
          </div>
        </div>
      )}

      {tab === 'upload' && (
        <div className="panel stack-md">
          <div>
            <h2 className="panel-title">Manuel Video Yükle & Yayın Paketi Oluştur</h2>
            <p className="page-sub">
              Bilgisayarınızdaki MP4 / MOV / MKV / WebM videoları sürükleyip bırakın. FFprobe doğrulaması, SHA-256 tekrar kontrolü,
              3 kapak adayı, banner ve tek tıkla indirilebilir ZIP paketi otomatik oluşturulur.
            </p>
          </div>
          <div
            className={`cs3-dropzone ${file ? 'active' : ''}`}
            onClick={() => fileRef.current?.click()}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              const f = e.dataTransfer.files?.[0];
              if (f) {
                setFile(f);
                if (!upTitle) setUpTitle(f.name.replace(/\.[^.]+$/, ''));
              }
            }}
          >
            <input
              ref={fileRef}
              type="file"
              accept=".mp4,.mov,.mkv,.webm,.m4v"
              style={{ display: 'none' }}
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) {
                  setFile(f);
                  if (!upTitle) setUpTitle(f.name.replace(/\.[^.]+$/, ''));
                }
              }}
            />
            <Upload size={30} style={{ color: 'var(--accent)', marginBottom: 8 }} />
            <div style={{ fontWeight: 700 }}>{file ? `${file.name} (${(file.size / 1048576).toFixed(1)} MB)` : 'Video dosyasını buraya bırakın veya seçin'}</div>
            <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>MP4, MOV, MKV, WebM · Maksimum 500 MB</div>
          </div>

          <div className="grid-2">
            <div>
              <label htmlFor="mpt-narration">MoneyPrinterTurbo anlatımı (isteğe bağlı WAV)</label>
              <input id="mpt-narration" key={narration ? 'selected' : 'empty'} type="file" accept=".wav" onChange={e=>setNarration(e.target.files?.[0] || null)} />
              {narration && <span>{narration.name}</span>}
              <label>Video Başlığı</label>
              <input type="text" value={upTitle} onChange={(e) => setUpTitle(e.target.value)} placeholder="Video başlığı..." />
            </div>
            <div>
              <label>Kısa Açıklama</label>
              <input type="text" value={upSub} onChange={(e) => setUpSub(e.target.value)} />
            </div>
          </div>
          <label className="row" style={{ cursor: 'pointer' }}>
            <input type="checkbox" checked={transcode} onChange={(e) => setTranscode(e.target.checked)} style={{ width: 'auto' }} />
            <span>Dikey değilse güvenli 1080×1920 30fps H.264/AAC formatına dönüştür</span>
          </label>
          <div className="row">
            <button type="button" className="btn btn-primary" disabled={!file || uploading} onClick={handleManualUpload}>
              <Upload size={14} /> {uploading ? 'Doğrulanıyor & Paketleniyor...' : 'Yükle ve Kapak/ZIP Oluştur'}
            </button>
          </div>

          {uploadRes && (
            <div className="panel panel-glass stack-sm">
              <strong style={{ color: 'var(--success)' }}>Yükleme Tamamlandı: {uploadRes.bundle?.title}</strong>
              <div className="mono" style={{ fontSize: 12 }}>
                {uploadRes.probe?.width}×{uploadRes.probe?.height} · {uploadRes.probe?.fps} fps · {uploadRes.probe?.duration_sec}s
              </div>
              {(uploadRes.warnings || []).map((w: string, i: number) => (
                <div key={i} className="badge badge-warn">{w}</div>
              ))}
            </div>
          )}
        </div>
      )}

      {tab === 'archive' && (
        <LibraryPage
          selectedProductionId={selectedProdId}
          lang={lang}
          notify={notify}
          navigate={(s: ScreenId, pid?: string) => {
            if (pid) onSelectProd(pid);
            if (s === 'qc') setTab('qc');
          }}
        />
      )}
      {tab === 'qc' && (
        <QualityControlPage
          selectedProductionId={selectedProdId}
          lang={lang}
          notify={notify}
          navigate={(s: ScreenId) => {
            if (s === 'library') setTab('archive');
          }}
        />
      )}
    </div>
  );
};
