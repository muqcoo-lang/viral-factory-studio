import React, { useEffect, useState } from 'react';
import { Activity, ShieldCheck, Trash2 } from 'lucide-react';
import { api } from '../lib/api';

interface Props {
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}

export const ResourceMonitorV6Page: React.FC<Props> = ({ notify }) => {
  const [hw, setHw] = useState<any | null>(null);
  const [orch, setOrch] = useState<any | null>(null);

  const load = async () => {
    try {
      const [h, o] = await Promise.all([api.getV6Hardware(), api.getV6OrchestratorStatus()]);
      setHw(h);
      setOrch(o);
    } catch {}
  };

  useEffect(() => {
    load();
    const id = window.setInterval(load, 2500);
    return () => window.clearInterval(id);
  }, []);

  const res = hw?.resources;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <div className="ap5-card" style={{ padding: 18, display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
        <div>
          <div style={{ fontWeight: 600, fontSize: 15, display: 'flex', alignItems: 'center', gap: 8 }}>
            <Activity size={16} /> Canlı Donanım &amp; AI Bellek Koruma Merkezi
          </div>
          <div style={{ fontSize: 12.5, color: 'var(--ap5-label-2)', marginTop: 4 }}>
            GPU: {res?.gpu?.name || 'Yükleniyor'} · Sıcaklık: {res?.gpu?.temperature_c ?? '—'}°C (Uyarı {res?.guardrails?.gpu_temp_warn_c ?? 80}°C / Koruma {res?.guardrails?.gpu_temp_protect_c ?? 85}°C)
          </div>
        </div>
        <button
          type="button"
          className="ap5-btn danger"
          onClick={async () => {
            await api.releaseV6Orchestrator();
            notify('Tüm uygulama içi AI modelleri kapatıldı ve bellek serbest bırakıldı.', 'ok');
            load();
          }}
        >
          <Trash2 size={14} /> Tüm AI Modellerini Güvenli Boşalt
        </button>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))', gap: 12 }}>
        <div className="ap5-card" style={{ padding: 14 }}>
          <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)' }}>VRAM (RTX 3060 Ti)</div>
          <div style={{ fontSize: 20, fontWeight: 700, marginTop: 4 }}>{res?.gpu_vram_used_mb ?? 0} / {res?.gpu_vram_total_mb ?? 8192} MiB</div>
          <div style={{ fontSize: 11.5, color: 'var(--ap5-label-3)' }}>Boş: {res?.gpu?.vram_free_mb ?? '—'} MiB</div>
        </div>
        <div className="ap5-card" style={{ padding: 14 }}>
          <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)' }}>Sistem RAM</div>
          <div style={{ fontSize: 20, fontWeight: 700, marginTop: 4 }}>{res?.ram_used_gb ?? 0} / {res?.ram_total_gb ?? 32} GB</div>
          <div style={{ fontSize: 11.5, color: 'var(--ap5-label-3)' }}>Kullanım: %{res?.ram_percent ?? 0} · Boş: {res?.ram_available_gb ?? 0} GB</div>
        </div>
        <div className="ap5-card" style={{ padding: 14 }}>
          <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)' }}>CPU &amp; Sıcaklık</div>
          <div style={{ fontSize: 20, fontWeight: 700, marginTop: 4 }}>%{res?.cpu_percent ?? 0} ({res?.cpu_cores_logical ?? 12} iş parçacığı)</div>
          <div style={{ fontSize: 11.5, color: 'var(--ap5-label-3)' }}>CPU Sıcaklığı: {res?.cpu_temp_c !== null && res?.cpu_temp_c !== undefined ? `${res.cpu_temp_c}°C` : 'Sensör okunamadı (N/A)'}</div>
        </div>
        <div className="ap5-card" style={{ padding: 14 }}>
          <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)' }}>Pagefile &amp; Orkestratör</div>
          <div style={{ fontSize: 20, fontWeight: 700, marginTop: 4 }}>{orch?.state || 'IDLE'}</div>
          <div style={{ fontSize: 11.5, color: 'var(--ap5-label-3)' }}>Pagefile: {res?.pagefile_used_gb ?? 0}/{res?.pagefile_total_gb ?? 0} GB</div>
        </div>
      </div>

      {/* Active AI Processes (Strictly distinguishes App-Owned vs External User Processes) */}
      <div className="ap5-card" style={{ padding: 16 }}>
        <div style={{ fontWeight: 600, fontSize: 13.5, marginBottom: 8, display: 'flex', alignItems: 'center', gap: 8 }}>
          <ShieldCheck size={15} /> Aktif AI İşlemleri (Yalnızca Uygulamaya Ait İşlemler Yönetilir)
        </div>
        {(res?.active_ai_processes || []).length === 0 ? (
          <div style={{ fontSize: 12.5, color: 'var(--ap5-label-2)' }}>Şu anda aktif AI işlemi algılanmadı.</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {(res?.active_ai_processes || []).map((p: any) => (
              <div key={p.pid} style={{ fontSize: 12, display: 'flex', justifyContent: 'space-between', padding: '6px 8px', borderRadius: 8, background: 'var(--ap5-surface-2)' }}>
                <span>PID {p.pid} · <strong>{p.name}</strong> ({p.owned_by_app ? 'Uygulama Kontrolünde' : 'Harici Kullanıcı İşlemi — Korunur'})</span>
                <span>{p.ram_mb} MB RAM</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
