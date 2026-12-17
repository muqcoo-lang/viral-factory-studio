import React, { useEffect, useMemo, useState } from 'react';
import { Activity, Film, Layers, Pause, Play, Shield, Sparkles, Square, Users } from 'lucide-react';
import { api } from '../lib/api';

export type StudioModeKey = 'all' | '2d_animation' | '3d_animation' | 'realistic_video';

interface NextGenVideoStudioProps {
  initialStudio?: StudioModeKey;
  onJobQueued: (jobId: string) => void;
  onOpenCharacters: () => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}

const DURATION_PRESETS = [
  { label: '15 sn', sec: 15 },
  { label: '30 sn', sec: 30 },
  { label: '60 sn', sec: 60 },
  { label: '90 sn', sec: 90 },
  { label: '3 dk', sec: 180 },
  { label: '5 dk', sec: 300 },
  { label: '10 dk', sec: 600 },
];

const OUTPUT_FORMATS = [
  { id: '1080x1920', label: '1080×1920 (Shorts / TikTok / Reels)', ratio: '9:16' },
  { id: '1920x1080', label: '1920×1080 (YouTube Yatay)', ratio: '16:9' },
  { id: '1080x1080', label: '1080×1080 (Kare)', ratio: '1:1' },
  { id: '720p', label: '720p (Hızlı)', ratio: '9:16' },
  { id: '4k', label: '4K Upscale (Real-ESRGAN)', ratio: '9:16' },
];

export const NextGenVideoStudio: React.FC<NextGenVideoStudioProps> = ({
  initialStudio = 'all',
  onJobQueued,
  onOpenCharacters,
  notify,
}) => {
  const [studioCatalog, setStudioCatalog] = useState<Record<string, any>>({});
  const [studioId, setStudioId] = useState<'2d_animation' | '3d_animation' | 'realistic_video'>(
    initialStudio === 'all' ? 'realistic_video' : initialStudio,
  );
  const [styleId, setStyleId] = useState('photorealistic');
  const [topic, setTopic] = useState('');
  const [profile, setProfile] = useState<'eco' | 'balanced' | 'max_quality' | 'smart_auto'>('balanced');
  const [durationSec, setDurationSec] = useState<number>(30);
  const [customDur, setCustomDur] = useState<string>('45');
  const [outputFormat, setOutputFormat] = useState('1080x1920');
  const [aspectRatio, setAspectRatio] = useState<'9:16' | '16:9' | '1:1'>('9:16');
  const [container, setContainer] = useState<'mp4' | 'webm' | 'mov'>('mp4');
  const [language, setLanguage] = useState<'tr' | 'en'>('tr');
  const [emotion, setEmotion] = useState('dogal_anlatici');
  const [offlineMode, setOfflineMode] = useState(false);
  const [useBlenderEditable, setUseBlenderEditable] = useState(false);
  const [characters, setCharacters] = useState<any[]>([]);
  const [selectedCharId, setSelectedCharId] = useState<string>('');
  const [estimate, setEstimate] = useState<any | null>(null);
  const [orch, setOrch] = useState<any | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (initialStudio !== 'all') {
      setStudioId(initialStudio);
    }
  }, [initialStudio]);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const [st, chars, osnap] = await Promise.all([
          api.getV6Studios(),
          api.getV6Characters(),
          api.getV6OrchestratorStatus(),
        ]);
        if (!active) return;
        setStudioCatalog(st.studios || {});
        setCharacters(chars.characters || []);
        setOrch(osnap);
      } catch {
        // Initial load failures handled gracefully
      }
    })();
    const id = window.setInterval(async () => {
      try {
        const osnap = await api.getV6OrchestratorStatus();
        if (active) setOrch(osnap);
      } catch {}
    }, 3500);
    return () => {
      active = false;
      window.clearInterval(id);
    };
  }, []);

  const currentStudio = studioCatalog[studioId];
  const styles: any[] = useMemo(() => currentStudio?.styles || [], [currentStudio]);

  useEffect(() => {
    if (styles.length && !styles.some((s) => s.id === styleId)) {
      setStyleId(styles[0].id);
    }
  }, [studioId, styles, styleId]);

  useEffect(() => {
    let ok = true;
    api
      .getV6Estimate(durationSec, profile)
      .then((res) => {
        if (ok) setEstimate(res);
      })
      .catch(() => {});
    return () => {
      ok = false;
    };
  }, [durationSec, profile]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!topic.trim()) {
      notify('Lütfen bir konu veya sahne hikâyesi yazın.', 'error');
      return;
    }
    setBusy(true);
    try {
      const res = await api.createV6Production({
        topic: topic.trim(),
        studio_id: studioId,
        style_id: styleId,
        profile,
        duration_sec: durationSec,
        aspect_ratio: aspectRatio,
        output_format: outputFormat,
        container,
        language,
        emotion,
        character_id: selectedCharId || null,
        offline_mode: offlineMode,
        use_blender_editable_3d: studioId === '3d_animation' && useBlenderEditable,
      });
      notify(`Wan 2.2 üretimi kuyruğa alındı (${durationSec} sn · ${res.estimate?.estimated_scenes || ''} sahne).`, 'ok');
      onJobQueued(res.job_id);
    } catch (err: any) {
      notify(err?.message || 'Üretim kuyruğa eklenemedi.', 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      {/* Live AI Resource Orchestrator Status Bar */}
      <div className="ap5-card" style={{ padding: 16, display: 'flex', flexWrap: 'wrap', gap: 14, justifyContent: 'space-between', alignItems: 'center' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <Activity size={18} style={{ color: 'var(--ap5-blue)' }} />
          <div>
            <div style={{ fontWeight: 600, fontSize: 13.5 }}>
              AI Resource Orchestrator · Durum: <span style={{ color: 'var(--ap5-blue)' }}>{orch?.state || 'IDLE'}</span>
              {orch?.active_model ? ` · Aktif Model: ${orch.active_model}` : ' · Sıralı Tek-Model Kilidi (Max=1)'}
            </div>
            <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>
              {orch?.stage_description || 'Hazır'} · VRAM: {orch?.metrics?.vram_used_mb ?? '—'}/{orch?.metrics?.vram_total_mb ?? 8192} MB · GPU {orch?.metrics?.gpu_temp_c ?? '—'}°C · RAM {orch?.metrics?.ram_percent ?? '—'}%
            </div>
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="ap5-btn" onClick={async () => { await api.pauseV6Orchestrator(); notify('Duraklatıldı.', 'info'); }}>
            <Pause size={13} /> Duraklat
          </button>
          <button type="button" className="ap5-btn" onClick={async () => { await api.resumeV6Orchestrator(); notify('Devam ediliyor.', 'ok'); }}>
            <Play size={13} /> Devam Et
          </button>
          <button type="button" className="ap5-btn danger" onClick={async () => { await api.cancelV6Orchestrator(); notify('İptal sinyali ve bellek temizliği uygulandı.', 'info'); }}>
            <Square size={13} /> İptal &amp; Kapat
          </button>
        </div>
      </div>

      {/* Studio Switcher Tabs */}
      {initialStudio === 'all' && (
        <div className="ap5-card" style={{ padding: 10, display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {(['2d_animation', '3d_animation', 'realistic_video'] as const).map((sid) => (
            <button
              key={sid}
              type="button"
              className={`ap5-btn ${studioId === sid ? 'primary' : ''}`}
              onClick={() => setStudioId(sid)}
            >
              <Film size={14} /> {studioCatalog[sid]?.name_tr || sid}
            </button>
          ))}
        </div>
      )}

      {/* Honest 3D Studio Notice */}
      {studioId === '3d_animation' && (
        <div className="ap5-card" style={{ padding: 14, borderLeft: '3px solid var(--ap5-blue)', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
          <div style={{ fontSize: 12.5 }}>
            <strong>3D Üretim Modu Şeffaflığı:</strong> Wan 2.2 ile üretilen 3D görünümlü videolar piksel tabanlıdır (gerçek düzenlenebilir sahne değildir). Gerçek düzenlenebilir <code>.blend</code> sahnesi için Blender 4.5 LTS alternatifini seçebilirsiniz.
          </div>
          <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12.5, fontWeight: 500, cursor: 'pointer' }}>
            <input type="checkbox" checked={useBlenderEditable} onChange={(e) => setUseBlenderEditable(e.target.checked)} />
            Blender 4.5 LTS Düzenlenebilir 3D
          </label>
        </div>
      )}

      <form onSubmit={handleCreate} className="ap5-card" style={{ padding: 20, display: 'flex', flexDirection: 'column', gap: 18 }}>
        <div>
          <label style={{ display: 'block', fontSize: 12.5, fontWeight: 600, marginBottom: 6 }}>
            Video Konusu / Yönetmen Brief&apos;i ({currentStudio?.name_tr || studioId})
          </label>
          <textarea
            className="vf4-input"
            rows={3}
            placeholder="Örn: Sisli gece şehrinde neon ışıklar altında yürüyen dedektif veya derin deniz gizemi..."
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
          />
        </div>

        {/* Style Grid (11-12 Styles per Studio) */}
        <div>
          <div style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 8 }}>Görsel Stil Şablonu ({styles.length} stil · Ortak Wan 2.2 Motoru)</div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(175px, 1fr))', gap: 8 }}>
            {styles.map((st) => (
              <button
                key={st.id}
                type="button"
                className={`ap5-btn ${styleId === st.id ? 'primary' : ''}`}
                style={{ justifyContent: 'flex-start', height: 'auto', padding: '9px 12px', textAlign: 'left' }}
                onClick={() => setStyleId(st.id)}
              >
                <Sparkles size={13} />
                <span>{st.name_tr}</span>
              </button>
            ))}
          </div>
        </div>

        {/* Duration + Profile + Format */}
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 14 }}>
          <div>
            <div style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 6 }}>Süre ({durationSec} sn)</div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 6 }}>
              {DURATION_PRESETS.map((p) => (
                <button key={p.sec} type="button" className={`ap5-btn ${durationSec === p.sec ? 'primary' : ''}`} onClick={() => setDurationSec(p.sec)}>
                  {p.label}
                </button>
              ))}
            </div>
            <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              <input
                type="number"
                min={10}
                max={900}
                className="vf4-input"
                style={{ width: 90 }}
                value={customDur}
                onChange={(e) => setCustomDur(e.target.value)}
              />
              <button type="button" className="ap5-btn" onClick={() => setDurationSec(Math.max(10, Math.min(900, Number(customDur) || 30)))}>
                Özel Süre Uygula
              </button>
            </div>
            {estimate?.warning_tr && (
              <div style={{ marginTop: 6, fontSize: 11.5, color: 'var(--ap5-label-2)' }}>{estimate.warning_tr}</div>
            )}
          </div>

          <div>
            <div style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 6 }}>Donanım Performans Profili</div>
            <select className="vf4-input" value={profile} onChange={(e) => setProfile(e.target.value as any)}>
              <option value="balanced">Balanced Mode (RTX 3060 Ti Varsayılan · 480p → 1080p)</option>
              <option value="eco">Eco Mode (Düşük Kaynak / Arka Plan)</option>
              <option value="max_quality">Max Quality Mode (Yüksek Adım + RIFE + QC)</option>
              <option value="smart_auto">Smart Auto Mode (Otomatik Donanım Seçimi)</option>
            </select>

            <div style={{ fontSize: 12.5, fontWeight: 600, marginTop: 10, marginBottom: 6 }}>Karakter Tutarlılığı (Character Bible)</div>
            <div style={{ display: 'flex', gap: 6 }}>
              <select className="vf4-input" value={selectedCharId} onChange={(e) => setSelectedCharId(e.target.value)}>
                <option value="">Otomatik Character Bible Oluştur</option>
                {characters.map((c) => (
                  <option key={c.id} value={c.id}>{c.name} (Seed {c.seed})</option>
                ))}
              </select>
              <button type="button" className="ap5-btn" onClick={onOpenCharacters} title="Karakter Kütüphanesi">
                <Users size={14} />
              </button>
            </div>
          </div>

          <div>
            <div style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 6 }}>Çıktı Formatı &amp; Konteyner</div>
            <select
              className="vf4-input"
              value={outputFormat}
              onChange={(e) => {
                const v = e.target.value;
                setOutputFormat(v);
                const found = OUTPUT_FORMATS.find((f) => f.id === v);
                if (found) setAspectRatio(found.ratio as any);
              }}
            >
              {OUTPUT_FORMATS.map((f) => (
                <option key={f.id} value={f.id}>{f.label}</option>
              ))}
            </select>
            <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
              <select className="vf4-input" value={container} onChange={(e) => setContainer(e.target.value as any)}>
                <option value="mp4">MP4 (H.264 NVENC)</option>
                <option value="mov">MOV</option>
                <option value="webm">WebM (VP9)</option>
              </select>
              <select className="vf4-input" value={language} onChange={(e) => setLanguage(e.target.value as any)}>
                <option value="tr">Türkçe (VoxCPM2)</option>
                <option value="en">English (VoxCPM2)</option>
              </select>
            </div>
          </div>
        </div>

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
          <div style={{ display: 'flex', gap: 14, alignItems: 'center', flexWrap: 'wrap' }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12.5, cursor: 'pointer' }}>
              <input type="checkbox" checked={offlineMode} onChange={(e) => setOfflineMode(e.target.checked)} />
              <Shield size={13} /> Tam Çevrimdışı Mod
            </label>
            <select className="vf4-input" style={{ width: 200 }} value={emotion} onChange={(e) => setEmotion(e.target.value)}>
              <option value="dogal_anlatici">Duygu: Doğal Anlatıcı</option>
              <option value="heyecan">Duygu: Heyecan</option>
              <option value="uzgunluk">Duygu: Üzüntü</option>
              <option value="korku_fisilti">Duygu: Korku / Fısıltı</option>
              <option value="merak">Duygu: Merak</option>
              <option value="gerilim">Duygu: Gerilim</option>
            </select>
          </div>
          <button type="submit" disabled={busy} className="ap5-btn primary" style={{ height: 38, padding: '0 20px', fontWeight: 600 }}>
            <Layers size={15} /> {busy ? 'Kuyruğa Alınıyor...' : 'Wan 2.2 Üretimini Başlat'}
          </button>
        </div>
      </form>
    </div>
  );
};
