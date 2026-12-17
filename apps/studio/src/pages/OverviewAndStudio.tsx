import React, { useEffect, useState } from 'react';
import {
  Activity,
  Cpu,
  HardDrive,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Square,
  Video,
} from 'lucide-react';
import { api } from '../lib/api';
import { ScreenId } from '../lib/i18n';

interface PageProps {
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
  navigate: (screen: ScreenId, productionId?: string) => void;
}

const TEMPLATES = [
  { id: 'mechanical_loop', name: 'Mekanik Sonsuz Döngü (3D)', engine: 'blender_3d', cat: 'mechanical_loop_3d' },
  { id: 'marble_physics', name: 'Mermer Fizik Zinciri (3D)', engine: 'blender_3d', cat: 'physics_simulation' },
  { id: 'planet_scale', name: 'Gezegen Boyut Karşılaştırması (3D)', engine: 'blender_3d', cat: 'science_comparison' },
  { id: 'miniature_diorama', name: 'Minyatür Diorama Yolculuğu (3D)', engine: 'blender_3d', cat: 'miniature_world' },
  { id: 'robot_story', name: 'Özgün Robot Karakter Hikâyesi (3D)', engine: 'blender_3d', cat: 'character_story_3d' },
  { id: 'exploded_assembly', name: 'Patlatılmış Mühendislik Montajı (3D)', engine: 'blender_3d', cat: 'engineering_explainer' },
  { id: 'kinetic_typography', name: '[Arşiv Legacy] Kinetik Tipografi (2D — Hikâye Modunda Kapalı)', engine: 'animation_2d', cat: 'motion_graphics_2d' },
  { id: 'science_explainer', name: '[Arşiv Legacy] Bilim Grafiği (2D — Hikâye Modunda Kapalı)', engine: 'animation_2d', cat: 'science_graphics_2d' },
];

export const OverviewPage: React.FC<PageProps> = ({ notify, navigate }) => {
  const [data, setData] = useState<any>(null);
  const [precheck, setPrecheck] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  const load = async () => {
    try {
      const ov = await api.getOverview();
      setData(ov);
    } catch (e: any) {
      notify(e.message, 'error');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    const id = window.setInterval(load, 6000);
    return () => window.clearInterval(id);
  }, []);

  const handleStartSystem = async () => {
    try {
      const chk = await api.startCheck();
      setPrecheck(chk);
      if (!chk.can_start_local_media) {
        notify('Ön kontrol eksik bileşen buldu; detayları inceleyin.', 'error');
        return;
      }
      await api.resumeSystem();
      notify('Üretim sistemi ön kontrolden geçti ve etkinleştirildi.', 'ok');
      void load();
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  const handlePauseSystem = async () => {
    try {
      await api.pauseSystem();
      notify('Yeni iş alımı duraklatıldı; çalışan iş güvenle tamamlanacak.', 'info');
      void load();
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  if (loading || !data) {
    return <div className="panel">Sistem verileri yükleniyor...</div>;
  }

  const c = data.counters;
  const r = data.resources;
  const gpu = r.gpu || {};
  const paused = Boolean(data.health?.automation_mode?.production_paused);

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Ana Kontrol Merkezi</h1>
          <p className="page-subtitle">
            Tüm yerel AI, Blender 3D, 2D motion, FFmpeg ve n8n orkestrasyon durumu tek ekranda. Sayıların tamamı gerçek PostgreSQL ve donanım telemetrisinden beslenir.
          </p>
        </div>
        <div className="row">
          {paused ? (
            <button type="button" className="btn btn-primary" onClick={handleStartSystem}>
              <Play size={15} /> Sistemi Başlat
            </button>
          ) : (
            <button type="button" className="btn" onClick={handlePauseSystem}>
              <Pause size={15} /> Üretimi Duraklat
            </button>
          )}
          <button type="button" className="btn btn-primary" onClick={() => navigate('story_studio')}>
            <Sparkles size={15} /> Hikâye Stüdyosu
          </button>
          <button type="button" className="btn" onClick={() => navigate('voice_studio')}>
            Ses Stüdyosu
          </button>
          <button type="button" className="btn btn-ghost" onClick={load} aria-label="Yenile">
            <RefreshCw size={15} />
          </button>
        </div>
      </div>

      {precheck && !precheck.ready && (
        <div className="notice notice-warn">
          <div>
            <strong>Başlatma Ön Kontrol Uyarısı</strong>
            <div style={{ marginTop: 4 }}>
              {(precheck.checks || [])
                .filter((x: any) => !x.ok)
                .map((x: any) => `${x.name}: ${x.remediation}`)
                .join(' · ')}
            </div>
          </div>
        </div>
      )}

      <div className="metric-strip" aria-label="Özet üretim sayaçları">
        <div className="metric-cell">
          <div className="metric-label">Toplam Üretim</div>
          <div className="metric-value">{c.productions_total}</div>
          <div className="metric-meta">{c.productions_approved} onaylı · {c.productions_needs_review} incelemede</div>
        </div>
        <div className="metric-cell">
          <div className="metric-label">Aktif İş Kuyruğu</div>
          <div className="metric-value">{c.jobs_active}</div>
          <div className="metric-meta">{c.jobs_failed} başarısız iş</div>
        </div>
        <div className="metric-cell">
          <div className="metric-label">Yayın Durumu</div>
          <div className="metric-value">{c.publishes_completed}</div>
          <div className="metric-meta">{c.publishes_scheduled} planlı · Kilit {data.health.publish_kill_switch ? 'AÇIK' : 'KAPALI'}</div>
        </div>
        <div className="metric-cell">
          <div className="metric-label">RTX GPU VRAM</div>
          <div className="metric-value">{gpu.available ? `${gpu.vram_used_mb} MiB` : 'N/A'}</div>
          <div className="metric-meta">
            {gpu.available ? `${gpu.vram_free_mb} MiB serbest · ${gpu.temperature_c ?? 'N/A'}°C` : 'GPU algılanamadı'}
          </div>
        </div>
      </div>

      <div className="split-wide">
        <div className="panel stack-sm">
          <div className="panel-header">
            <h2 className="panel-title">Son Üretilen Videolar</h2>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => navigate('library')}>
              Tüm Kütüphane
            </button>
          </div>
          {data.recent_productions.length === 0 ? (
            <div className="empty-state">
              <Video size={26} />
              <h3>Henüz video üretilmedi</h3>
              <p>İçerik Stüdyosu’ndan bir 3D veya 2D şablon seçip tek tıkla ilk gerçek yerel MP4 çıktınızı oluşturun.</p>
              <button type="button" className="btn btn-primary" onClick={() => navigate('studio')}>
                İçerik Stüdyosunu Aç
              </button>
            </div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Başlık</th>
                    <th>Şablon</th>
                    <th>Durum</th>
                    <th>Eylem</th>
                  </tr>
                </thead>
                <tbody>
                  {data.recent_productions.map((p: any) => (
                    <tr key={p.id}>
                      <td><strong>{p.title}</strong></td>
                      <td className="mono">{p.template_name}</td>
                      <td>
                        <span className={`badge ${p.status === 'APPROVED' ? 'badge-ok' : p.status === 'FAILED' ? 'badge-danger' : 'badge-warn'}`}>
                          {p.status}
                        </span>
                      </td>
                      <td>
                        <button type="button" className="btn btn-sm" onClick={() => navigate('library', p.id)}>
                          İncele
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="stack-md">
          <div className="panel stack-sm">
            <div className="panel-header">
              <h2 className="panel-title">Canlı Donanım ve Servisler</h2>
              <Cpu size={16} color="var(--text-muted)" />
            </div>
            <div className="stack-sm">
              <div className="row-between"><span>CPU / RAM</span><span className="mono">{r.cpu_percent}% · {r.ram_used_gb}/{r.ram_total_gb} GB</span></div>
              <div className="meter-track"><div className="meter-fill" style={{ width: `${r.ram_percent}%` }} /></div>
              <div className="row-between"><span>Disk ({r.media_disk_drive})</span><span className="mono">{r.media_disk_free_gb} GB boş</span></div>
              <div className="row-between" style={{ paddingTop: 6, borderTop: '1px solid var(--border-subtle)' }}>
                <span>PostgreSQL 17</span>
                <span className={`badge ${data.health.database === 'healthy' ? 'badge-ok' : 'badge-danger'}`}>{data.health.database}</span>
              </div>
              <div className="row-between">
                <span>Lemonade Local AI</span>
                <span className={`badge ${data.health.lemonade === 'healthy' ? 'badge-ok' : 'badge-warn'}`}>{data.health.lemonade}</span>
              </div>
              <div className="row-between">
                <span>n8n Orkestratör</span>
                <span className={`badge ${data.health.n8n === 'healthy' ? 'badge-ok' : 'badge-warn'}`}>{data.health.n8n}</span>
              </div>
              <div className="row-between">
                <span>Blender 4.5 LTS / FFmpeg</span>
                <span className={`badge ${data.health.blender_ready && data.health.ffmpeg_ready ? 'badge-ok' : 'badge-danger'}`}>
                  {data.health.blender_ready && data.health.ffmpeg_ready ? 'HAZIR' : 'EKSİK'}
                </span>
              </div>
            </div>
          </div>

          <div className="panel stack-sm">
            <div className="panel-header">
              <h2 className="panel-title">Canlı Olay Akışı</h2>
              <Activity size={16} color="var(--text-muted)" />
            </div>
            {data.recent_events.length === 0 ? (
              <div style={{ color: 'var(--text-muted)', fontSize: 13 }}>Henüz sistem olayı kaydedilmedi.</div>
            ) : (
              <div className="stack-sm" style={{ maxHeight: 230, overflowY: 'auto' }}>
                {data.recent_events.slice(0, 8).map((ev: any) => (
                  <div key={ev.id} style={{ fontSize: 12.5, paddingBottom: 6, borderBottom: '1px solid var(--border-subtle)' }}>
                    <div className="row-between">
                      <span className="mono" style={{ color: 'var(--accent)' }}>{ev.event_type}</span>
                      <span className="mono" style={{ color: 'var(--text-muted)' }}>
                        {new Date(ev.created_at).toLocaleTimeString('tr-TR')}
                      </span>
                    </div>
                    <div style={{ color: 'var(--text-secondary)', marginTop: 2 }}>{ev.message}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export const ContentStudioPage: React.FC<PageProps> = ({ notify, navigate }) => {
  const [channels, setChannels] = useState<any[]>([]);
  const [channelId, setChannelId] = useState('');
  const [title, setTitle] = useState('Precision Brass Planetary Escapement Loop');
  const [brief, setBrief] = useState(
    'İlk 2 saniyede dönen pirinç dişlilerle açılan, kusursuz başlangıç-bitiş uyumlu 20 saniyelik 9:16 3D mekanik döngü.',
  );
  const [template, setTemplate] = useState('mechanical_loop');
  const [duration, setDuration] = useState(18);
  const [profile, setProfile] = useState<'preview' | 'balanced' | 'premium'>('balanced');
  const [seed, setSeed] = useState(42);
  const [language, setLanguage] = useState('en-US');
  const [voiceMode, setVoiceMode] = useState<'non_verbal' | 'local_tts'>('non_verbal');
  const [useLlm, setUseLlm] = useState(true);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    api.getChannels().then((r) => {
      const list = r.data || [];
      setChannels(list);
      if (list[0]) setChannelId(list[0].id);
    }).catch(() => {});
  }, []);

  const selectedTpl = TEMPLATES.find((t) => t.id === template) || TEMPLATES[0];

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    try {
      const res = await api.createProduction({
        channel_id: channelId || undefined,
        title,
        brief_text: brief,
        category: selectedTpl.cat,
        language,
        target_duration_sec: duration,
        render_profile: profile,
        engine_type: selectedTpl.engine,
        template_name: selectedTpl.id,
        seed,
        use_llm: useLlm,
        voice_mode: voiceMode,
      });
      notify(`Üretim kuyruğa alındı (Job: ${res.job_id.slice(0, 8)})`, 'ok');
      navigate('queue');
    } catch (err: any) {
      notify(err.message, 'error');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">3D / 2D Şablon Stüdyosu</h1>
          <p className="page-subtitle">
            Klasik 3D döngü ve arşiv 2D şablonları. Çok-planlı karakter hikâyesi ve Türkçe seslendirme için Hikâye Stüdyosu’nu kullanın; eski basit HUD/infografik modu Hikâye Modu’nda kapalıdır.
          </p>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => navigate('story_studio')}>
          <Sparkles size={15} /> Hikâye Stüdyosuna Geç
        </button>
      </div>

      <form className="panel stack-md" onSubmit={handleSubmit}>
        <div className="grid-2">
          <div className="field">
            <label htmlFor="st-channel">Kanal Profili</label>
            <select id="st-channel" className="select" value={channelId} onChange={(e) => setChannelId(e.target.value)}>
              {channels.map((ch) => (
                <option key={ch.id} value={ch.id}>{ch.brand_name} ({ch.locale})</option>
              ))}
            </select>
          </div>

          <div className="field">
            <label htmlFor="st-template">Üretim Şablonu (6 Özgün 3D + 2D Motion)</label>
            <select id="st-template" className="select" value={template} onChange={(e) => setTemplate(e.target.value)}>
              {TEMPLATES.map((t) => (
                <option key={t.id} value={t.id}>{t.name}</option>
              ))}
            </select>
          </div>
        </div>

        <div className="field">
          <label htmlFor="st-title">Video Başlığı</label>
          <input id="st-title" className="input" required minLength={3} value={title} onChange={(e) => setTitle(e.target.value)} />
        </div>

        <div className="field">
          <label htmlFor="st-brief">İçerik Brief’i ve Görsel Vaat</label>
          <textarea id="st-brief" className="textarea" required minLength={5} value={brief} onChange={(e) => setBrief(e.target.value)} />
        </div>

        <div className="grid-4">
          <div className="field">
            <label htmlFor="st-dur">Hedef Süre (sn)</label>
            <input id="st-dur" type="number" min={5} max={45} className="input" value={duration} onChange={(e) => setDuration(Number(e.target.value))} />
          </div>
          <div className="field">
            <label htmlFor="st-prof">Render Profili</label>
            <select id="st-prof" className="select" value={profile} onChange={(e) => setProfile(e.target.value as any)}>
              <option value="preview">Preview (Hızlı 360x640)</option>
              <option value="balanced">Balanced (1080x1920 EEVEE)</option>
              <option value="premium">Premium (1080x1920 Yüksek)</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="st-voice">Ses Profili</label>
            <select id="st-voice" className="select" value={voiceMode} onChange={(e) => setVoiceMode(e.target.value as any)}>
              <option value="non_verbal">Konuşmasız (Procedural Foley + Synth)</option>
              <option value="local_tts">Yerel TTS Anlatım + Altyazı</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="st-seed">Özgünlük Tohumu (Seed)</label>
            <input id="st-seed" type="number" min={1} className="input" value={seed} onChange={(e) => setSeed(Number(e.target.value))} />
          </div>
        </div>

        <div className="row-between" style={{ paddingTop: 10, borderTop: '1px solid var(--border-subtle)' }}>
          <div className="row">
            <label className="row" style={{ cursor: 'pointer' }}>
              <input type="checkbox" checked={useLlm} onChange={(e) => setUseLlm(e.target.checked)} />
              <span>Lemonade Yerel AI Ajanları (Senaryo + Storyboard + Scene Plan)</span>
            </label>
            <select aria-label="İçerik dili" className="select" style={{ width: 120 }} value={language} onChange={(e) => setLanguage(e.target.value)}>
              <option value="en-US">en-US</option>
              <option value="tr-TR">tr-TR</option>
              <option value="de-DE">de-DE</option>
            </select>
          </div>
          <button type="submit" className="btn btn-primary" disabled={submitting}>
            <Sparkles size={15} /> {submitting ? 'Kuyruğa Alınıyor...' : 'Tek Tıkla Üret'}
          </button>
        </div>
      </form>
    </div>
  );
};

export const QueuePage: React.FC<PageProps> = ({ notify, navigate }) => {
  const [jobs, setJobs] = useState<any[]>([]);
  const load = async () => {
    try {
      const r = await api.getJobs();
      setJobs(r.data || []);
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  useEffect(() => {
    void load();
    const id = window.setInterval(load, 3000);
    return () => window.clearInterval(id);
  }, []);

  const act = async (fn: () => Promise<any>, label: string) => {
    try {
      await fn();
      notify(label, 'ok');
      void load();
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Üretim Kuyruğu</h1>
          <p className="page-subtitle">
            PostgreSQL SKIP LOCKED dayanıklı iş kuyruğu. Aynı anda yalnızca bir ağır GPU işi yürütülür; ETA yalnızca ölçülen kare hızına dayanır.
          </p>
        </div>
        <div className="row">
          <button type="button" className="btn" onClick={() => act(() => api.recoverLeases(), 'Süresi dolan kilitler kontrol edildi')}>
            <HardDrive size={14} /> Kilit Kurtar
          </button>
          <button type="button" className="btn btn-ghost" onClick={load}><RefreshCw size={14} /></button>
        </div>
      </div>

      <div className="panel">
        {jobs.length === 0 ? (
          <div className="empty-state">
            <h3>Kuyrukta aktif iş yok</h3>
            <p>İçerik Stüdyosu’ndan yeni bir video üretimi başlattığınızda aşamalar ve kare ilerlemesi burada canlı görünür.</p>
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>İş / Tür</th>
                  <th>Aşama</th>
                  <th>Durum</th>
                  <th>İlerleme & Kareler</th>
                  <th>ETA</th>
                  <th>İşlemler</th>
                </tr>
              </thead>
              <tbody>
                {jobs.map((j) => (
                  <tr key={j.id}>
                    <td>
                      <div className="mono">{j.id.slice(0, 8)}</div>
                      <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>{j.job_type} · Deneme {j.attempt_count}/{j.max_attempts}</div>
                    </td>
                    <td className="mono">{j.current_stage}</td>
                    <td>
                      <span className={`badge ${j.status === 'SUCCEEDED' ? 'badge-ok' : j.status === 'FAILED' ? 'badge-danger' : j.status === 'RUNNING' ? 'badge-info' : 'badge-neutral'}`}>
                        {j.status}
                      </span>
                      {j.error_message && <div style={{ fontSize: 11.5, color: 'var(--danger)', maxWidth: 260 }}>{j.error_message}</div>}
                    </td>
                    <td style={{ minWidth: 160 }}>
                      <div className="meter-track"><div className="meter-fill" style={{ width: `${Math.min(100, j.progress_pct || 0)}%` }} /></div>
                      <div className="mono" style={{ color: 'var(--text-muted)', marginTop: 3 }}>
                        {Math.round(j.progress_pct || 0)}% {j.frames_total > 0 ? `(${j.frames_completed}/${j.frames_total} kare)` : ''}
                      </div>
                    </td>
                    <td className="mono">{j.eta_seconds != null ? `${Math.round(j.eta_seconds)}s` : 'N/A'}</td>
                    <td>
                      <div className="row">
                        {j.production_id && (
                          <button type="button" className="btn btn-sm" onClick={() => navigate('library', j.production_id)}>Video</button>
                        )}
                        {['QUEUED', 'RUNNING'].includes(j.status) && (
                          <button type="button" className="btn btn-sm" onClick={() => act(() => api.pauseJob(j.id), 'Duraklatma istendi')}>
                            <Pause size={13} />
                          </button>
                        )}
                        {['QUEUED', 'LEASED', 'RUNNING', 'PAUSED'].includes(j.status) && (
                          <button type="button" className="btn btn-sm btn-danger" onClick={() => act(() => api.cancelJob(j.id), 'İptal istendi')}>
                            <Square size={13} />
                          </button>
                        )}
                        {['FAILED', 'CANCELLED', 'PAUSED', 'BLOCKED'].includes(j.status) && (
                          <button type="button" className="btn btn-sm" onClick={() => act(() => api.retryJob(j.id), 'İş yeniden kuyruğa alındı')}>
                            <RotateCcw size={13} />
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};
