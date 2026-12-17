import React, { useEffect, useState } from 'react';
import { Archive, Cpu, HardDrive, Plus, RefreshCw, Shield, Trash2 } from 'lucide-react';
import { api } from '../lib/api';

interface Props {
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}

export const ChannelsPage: React.FC<Props> = ({ notify }) => {
  const [channels, setChannels] = useState<any[]>([]);
  const [brandName, setBrandName] = useState('');
  const [locale, setLocale] = useState('tr-TR');

  const load = async () => {
    const r = await api.getChannels();
    setChannels(r.data || []);
  };

  useEffect(() => {
    load().catch((e) => notify(e.message, 'error'));
  }, []);

  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await api.createChannel({ brand_name: brandName, locale });
      setBrandName('');
      notify('Yeni marka/kanal profili oluşturuldu.', 'ok');
      void load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Marka ve Kanal Profilleri</h1>
          <p className="page-subtitle">
            Her kanal kendi diline, renk paletine, yasak konularına, ses tercihine ve yayın politikasına sahiptir. Markalar sosyal hesaplardan bağımsız yönetilir.
          </p>
        </div>
      </div>

      <form className="panel grid-3" onSubmit={create}>
        <div className="field">
          <label htmlFor="ch-name">Yeni Marka / Kanal Adı</label>
          <input id="ch-name" className="input" required minLength={2} value={brandName} onChange={(e) => setBrandName(e.target.value)} placeholder="Örn: Bilim Minyatürleri TR" />
        </div>
        <div className="field">
          <label htmlFor="ch-loc">İçerik Dili</label>
          <select id="ch-loc" className="select" value={locale} onChange={(e) => setLocale(e.target.value)}>
            <option value="en-US">en-US (Global İngilizce / Konuşmasız)</option>
            <option value="tr-TR">tr-TR (Türkçe)</option>
            <option value="de-DE">de-DE (Almanca)</option>
          </select>
        </div>
        <div className="field" style={{ justifyContent: 'flex-end' }}>
          <button type="submit" className="btn btn-primary"><Plus size={14} /> Kanal Profili Oluştur</button>
        </div>
      </form>

      <div className="grid-2">
        {channels.map((ch) => (
          <div key={ch.id} className="panel stack-sm">
            <div className="row-between">
              <h2 className="panel-title">{ch.brand_name}</h2>
              <span className="badge badge-neutral">{ch.publish_mode}</span>
            </div>
            <div style={{ fontSize: 13, color: 'var(--text-secondary)' }}>{ch.audience}</div>
            <div className="mono" style={{ color: 'var(--text-muted)' }}>
              Dil: {ch.locale} · Süre: {ch.duration_min_sec}–{ch.duration_max_sec}s · Günlük Limit: {ch.daily_publish_cap}<br />
              Ses: {ch.voice_id || 'Konuşmasız (Procedural Foley/Synth)'} · AI Disclosure: {ch.ai_disclosure_policy}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};

export const ModelsPage: React.FC<Props> = ({ notify }) => {
  const [slots, setSlots] = useState<any[]>([]);
  const [lemOnline, setLemOnline] = useState(false);
  const [testingSlot, setTestingSlot] = useState('');

  const load = async () => {
    const r = await api.getSingleStackStatus();
    setSlots(r.slots || []);
    setLemOnline(Boolean(r.lemonade_online));
  };

  useEffect(() => {
    load().catch((e) => notify(e.message, 'error'));
  }, []);

  const sync = async () => {
    try {
      await api.syncModels();
      await load();
      notify('Tek-Model mimarisi ve Lemonade bağlantısı yenilendi.', 'ok');
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  const runSlotTest = async (slot: 'brain' | 'voice' | 'subtitle' | 'visual') => {
    setTestingSlot(slot);
    try {
      const r = await api.testSingleStackSlot(slot);
      notify(`${slot.toUpperCase()} (${r.model_used || 'yerel'}): Hazır (${r.latency_ms ?? '—'} ms) · ${r.detail || ''}`, r.ok ? 'ok' : 'info');
      void load();
    } catch (e: any) {
      notify(e.message, 'error');
    } finally {
      setTestingSlot('');
    }
  };

  return (
    <div className="stack-md" data-testid="page-single-stack-models">
      <div className="page-header">
        <div>
          <h1 className="page-title">Tek-Model AI Mimarisi (4 Uzman Yuva)</h1>
          <p className="page-subtitle">
            RTX 3060 Ti (8 GB VRAM) için sadeleştirilmiş sabit yapı: Karmaşık çoklu modeller yerine her görevde tek en iyi model.
            {' '}Lemonade Server (127.0.0.1:13305): <strong>{lemOnline ? 'Çevrimiçi' : 'Çevrimdışı'}</strong>
          </p>
        </div>
        <div className="row">
          <button type="button" className="btn" onClick={() => api.unloadModels().then(() => { notify('Lemonade VRAM modelleri boşaltıldı.', 'ok'); void load(); })}>
            <Trash2 size={14} /> VRAM Boşalt
          </button>
          <button type="button" className="btn btn-primary" onClick={sync}><RefreshCw size={14} /> Yenile</button>
        </div>
      </div>

      <div className="grid-2">
        {slots.map((sl) => (
          <div key={sl.slot} className="panel stack-sm" data-testid={`slot-${sl.slot}`}>
            <div className="row-between">
              <strong style={{ fontSize: 15 }}>{sl.title_tr}</strong>
              <span className={`badge ${sl.ready ? 'badge-ok' : 'badge-warn'}`}>
                {sl.ready ? 'HAZIR' : 'EKSİK / ÇEVRİMDIŞI'}
              </span>
            </div>
            <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
              <span className="badge badge-info">{sl.model_id}</span>
              <span className="badge badge-neutral">{sl.badge}</span>
              <span className="mono" style={{ color: 'var(--text-muted)' }}>{sl.size_gb} GB</span>
            </div>
            <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>{sl.detail_tr}</div>
            <div className="row-between" style={{ marginTop: 4 }}>
              <span className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                VRAM Durumu: {sl.loaded ? 'Sıcak (Yüklü)' : 'İstek Anında Yüklenir'}
              </span>
              <button
                type="button"
                className="btn btn-sm btn-primary"
                disabled={!sl.ready || testingSlot === sl.slot}
                onClick={() => runSlotTest(sl.slot)}
              >
                <Cpu size={13} /> {testingSlot === sl.slot ? 'Test ediliyor...' : 'Canlı Test'}
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};

export const SystemSecurityPage: React.FC<Props> = ({ notify }) => {
  const [health, setHealth] = useState<any>(null);
  const [backups, setBackups] = useState<any[]>([]);
  const [logs, setLogs] = useState<string[]>([]);
  const [logService, setLogService] = useState('control-api');
  const [busyBackup, setBusyBackup] = useState(false);

  const load = async () => {
    const [h, b, lg] = await Promise.all([api.getHealth(), api.getBackups(), api.getLogs(logService)]);
    setHealth(h);
    setBackups(b.data || []);
    setLogs(lg.lines || []);
  };

  useEffect(() => {
    load().catch((e) => notify(e.message, 'error'));
  }, [logService]);

  const runBackup = async () => {
    setBusyBackup(true);
    try {
      const r = await api.createBackup(false, false, false);
      notify(`Yedek oluşturuldu (SHA-256: ${r.sha256.slice(0, 12)}…)`, 'ok');
      void load();
    } catch (e: any) {
      notify(e.message, 'error');
    } finally {
      setBusyBackup(false);
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Sistem, Depolama ve Güvenlik</h1>
          <p className="page-subtitle">
            Loopback-only port izolasyonu, Windows DPAPI şifreli sır kasası, doğrulanabilir PostgreSQL yedekleme ve maskelenmiş servis logları.
          </p>
        </div>
        <button type="button" className="btn btn-primary" disabled={busyBackup} onClick={runBackup}>
          <Archive size={14} /> {busyBackup ? 'Yedekleniyor...' : 'Hemen Yedek Al'}
        </button>
      </div>

      <div className="grid-2">
        <div className="panel stack-sm">
          <h2 className="panel-title"><Shield size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} /> Güvenlik Duruşu</h2>
          <div className="mono" style={{ color: 'var(--text-secondary)', lineHeight: 1.8 }}>
            Ağ Bağlama: 127.0.0.1 (Yalnızca Loopback — LAN/İnternet Kapalı)<br />
            Control API: 127.0.0.1:8787 · PostgreSQL: 127.0.0.1:5435 · n8n: 127.0.0.1:5678<br />
            Sır Deposu: Windows DPAPI (Kullanıcı Kapsamlı Şifreleme)<br />
            Bulut AI Fallback: {health?.local_only ? 'KAPALI (Local-Only)' : 'AÇIK'}<br />
            Global Yayın Kill Switch: {health?.publish_kill_switch ? 'AKTİF (Kilitli)' : 'DEVRE DIŞI'}
          </div>
        </div>

        <div className="panel stack-sm">
          <h2 className="panel-title"><HardDrive size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} /> Yedekleme Geçmişi ({backups.length})</h2>
          {backups.length === 0 ? (
            <div style={{ color: 'var(--text-muted)', fontSize: 13 }}>Henüz yedek arşivi oluşturulmadı.</div>
          ) : (
            <div className="stack-sm">
              {backups.slice(0, 5).map((b) => (
                <div key={b.id} className="row-between" style={{ fontSize: 12.5 }}>
                  <span className="mono">{b.archive_path.split('\\').pop()}</span>
                  <span className="mono" style={{ color: 'var(--text-muted)' }}>{(b.size_bytes / 1024).toFixed(1)} KB · {b.sha256.slice(0, 10)}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className="panel stack-sm">
        <div className="panel-header">
          <h2 className="panel-title">Maskelenmiş Servis Logları (Secret Redaction Aktif)</h2>
          <select aria-label="Log servisi" className="select" style={{ width: 180 }} value={logService} onChange={(e) => setLogService(e.target.value)}>
            <option value="control-api">Control API</option>
            <option value="media-worker">Media Worker</option>
            <option value="n8n">n8n Orchestrator</option>
            <option value="postgres">PostgreSQL 17</option>
          </select>
        </div>
        <div className="log-box">
          {logs.length > 0 ? logs.join('\n') : 'Seçili servis için henüz log kaydı yok.'}
        </div>
      </div>
    </div>
  );
};
