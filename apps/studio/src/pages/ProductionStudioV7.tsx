import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Check,
  Film,
  Layers,
  Mic,
  Play,
  Send,
  Shield,
  Sparkles,
  Square,
  Users,
  Volume2,
  X,
} from 'lucide-react';
import { api, ensureSession } from '../lib/api';

interface Props {
  prefillDraft?: any | null;
  onJobQueued: (jobId: string) => void;
  onOpenCharacters: () => void;
  onOpenProviders: () => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}

const DURATION_PRESETS = [15, 30, 45, 60, 90, 180, 300];
const OUTPUT_FORMATS = [
  { id: '1080x1920', label: '1080×1920 (Shorts / Reels / TikTok)', ratio: '9:16' },
  { id: '1920x1080', label: '1920×1080 (YouTube Yatay)', ratio: '16:9' },
  { id: '1080x1080', label: '1080×1080 (Kare)', ratio: '1:1' },
  { id: '720p', label: '720p (Hızlı)', ratio: '9:16' },
  { id: '4k', label: '4K Upscale (Real-ESRGAN)', ratio: '9:16' },
];

export const ProductionStudioV7: React.FC<Props> = ({
  prefillDraft,
  onJobQueued,
  onOpenCharacters,
  onOpenProviders,
  notify,
}) => {
  const [studioCatalog, setStudioCatalog] = useState<Record<string, any>>({});
  const [routerCfg, setRouterCfg] = useState<any>(null);
  const [voices, setVoices] = useState<any[]>([]);
  const [draftsVault, setDraftsVault] = useState<any[]>([]);
  const [characters, setCharacters] = useState<any[]>([]);
  const [editorPresets, setEditorPresets] = useState<any>(null);

  const [selectedDraftId, setSelectedDraftId] = useState<string>('');
  const [topic, setTopic] = useState('');
  const [studioId, setStudioId] = useState<'2d_animation' | '3d_animation' | 'realistic_video'>('realistic_video');
  const [styleId, setStyleId] = useState('photorealistic');
  const [profile, setProfile] = useState<'eco' | 'balanced' | 'max_quality' | 'smart_auto'>('balanced');
  const [durationSec, setDurationSec] = useState(30);
  const [outputFormat, setOutputFormat] = useState('1080x1920');
  const [aspectRatio, setAspectRatio] = useState<'9:16' | '16:9' | '1:1'>('9:16');
  const [container, setContainer] = useState<'mp4' | 'mov' | 'webm'>('mp4');
  const [language, setLanguage] = useState<'tr' | 'en'>('tr');
  const [selectedVoiceKey, setSelectedVoiceKey] = useState('local:tr_voxcpm2_belgesel_erkek');
  const [emotion, setEmotion] = useState('dogal_anlatici');
  const [selectedCharId, setSelectedCharId] = useState('');
  const [useBlenderEditable3d, setUseBlenderEditable3d] = useState(false);

  // Phase 4 AI Editor / QC / Telegram options
  const [enableSfx, setEnableSfx] = useState(true);
  const [colorGrade, setColorGrade] = useState('filmic_warm');
  const [pacingProfile, setPacingProfile] = useState('fast_viral');
  const [runVlmQc, setRunVlmQc] = useState(true);
  const [sendToTelegram, setSendToTelegram] = useState(true);

  const [playingVoiceKey, setPlayingVoiceKey] = useState<string | null>(null);
  const [previewLoadingKey, setPreviewLoadingKey] = useState<string | null>(null);
  const [loadedDraftSummary, setLoadedDraftSummary] = useState<any | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const blobUrlRef = useRef<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    return () => {
      if (blobUrlRef.current) URL.revokeObjectURL(blobUrlRef.current);
    };
  }, []);

  useEffect(() => {
    let active = true;
    Promise.allSettled([
      api.getV6Studios(),
      api.getV7Providers(),
      api.getV7VoiceCatalog(true),
      api.listV7Drafts(),
      api.getV6Characters(),
      api.getV7EditorPresets(),
    ]).then(([stR, prR, voR, drR, chR, edR]) => {
      if (!active) return;
      if (stR.status === 'fulfilled') setStudioCatalog(stR.value?.studios || {});
      if (prR.status === 'fulfilled') setRouterCfg(prR.value);
      if (voR.status === 'fulfilled') {
        setVoices(voR.value?.voices || []);
        if (voR.value?.selected_default?.voice_key) {
          setSelectedVoiceKey(voR.value.selected_default.voice_key);
        }
      }
      if (drR.status === 'fulfilled') setDraftsVault(drR.value?.drafts || []);
      if (chR.status === 'fulfilled') setCharacters(chR.value?.characters || []);
      if (edR.status === 'fulfilled') setEditorPresets(edR.value);
    });
    return () => {
      active = false;
    };
  }, []);

  // Apply transferred ScriptDraft from any of the 4 Research Rooms
  const applyDraft = (d: any) => {
    if (!d) return;
    setSelectedDraftId(d.id || '');
    setLoadedDraftSummary(d);
    setTopic(d.title || '');
    if (d.recommended_studio === '2d_animation' || d.recommended_studio === '3d_animation' || d.recommended_studio === 'realistic_video') {
      setStudioId(d.recommended_studio);
    }
    if (d.recommended_style) setStyleId(d.recommended_style);
    if (d.target_duration_sec) setDurationSec(Number(d.target_duration_sec) || 30);
    if (d.language === 'en' || d.language === 'tr') setLanguage(d.language);
    if (d.aspect_ratio === '16:9') {
      setAspectRatio('16:9');
      setOutputFormat('1920x1080');
    } else if (d.aspect_ratio === '1:1') {
      setAspectRatio('1:1');
      setOutputFormat('1080x1080');
    } else {
      setAspectRatio('9:16');
      setOutputFormat('1080x1920');
    }
  };

  useEffect(() => {
    if (prefillDraft) applyDraft(prefillDraft);
  }, [prefillDraft]);

  const currentStudio = studioCatalog[studioId];
  const styles: any[] = useMemo(() => currentStudio?.styles || [], [currentStudio]);
  useEffect(() => {
    if (styles.length && !styles.some((s) => s.id === styleId)) {
      setStyleId(styles[0].id);
    }
  }, [studioId, styles, styleId]);

  const activeVideoSlot = routerCfg?.slots?.video;
  const activeVideoSpec = routerCfg?.providers?.[activeVideoSlot?.provider || 'wan22_local'];
  const selectedVoiceObj = voices.find((v) => v.voice_key === selectedVoiceKey) || voices[0];

  const handlePlayVoicePreview = async (voiceKey: string) => {
    if (playingVoiceKey === voiceKey) {
      if (audioRef.current) {
        audioRef.current.pause();
        audioRef.current.currentTime = 0;
      }
      setPlayingVoiceKey(null);
      return;
    }
    setPreviewLoadingKey(voiceKey);
    try {
      await ensureSession();
      const url = `${api.getV7VoicePreviewUrl(voiceKey)}?t=${Date.now()}`;
      const resp = await fetch(url, { credentials: 'include' });
      if (!resp.ok) {
        let msg = `Ses önizlemesi alınamadı (HTTP ${resp.status}).`;
        try {
          const j = await resp.json();
          if (j?.error?.message) msg = j.error.message;
        } catch {}
        notify(msg, 'error');
        setPlayingVoiceKey(null);
        return;
      }
      const blob = await resp.blob();
      if (blobUrlRef.current) URL.revokeObjectURL(blobUrlRef.current);
      const objUrl = URL.createObjectURL(blob);
      blobUrlRef.current = objUrl;
      setPlayingVoiceKey(voiceKey);
      if (audioRef.current) {
        audioRef.current.src = objUrl;
        await audioRef.current.play();
      }
    } catch {
      setPlayingVoiceKey(null);
      notify('Ses önizlemesi oynatılamadı (motor durumunu kontrol edin).', 'info');
    } finally {
      setPreviewLoadingKey(null);
    }
  };

  const handleStartProduction = async (e: React.FormEvent) => {
    e.preventDefault();
    if (topic.trim().length < 2) {
      notify('Lütfen bir konu yazın veya Senaryo Kasasından taslak seçin.', 'error');
      return;
    }
    setBusy(true);
    try {
      const res = await api.createV7Production({
        topic: topic.trim(),
        draft_id: selectedDraftId || null,
        studio_id: studioId,
        style_id: styleId,
        video_mode: 'real_ai_video',
        video_provider: activeVideoSlot?.provider || 'wan22_local',
        voice_provider: selectedVoiceObj?.provider || routerCfg?.slots?.voice?.provider || 'voxcpm2_local',
        voice_key: selectedVoiceKey,
        voice_id: selectedVoiceObj?.voice_id || 'tr_voxcpm2_belgesel_erkek',
        voice_profile_id: selectedVoiceObj?.voice_profile_id || null,
        emotion,
        profile,
        duration_sec: durationSec,
        aspect_ratio: aspectRatio,
        output_format: outputFormat,
        container,
        language,
        character_id: selectedCharId || null,
        use_blender_editable_3d: studioId === '3d_animation' && useBlenderEditable3d,
        enable_sfx: enableSfx,
        color_grade: colorGrade,
        pacing_profile: pacingProfile,
        run_vlm_qc: runVlmQc,
        send_to_telegram_after: sendToTelegram,
      });
      notify(`Slaytsız v7.0 video üretimi kuyruğa alındı (${durationSec} sn · ${activeVideoSpec?.name || 'Wan 2.2'}).`, 'ok');
      onJobQueued(res.job_id);
    } catch (err: any) {
      notify(err?.message || 'Üretim başlatılamadı.', 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ap5-page-pad" data-testid="page-production-v7" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <audio ref={audioRef} onEnded={() => setPlayingVoiceKey(null)} onError={() => setPlayingVoiceKey(null)} style={{ display: 'none' }} />

      {/* Active Slot 2 Video Engine & Strictly NO-Slideshow Banner */}
      <div className="ap5-card" style={{ padding: 14, display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <div>
          <div style={{ fontWeight: 700, fontSize: 14, display: 'flex', alignItems: 'center', gap: 8 }}>
            <Film size={16} style={{ color: 'var(--ap5-blue)' }} />
            Slaytsız Gerçek Video Üretim Stüdyosu · Motor: {activeVideoSpec?.name || 'Wan 2.2 TI2V 5B (Yerel)'}
          </div>
          <div style={{ fontSize: 12, color: 'var(--ap5-label-2)', marginTop: 2 }}>
            Fotoğraf slaytı / Ken Burns kesinlikle kapalıdır. Yalnızca gerçek hareketli 2D, 3D veya Realistik AI video (veya 3D için Blender 4.5 LTS) üretilir.
          </div>
        </div>
        <button type="button" className="ap5-btn" onClick={onOpenProviders}>
          AI Motorunu Değiştir
        </button>
      </div>

      <form onSubmit={handleStartProduction} style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {/* Step 1: Load ScriptDraft or Direct Topic */}
        <div className="ap5-card" style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <strong style={{ fontSize: 13 }}>1. Senaryo Kaynağı (Araştırma Odalarından Aktar veya Yaz)</strong>
            <select
              className="vf4-input"
              style={{ maxWidth: 340 }}
              value={selectedDraftId}
              onChange={(e) => {
                const id = e.target.value;
                setSelectedDraftId(id);
                const found = draftsVault.find((d) => d.id === id);
                if (found) applyDraft(found);
              }}
            >
              <option value="">Senaryo Kasasından Taslak Yükle ({draftsVault.length} hazır)</option>
              {draftsVault.map((d) => (
                <option key={d.id} value={d.id}>
                  [{d.sub_genre || d.room_type}] {d.title} ({d.target_duration_sec}s)
                </option>
              ))}
            </select>
          </div>
          {loadedDraftSummary && selectedDraftId && (() => {
            const charCount = (loadedDraftSummary.characters || []).length;
            const dlgCount = (loadedDraftSummary.scenes || []).reduce(
              (acc: number, s: any) => acc + (Array.isArray(s?.dialogues) ? s.dialogues.length : 0),
              0,
            );
            const isSkeleton =
              loadedDraftSummary.ai_provider_used === 'offline_template' ||
              loadedDraftSummary.ai_provider_used === 'manual_skeleton';
            return (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div style={{ padding: '8px 10px', borderRadius: 8, background: 'var(--ap5-fill-2)', fontSize: 12, display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <span style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <strong>Aktarılan Taslak:</strong> {loadedDraftSummary.title} · {(loadedDraftSummary.scenes || []).length} sahne · {loadedDraftSummary.room_type}
                    {(charCount > 0 || loadedDraftSummary.room_type === 'cartoon_studio') && (
                      <span
                        data-testid="multivoice-draft-badge"
                        style={{
                          fontSize: 10.8,
                          padding: '2px 8px',
                          borderRadius: 999,
                          background: 'rgba(48,209,88,0.16)',
                          color: 'var(--ap5-green)',
                          fontWeight: 650,
                        }}
                      >
                        Çoklu Karakter Seslendirme Aktif · {charCount} karakter · {dlgCount} diyalog
                      </span>
                    )}
                  </span>
                  <button
                    type="button"
                    className="ap5-icon-btn"
                    title="Taslak bağlantısını kaldır"
                    onClick={() => {
                      setSelectedDraftId('');
                      setLoadedDraftSummary(null);
                    }}
                  >
                    <X size={13} />
                  </button>
                </div>
                {isSkeleton && (
                  <div
                    data-testid="skeleton-draft-warning"
                    style={{
                      padding: '8px 10px',
                      borderRadius: 8,
                      background: 'rgba(255,159,10,0.14)',
                      border: '0.5px solid var(--ap5-orange)',
                      color: 'var(--ap5-orange)',
                      fontSize: 11.8,
                      display: 'flex',
                      alignItems: 'center',
                      gap: 7,
                    }}
                  >
                    <AlertTriangle size={14} style={{ flex: 'none' }} />
                    <span>
                      Uyarı: Bu taslak eski veya çevrimdışı iskelet (`{loadedDraftSummary.ai_provider_used}`) ile oluşturulmuş. Videoya geçmeden önce Yönetmen AI ile yeniden yazmanız veya sahneleri düzenlemeniz önerilir.
                    </span>
                  </div>
                )}
              </div>
            );
          })()}
          <textarea
            data-testid="v7-production-topic"
            className="vf4-input"
            rows={2}
            placeholder="Video konusu veya aktarılan senaryo başlığı..."
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
          />
        </div>

        {/* Step 2: 2D / 3D / Realistik Mode + Styles (NO Slideshow!) */}
        <div className="ap5-card" style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <strong style={{ fontSize: 13 }}>2. Görsel Biçim (2D · 3D · Realistik)</strong>
            <div className="ap5-seg" role="tablist" aria-label="Video Stüdyo Modu">
              {(
                [
                  ['2d_animation', '2D Animasyon'],
                  ['3d_animation', '3D Animasyon'],
                  ['realistic_video', 'Realistik Video'],
                ] as const
              ).map(([sid, lbl]) => (
                <button
                  key={sid}
                  type="button"
                  data-testid={`studio-mode-${sid}`}
                  className={`ap5-seg-btn ${studioId === sid ? 'on' : ''}`}
                  onClick={() => setStudioId(sid)}
                >
                  {lbl}
                </button>
              ))}
            </div>
          </div>

          {studioId === '3d_animation' && (
            <label style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '8px 12px', borderRadius: 8, background: 'var(--ap5-fill-2)', fontSize: 12.2, cursor: 'pointer' }}>
              <input type="checkbox" checked={useBlenderEditable3d} onChange={(e) => setUseBlenderEditable3d(e.target.checked)} />
              <strong>Düzenlenebilir Blender 4.5 LTS 3D Sahnesi</strong> (İşaretsizse Wan 2.2 / Bulut AI 3D görünümlü gerçek video üretilir)
            </label>
          )}

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(155px, 1fr))', gap: 7 }}>
            {styles.map((st) => (
              <button
                key={st.id}
                type="button"
                className={`ap5-btn ${styleId === st.id ? 'primary' : ''}`}
                style={{ justifyContent: 'flex-start', padding: '7px 10px', height: 'auto', fontSize: 12 }}
                onClick={() => setStyleId(st.id)}
              >
                <Sparkles size={12} /> {st.name_tr}
              </button>
            ))}
          </div>
        </div>

        {/* Step 3: Inline Previewable Voice Catalog Selection */}
        <div className="ap5-card" style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <strong style={{ fontSize: 13, display: 'flex', alignItems: 'center', gap: 6 }}>
              <Mic size={14} /> 3. Seslendirme Kataloğu (Örnek Dinleyerek Seçin)
            </strong>
            <select className="vf4-input" style={{ width: 200 }} value={emotion} onChange={(e) => setEmotion(e.target.value)}>
              <option value="dogal_anlatici">Duygu: Doğal Anlatıcı</option>
              <option value="heyecan">Duygu: Heyecanlı</option>
              <option value="gerilim">Duygu: Gerilim</option>
              <option value="merak">Duygu: Merak</option>
              <option value="sicak_samimi">Duygu: Sıcak &amp; Samimi</option>
              <option value="kararli">Duygu: Kararlı / Haber</option>
            </select>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(225px, 1fr))', gap: 8, maxHeight: 220, overflowY: 'auto' }}>
            {voices.map((v) => {
              const sel = v.voice_key === selectedVoiceKey;
              return (
                <div
                  key={v.voice_key}
                  style={{
                    padding: '9px 10px',
                    borderRadius: 10,
                    border: sel ? '1.5px solid var(--ap5-blue)' : '0.5px solid var(--ap5-sep)',
                    background: sel ? 'var(--ap5-fill)' : 'transparent',
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    gap: 8,
                  }}
                >
                  <button
                    type="button"
                    style={{ border: 0, background: 'transparent', color: 'inherit', textAlign: 'left', flex: 1, cursor: 'pointer', padding: 0 }}
                    onClick={() => setSelectedVoiceKey(v.voice_key)}
                  >
                    <div style={{ fontWeight: 650, fontSize: 12.2, display: 'flex', alignItems: 'center', gap: 4 }}>
                      {sel && <Check size={12} color="var(--ap5-blue)" />} {v.name}
                    </div>
                    <div style={{ fontSize: 11, color: 'var(--ap5-label-2)' }}>{v.provider === 'voxcpm2_local' ? 'Yerel 48kHz' : v.provider}</div>
                  </button>
                  <button
                    type="button"
                    className="ap5-icon-btn"
                    disabled={previewLoadingKey === v.voice_key}
                    title={playingVoiceKey === v.voice_key ? 'Önizlemeyi durdur' : 'Ses örneğini dinle'}
                    onClick={() => void handlePlayVoicePreview(v.voice_key)}
                  >
                    {playingVoiceKey === v.voice_key ? (
                      <Square size={12} color="var(--ap5-blue)" />
                    ) : previewLoadingKey === v.voice_key ? (
                      <Volume2 size={14} color="var(--ap5-blue)" />
                    ) : (
                      <Play size={13} />
                    )}
                  </button>
                </div>
              );
            })}
          </div>
        </div>

        {/* Step 4: Format + AI Editor + Surgical QC + Telegram Approval */}
        <div className="ap5-card" style={{ padding: 16, display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 14 }}>
          <div>
            <label className="vf4-label">Süre ({durationSec} sn) &amp; Format</label>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5, marginBottom: 8 }}>
              {DURATION_PRESETS.map((s) => (
                <button key={s} type="button" className={`ap5-btn ${durationSec === s ? 'primary' : ''}`} style={{ height: 26, fontSize: 11.5 }} onClick={() => setDurationSec(s)}>
                  {s >= 60 ? `${s / 60} dk` : `${s} sn`}
                </button>
              ))}
            </div>
            <select
              className="vf4-input"
              value={outputFormat}
              onChange={(e) => {
                setOutputFormat(e.target.value);
                const f = OUTPUT_FORMATS.find((x) => x.id === e.target.value);
                if (f) setAspectRatio(f.ratio as any);
              }}
            >
              {OUTPUT_FORMATS.map((f) => (
                <option key={f.id} value={f.id}>{f.label}</option>
              ))}
            </select>
            <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
              <select className="vf4-input" value={profile} onChange={(e) => setProfile(e.target.value as any)}>
                <option value="balanced">Balanced (1080p)</option>
                <option value="eco">Eco (Hızlı)</option>
                <option value="max_quality">Max Quality</option>
                <option value="smart_auto">Smart Auto</option>
              </select>
              <select className="vf4-input" value={container} onChange={(e) => setContainer(e.target.value as any)}>
                <option value="mp4">MP4</option>
                <option value="mov">MOV</option>
                <option value="webm">WebM</option>
              </select>
            </div>
          </div>

          <div>
            <label className="vf4-label">AI Editör (Renk · Kurgu · SFX)</label>
            <select className="vf4-input" value={colorGrade} onChange={(e) => setColorGrade(e.target.value)}>
              {(editorPresets?.color_grades || [{ id: 'filmic_warm' }, { id: 'noir_contrast' }, { id: 'vibrant_social' }, { id: 'documentary_neutral' }, { id: 'anime_pop' }]).map((g: any) => (
                <option key={g.id} value={g.id}>Renk: {g.id}</option>
              ))}
            </select>
            <select className="vf4-input" style={{ marginTop: 8 }} value={pacingProfile} onChange={(e) => setPacingProfile(e.target.value)}>
              <option value="fast_viral">Tempo: Hızlı Viral Kurgu</option>
              <option value="cinematic_drama">Tempo: Sinematik Drama</option>
              <option value="broadcast_clean">Tempo: Temiz Haber / Belgesel</option>
            </select>
            <div style={{ display: 'flex', gap: 6, marginTop: 8 }}>
              <select className="vf4-input" value={selectedCharId} onChange={(e) => setSelectedCharId(e.target.value)}>
                <option value="">Otomatik Karakter İncili</option>
                {characters.map((c) => (
                  <option key={c.id} value={c.id}>{c.name}</option>
                ))}
              </select>
              <button type="button" className="ap5-btn" onClick={onOpenCharacters} title="Karakter Kütüphanesi">
                <Users size={14} />
              </button>
            </div>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, justifyContent: 'space-between' }}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 12.2 }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 7, cursor: 'pointer' }}>
                <input type="checkbox" checked={enableSfx} onChange={(e) => setEnableSfx(e.target.checked)} />
                AI Editör Broadcast SFX Efektleri
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 7, cursor: 'pointer' }}>
                <input type="checkbox" checked={runVlmQc} onChange={(e) => setRunVlmQc(e.target.checked)} />
                <Shield size={13} /> Cerrahi AI QC &amp; Otomatik Revize (Max 2)
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 7, cursor: 'pointer' }}>
                <input type="checkbox" checked={sendToTelegram} onChange={(e) => setSendToTelegram(e.target.checked)} />
                <Send size={13} /> Bitince Telegram Onayına Gönder (≤42 MB)
              </label>
            </div>
            <button type="submit" data-testid="btn-start-v7-production" disabled={busy} className="ap5-btn primary" style={{ height: 38, justifyContent: 'center', fontWeight: 650 }}>
              <Layers size={15} /> {busy ? 'Kuyruğa Ekleniyor...' : 'Gerçek Video Üretimini Başlat'}
            </button>
          </div>
        </div>
      </form>
    </div>
  );
};
