import React, { useEffect, useState } from 'react';
import { CheckCircle2, Cpu, Download, HardDrive, RefreshCw } from 'lucide-react';
import { api } from '../lib/api';

interface Props {
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}

export const ModelManagerV6Page: React.FC<Props> = ({ notify }) => {
  const [analysis, setAnalysis] = useState<any | null>(null);
  const [downloads, setDownloads] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);

  const load = async () => {
    try {
      const [an, dl] = await Promise.all([api.analyzeV6Models(), api.getV6DownloadTasks()]);
      setAnalysis(an);
      setDownloads(dl.tasks || []);
    } catch {}
  };

  useEffect(() => {
    load();
    const t = window.setInterval(load, 4000);
    return () => window.clearInterval(t);
  }, []);

  const handleSelectDrive = async (drive: string) => {
    try {
      await api.setV6ModelStorage(drive);
      notify(`Model depolama konumu güncellendi: ${drive}\\AI_Models`, 'ok');
      load();
    } catch (err: any) {
      notify(err?.message || 'Sürücü değiştirilemedi.', 'error');
    }
  };

  const handleDownloadMissing = async (ids: string[]) => {
    if (!ids.length) return;
    setBusy(true);
    try {
      await api.downloadV6Models(ids, true);
      notify(`${ids.length} model için güvenli SHA-256 doğrulamalı indirme başlatıldı.`, 'ok');
      load();
    } catch (err: any) {
      notify(err?.message || 'İndirme başlatılamadı.', 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <div className="ap5-card" style={{ padding: 18, display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
        <div>
          <div style={{ fontWeight: 600, fontSize: 15, display: 'flex', alignItems: 'center', gap: 8 }}>
            <Cpu size={16} /> Otomatik Donanım &amp; AI Model Yöneticisi
          </div>
          <div style={{ fontSize: 12.5, color: 'var(--ap5-label-2)', marginTop: 4 }}>
            {analysis?.summary_tr || 'Sistem analiz ediliyor...'}
          </div>
          <div style={{ fontSize: 12, marginTop: 6 }}>
            Çevrimdışı Hazır: <strong>{analysis?.offline_ready ? 'Evet (Tam Yerel)' : `Eksik var (${(analysis?.missing_required || []).join(', ')})`}</strong> · Aktif Konum: <code>{analysis?.storage_root}</code>
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <button type="button" className="ap5-btn" onClick={load}><RefreshCw size={14} /> Yenile</button>
          {(analysis?.missing_required || []).length > 0 && (
            <button type="button" disabled={busy} className="ap5-btn primary" onClick={() => handleDownloadMissing(analysis.missing_required)}>
              <Download size={14} /> Eksikleri İndir
            </button>
          )}
        </div>
      </div>

      {/* Drive Selection (C/D/E/F) */}
      <div className="ap5-card" style={{ padding: 16 }}>
        <div style={{ fontWeight: 600, fontSize: 13.5, marginBottom: 10, display: 'flex', alignItems: 'center', gap: 8 }}>
          <HardDrive size={15} /> Depolama Sürücüsü Seçimi (Otomatik Tespit)
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(220px, 1fr))', gap: 10 }}>
          {(analysis?.drives || []).map((d: any) => (
            <div key={d.drive} className="ap5-card" style={{ padding: 12, border: analysis?.storage_root?.startsWith(d.drive) ? '1px solid var(--ap5-blue)' : undefined }}>
              <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                <strong>{d.drive} ({d.media_type})</strong>
                <span style={{ fontSize: 12 }}>{d.free_gb} / {d.total_gb} GB</span>
              </div>
              {d.warning_tr && <div style={{ fontSize: 11, color: 'var(--ap5-label-2)', marginTop: 4 }}>{d.warning_tr}</div>}
              <button type="button" className="ap5-btn" style={{ marginTop: 8, width: '100%' }} onClick={() => handleSelectDrive(d.drive)}>
                {d.recommended ? 'Önerilen Konum · Seç' : 'Bu Sürücüyü Kullan'}
              </button>
            </div>
          ))}
        </div>
      </div>

      {/* Model Catalog */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(310px, 1fr))', gap: 12 }}>
        {(analysis?.catalog || []).map((m: any) => (
          <div key={m.id} className="ap5-card" style={{ padding: 14, display: 'flex', flexDirection: 'column', gap: 6 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <strong style={{ fontSize: 13.5 }}>{m.name}</strong>
              {m.installed ? (
                <span style={{ color: 'var(--ap5-green)', fontSize: 12, display: 'flex', alignItems: 'center', gap: 4 }}>
                  <CheckCircle2 size={13} /> Kurulu ({m.size_gb} GB)
                </span>
              ) : (
                <button type="button" className="ap5-btn primary" onClick={() => handleDownloadMissing([m.id])}>
                  <Download size={12} /> İndir
                </button>
              )}
            </div>
            <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>{m.role}</div>
            <div style={{ fontSize: 11.5 }}>
              Lisans: {m.license} · VRAM: {m.vram_required_mb} MB · {m.quantization}
            </div>
            <div style={{ fontSize: 11, color: 'var(--ap5-label-3)', wordBreak: 'break-all' }}>{m.path}</div>
          </div>
        ))}
      </div>

      {downloads.length > 0 && (
        <div className="ap5-card" style={{ padding: 14 }}>
          <strong>Aktif İndirmeler</strong>
          {downloads.slice(-3).map((t) => (
            <div key={t.task_id} style={{ fontSize: 12, marginTop: 6 }}>
              {t.model_ids.join(', ')} — Durum: {t.status} {t.error ? `(${t.error})` : ''}
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
