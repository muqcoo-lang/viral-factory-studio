import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Check, Mic, Play, RefreshCw, Square, Volume2 } from 'lucide-react';
import { api, ensureSession } from '../lib/api';
import { VoxCPM2VoiceStudio } from './VoxCPM2VoiceStudio';

type NotifyFn = (msg: string, tone?: 'ok' | 'error' | 'info') => void;

export const VoiceCatalogV7: React.FC<{ notify: NotifyFn }> = ({ notify }) => {
  const [catalog, setCatalog] = useState<any>(null);
  const [filter, setFilter] = useState<'all' | 'local' | 'cloud' | 'custom'>('all');
  const [playingKey, setPlayingKey] = useState<string | null>(null);
  const [previewBusyKey, setPreviewBusyKey] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const blobUrlRef = useRef<string | null>(null);

  useEffect(() => {
    return () => {
      if (blobUrlRef.current) URL.revokeObjectURL(blobUrlRef.current);
    };
  }, []);

  const loadCatalog = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getV7VoiceCatalog(true);
      setCatalog(res);
    } catch {
      // keep VoxCPM2 section functional even if v7 catalog mock absent
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadCatalog();
  }, [loadCatalog]);

  const voices: any[] = catalog?.voices || [];
  const filtered = voices.filter((v) => {
    if (filter === 'local') return v.source === 'builtin_local';
    if (filter === 'cloud') return v.source === 'cloud_elevenlabs' || v.source === 'cloud_openai';
    if (filter === 'custom') return v.source === 'user_custom';
    return true;
  });

  const defaultKey = catalog?.selected_default?.voice_key;

  const handlePreview = async (v: any) => {
    if (playingKey === v.voice_key) {
      if (audioRef.current) {
        audioRef.current.pause();
        audioRef.current.currentTime = 0;
      }
      setPlayingKey(null);
      return;
    }
    setPreviewBusyKey(v.voice_key);
    try {
      await ensureSession();
      const url = `${api.getV7VoicePreviewUrl(v.voice_key)}?t=${Date.now()}`;
      const resp = await fetch(url, { credentials: 'include' });
      if (!resp.ok) {
        let msg = `${v.name} önizleme alınamadı (HTTP ${resp.status}).`;
        try {
          const j = await resp.json();
          if (j?.error?.message) msg = j.error.message;
        } catch {}
        notify(msg, 'error');
        setPlayingKey(null);
        return;
      }
      const blob = await resp.blob();
      if (blobUrlRef.current) URL.revokeObjectURL(blobUrlRef.current);
      const objUrl = URL.createObjectURL(blob);
      blobUrlRef.current = objUrl;
      setPlayingKey(v.voice_key);
      if (audioRef.current) {
        audioRef.current.src = objUrl;
        await audioRef.current.play();
      }
    } catch {
      setPlayingKey(null);
      notify(`${v.name} önizleme oynatılamadı (ses motorunu kontrol edin).`, 'info');
    } finally {
      setPreviewBusyKey(null);
    }
  };

  const handleSelectDefault = async (v: any) => {
    try {
      await api.setV7DefaultVoice({
        voice_key: v.voice_key,
        provider: v.provider,
        voice_id: v.voice_id,
        voice_profile_id: v.voice_profile_id || null,
        name: v.name,
      });
      notify(`"${v.name}" varsayılan stüdyo sesi seçildi.`, 'ok');
      await loadCatalog();
    } catch (err: any) {
      notify(err?.message || 'Varsayılan ses kaydedilemedi.', 'error');
    }
  };

  return (
    <div className="ap5-page-pad" data-testid="page-voice-catalog-v7" style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <audio
        ref={audioRef}
        onEnded={() => setPlayingKey(null)}
        onError={() => setPlayingKey(null)}
        style={{ display: 'none' }}
      />

      {/* Previewable Unified Voice Catalog */}
      <section className="ap5-card" style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <div>
            <div style={{ fontWeight: 700, fontSize: 15, display: 'flex', alignItems: 'center', gap: 8 }}>
              <Mic size={16} style={{ color: 'var(--ap5-blue)' }} /> Önizlemeli Ses Kataloğu (Yerel &amp; Bulut)
            </div>
            <div style={{ fontSize: 12, color: 'var(--ap5-label-2)', marginTop: 2 }}>
              Örnekleri anında dinleyerek üretimde kullanacağınız sesi seçin. İlk dinlemede önbelleğe (.wav) alınır.
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <div className="ap5-seg" role="tablist" aria-label="Ses Filtresi">
              {(
                [
                  ['all', 'Tümü'],
                  ['local', 'Yerel VoxCPM2'],
                  ['cloud', 'Bulut (ElevenLabs/OpenAI)'],
                  ['custom', 'Özel Profiller'],
                ] as const
              ).map(([k, lbl]) => (
                <button key={k} type="button" className={`ap5-seg-btn ${filter === k ? 'on' : ''}`} onClick={() => setFilter(k)}>
                  {lbl}
                </button>
              ))}
            </div>
            <button type="button" className="ap5-icon-btn" onClick={() => void loadCatalog()} disabled={loading} aria-label="Kataloğu Yenile">
              <RefreshCw size={14} />
            </button>
          </div>
        </div>

        {(catalog?.cloud_warnings || []).map((w: string, i: number) => (
          <div key={i} style={{ fontSize: 12, color: 'var(--ap5-orange)' }}>⚠ {w}</div>
        ))}

        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: 10 }}>
          {filtered.map((v) => {
            const isDef = v.voice_key === defaultKey;
            const isPlay = playingKey === v.voice_key;
            return (
              <div
                key={v.voice_key}
                style={{
                  padding: 12,
                  borderRadius: 12,
                  border: isDef ? '1.5px solid var(--ap5-blue)' : '0.5px solid var(--ap5-sep)',
                  background: isDef ? 'var(--ap5-fill-2)' : 'transparent',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 8,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
                  <div>
                    <div style={{ fontWeight: 650, fontSize: 13 }}>{v.name}</div>
                    <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)', marginTop: 2 }}>{v.subtitle_tr}</div>
                  </div>
                  <span style={{ fontSize: 10.5, padding: '2px 7px', borderRadius: 999, background: 'var(--ap5-fill)', color: 'var(--ap5-label-2)' }}>
                    {v.provider === 'voxcpm2_local' ? 'Yerel' : v.provider}
                  </span>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginTop: 'auto' }}>
                  <button
                    type="button"
                    className="ap5-btn"
                    style={{ height: 28, fontSize: 12 }}
                    disabled={previewBusyKey === v.voice_key}
                    onClick={() => void handlePreview(v)}
                  >
                    {isPlay ? <Square size={12} color="var(--ap5-blue)" /> : previewBusyKey === v.voice_key ? <Volume2 size={13} color="var(--ap5-blue)" /> : <Play size={13} />}
                    {isPlay ? 'Durdur' : previewBusyKey === v.voice_key ? 'Hazırlanıyor...' : v.preview_ready ? 'Anında Dinle' : 'Örnek Üret & Dinle'}
                  </button>
                  <button
                    type="button"
                    className={`ap5-btn ${isDef ? 'primary' : 'plain'}`}
                    style={{ height: 28, fontSize: 12 }}
                    onClick={() => void handleSelectDefault(v)}
                  >
                    {isDef ? <><Check size={12} /> Seçili</> : 'Varsayılan Seç'}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* Integrated VoxCPM2 Mix & Master + Voice Design (preserves full VoxCPM2 Studio) */}
      <VoxCPM2VoiceStudio notify={notify} />
    </div>
  );
};
