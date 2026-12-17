import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  CalendarClock,
  CheckCircle2,
  Cpu,
  Download,
  HardDrive,
  Link2,
  Mic,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Shield,
  ShieldAlert,
  Square,
  Trash2,
  Upload,
  Workflow,
  Wrench,
} from 'lucide-react';
import { api } from '../lib/api';
import { AccountsPage, AnalyticsPage, ExperimentsPage, PublishCalendarPage } from './PublishingAnalytics';
import { AgentsPage, AutomationPage } from './AutomationAgentsTrends';
import { ChannelsPage, ModelsPage, SystemSecurityPage } from './ChannelsModelsSystem';
import { VoxCPM2VoiceStudio } from './VoxCPM2VoiceStudio';

/* ==========================================================================
   PUBLISH & AUTOMATION HUB (`Yayın & Otomasyon` + 3 Emergency Stops)
   ========================================================================== */
export const PublishAutomationHub: React.FC<{
  initialSubTab?: string;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
  lockUnknownGlobal?: boolean;
  onStopsChanged?: () => void;
}> = ({ initialSubTab, notify, lockUnknownGlobal = false, onStopsChanged }) => {
  const [tab, setTab] = useState(initialSubTab || 'automation_center');
  const [voices, setVoices] = useState<any[]>([]);
  const [voice, setVoice] = useState('');
  const permitted = (p:any) => p.allow_in_automation === true && !p.revoked && !p.revoked_at &&
    p.consent_confirmed !== false && p.engine_name === 'voxcpm2' &&
    (!p.expires_at_utc || Date.parse(p.expires_at_utc) > Date.now());
  useEffect(() => {
    api.listVoiceClones().then(r => setVoices((r.profiles || []).filter(permitted)))
      .catch(() => notify('Otomasyon sesleri yüklenemedi.', 'error'));
  }, []);
  const [overview, setOverview] = useState<any>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [name, setName] = useState('Günlük Akşam Bilim & Hikâye Kuralı');
  const [mode, setMode] = useState('AUTO_CREATE_AND_SCHEDULE');
  const [scheduleType, setScheduleType] = useState('daily');
  const [timezoneIana, setTimezoneIana] = useState('Europe/Istanbul');
  const [timeStr, setTimeStr] = useState('19:30');
  const [quietStart, setQuietStart] = useState('23:30');
  const [quietEnd, setQuietEnd] = useState('07:30');
  const [maxPerDay, setMaxPerDay] = useState(2);
  const [missedPolicy, setMissedPolicy] = useState('skip');
  const [approvalRequired, setApprovalRequired] = useState(true);

  useEffect(() => {
    if (initialSubTab) setTab(initialSubTab);
  }, [initialSubTab]);

  const load = async () => {
    try {
      const data = await api.getAutomationOverview();
      setOverview(data);
      setLoadFailed(false);
    } catch (e: any) {
      setLoadFailed(true);
      notify(e.message || 'Otomasyon verileri yüklenemedi', 'error');
    }
  };

  useEffect(() => {
    load();
  }, []);

  const stops = overview?.emergency_stops || null;
  const lockUnknown = lockUnknownGlobal || loadFailed || !stops || stops.publish_lock_status === 'unknown';

  const toggleStop = async (field: 'publish_stopped' | 'automation_stopped' | 'production_stopped', nextVal: boolean) => {
    if (lockUnknown && field === 'publish_stopped' && nextVal === false) {
      notify('Kilit durumu doğrulanmadan yayın kilidi açılamaz.', 'error');
      return;
    }
    try {
      await api.setEmergencyStops({
        [field]: nextVal,
        reason: `${field} kullanıcı tarafından ${nextVal ? 'DURDURULDU' : 'AÇILDI'}`,
      });
      notify('Acil durdurma anahtarı güncellendi ve veritabanına işlendi.', 'ok');
      await load();
      onStopsChanged?.();
    } catch (e: any) {
      notify(e.message || 'Durum güncellenemedi', 'error');
    }
  };

  const handleCreateRule = async () => {
    try {
      if (voice) {
        const current = await api.listVoiceClones();
        if (!(current.profiles || []).some((p:any) => p.id === voice && permitted(p))) {
          throw new Error('Bu sesin otomasyon izni geçerli değil. Başka bir profil seçin.');
        }
      }
      await api.createAutomationRule({
        voice_profile_id: voice || null,
        name,
        mode,
        scheduler_backend: 'native',
        schedule_type: scheduleType,
        schedule_spec: scheduleType === 'interval_hours' ? { hours: 6 } : { time: timeStr },
        timezone_iana: timezoneIana,
        enabled: false,
        max_per_day: maxPerDay,
        missed_run_policy: missedPolicy,
        quiet_hours: { enabled: true, start: quietStart, end: quietEnd },
        approval_required: approvalRequired,
      });
      notify('Kalıcı otomasyon kuralı oluşturuldu (Güvenli durdurulmuş başlangıç).', 'ok');
      await load();
    } catch (e: any) {
      notify(e.message || 'Kural oluşturulamadı', 'error');
    }
  };

  const runAction = async (ruleId: string, action: any) => {
    try {
      const res = await api.automationRuleAction(ruleId, action);
      notify(
        action === 'dry-run'
          ? `Bellek içi simülasyon tamamlandı (DB yazımı: 0 · Sonraki: ${res.next_5_runs?.[0]?.local || '—'}).`
          : `Kural eylemi uygulandı: ${action}`,
        'ok',
      );
      await load();
    } catch (e: any) {
      notify(e.message || 'Kural eylemi başarısız', 'error');
    }
  };

  return (
    <div className="stack-md">
      <div className="cs3-subtabs">
        <button type="button" className={`cs3-subtab ${tab === 'automation_center' ? 'active' : ''}`} onClick={() => setTab('automation_center')}>
          <Workflow size={14} /> Otomasyon Merkezi (Yerel Zamanlayıcı)
        </button>
        <button type="button" className={`cs3-subtab ${tab === 'calendar' ? 'active' : ''}`} onClick={() => setTab('calendar')}>
          <CalendarClock size={14} /> Yayın Takvimi
        </button>
        <button type="button" className={`cs3-subtab ${tab === 'accounts' ? 'active' : ''}`} onClick={() => setTab('accounts')}>
          <Link2 size={14} /> Hesaplar & Platformlar
        </button>
        <button type="button" className={`cs3-subtab ${tab === 'n8n_byo' ? 'active' : ''}`} onClick={() => setTab('n8n_byo')}>
          n8n BYO (Kişisel Gelişmiş)
        </button>
      </div>

      {tab === 'automation_center' && (
        <div className="stack-lg">
          {/* 3 SEPARATE EMERGENCY STOPS */}
          <div className="panel stack-sm">
            <div className="row-between">
              <strong style={{ fontSize: 15 }}><ShieldAlert size={15} /> 3 Bağımsız Acil Durdurma Anahtarı</strong>
              <span className="muted" style={{ fontSize: 12 }}>PostgreSQL üzerinde kalıcıdır; yeniden başlatmada korunur.</span>
            </div>
            <div className="cs3-stop-grid">
              <div className={`cs3-stop-card ${lockUnknown || stops?.publish_stopped ? 'stopped' : ''}`}>
                <div>
                  <strong>1. Tüm Yayınları Durdur</strong>
                  <div className="muted" style={{ fontSize: 12 }}>
                    {lockUnknown
                      ? 'DURUM BİLİNMİYOR — Yayın güvenlik gereği engelli'
                      : stops.publish_stopped
                        ? 'KİLİTLİ: Bekleyen yayınlar taslağa çekilir; yola çıkmış istekler geri alınmış gösterilmez.'
                        : 'AÇIK: Yalnız 3 kapıdan geçen onaylı yayınlar gönderilir.'}
                  </div>
                </div>
                <button
                  type="button"
                  className={`btn btn-sm ${stops?.publish_stopped ? 'btn-primary' : 'btn-danger'}`}
                  disabled={lockUnknown}
                  onClick={() => toggleStop('publish_stopped', !stops?.publish_stopped)}
                >
                  {lockUnknown ? 'Doğrulanamadı' : stops?.publish_stopped ? 'Kilidi Aç' : 'Hemen Durdur'}
                </button>
              </div>
              <div className={`cs3-stop-card ${stops?.automation_stopped ? 'stopped' : ''}`}>
                <div>
                  <strong>2. Planı Pasifleştir</strong>
                  <div className="muted" style={{ fontSize: 12 }}>
                    {stops?.automation_stopped
                      ? 'PASİF: Yeni zamanlı tetik üretilmez; mevcut taslaklar ve çalışan işler korunur.'
                      : 'AKTİF: Kurallar yerel saat diliminde tetiklenir.'}
                  </div>
                </div>
                <button
                  type="button"
                  className={`btn btn-sm ${stops?.automation_stopped ? 'btn-primary' : 'btn-danger'}`}
                  disabled={lockUnknown}
                  onClick={() => toggleStop('automation_stopped', !stops?.automation_stopped)}
                >
                  {stops?.automation_stopped ? 'Planı Aç' : 'Planı Pasifleştir'}
                </button>
              </div>
              <div className={`cs3-stop-card ${stops?.production_stopped ? 'stopped' : ''}`}>
                <div>
                  <strong>3. Üretimi Duraklat</strong>
                  <div className="muted" style={{ fontSize: 12 }}>
                    {stops?.production_stopped
                      ? 'DURAKLATILDI: Yeni render alınmaz; çalışan render kontrol noktasında güvenle biter.'
                      : 'HAZIR: GPU / 3B üretim kuyruğu açık.'}
                  </div>
                </div>
                <button
                  type="button"
                  className={`btn btn-sm ${stops?.production_stopped ? 'btn-primary' : 'btn-danger'}`}
                  disabled={lockUnknown}
                  onClick={() => toggleStop('production_stopped', !stops?.production_stopped)}
                >
                  {stops?.production_stopped ? 'Üretimi Aç' : 'Üretimi Duraklat'}
                </button>
              </div>
            </div>
          </div>

          {/* RULE WIZARD */}
          <div className="panel stack-md">
            <strong style={{ fontSize: 15 }}><Plus size={15} /> Yeni Periyodik Otomasyon Kuralı (n8n Gerektirmez)</strong>
            <div className="grid-4">
              <div>
                <label>Kural Adı</label>
                <input type="text" value={name} onChange={(e) => setName(e.target.value)} />
              </div>
              <div>
                <label>Otomasyon Modu (5 Mod)</label>
                <select value={mode} onChange={(e) => setMode(e.target.value)}>
                  <option value="MANUAL">MANUAL (Yalnız El ile)</option>
                  <option value="AUTO_CREATE">AUTO_CREATE (Otomatik Taslak Üret)</option>
                  <option value="AUTO_CREATE_AND_SCHEDULE">AUTO_CREATE_AND_SCHEDULE (Üret & Takvimle)</option>
                  <option value="AUTO_CREATE_AND_PUBLISH">AUTO_CREATE_AND_PUBLISH (Üret & Yayınla)</option>
                  <option value="SCHEDULE_EXISTING">SCHEDULE_EXISTING (Kütüphaneden Yayınla)</option>
                </select>
              </div>
              <div>
                <label>Periyot</label>
                <select value={scheduleType} onChange={(e) => setScheduleType(e.target.value)}>
                  <option value="daily">Günlük (Europe/Istanbul)</option>
                  <option value="weekly">Haftalık (Pzt/Çar/Cum)</option>
                  <option value="interval_hours">Her 6 Saatte Bir</option>
                  <option value="monthly">Aylık</option>
                  <option value="cron">Özel Cron</option>
                </select>
              </div>
              <div>
                <label>Saat / Günlük Limit</label>
                <div className="row" style={{ flexWrap: 'nowrap' }}>
                  <input type="text" value={timeStr} onChange={(e) => setTimeStr(e.target.value)} style={{ width: '55%' }} />
                  <input type="number" min={1} max={10} value={maxPerDay} onChange={(e) => setMaxPerDay(Number(e.target.value))} style={{ width: '45%' }} />
                </div>
              </div>
            </div>
            <label>Otomatik videoların anlatıcısı
              <select value={voice} onChange={e => setVoice(e.target.value)}>
                <option value="">Kuralın varsayılan sesi</option>
                {voices.map(p => <option key={p.id} value={p.id}>{p.display_name}</option>)}
              </select>
              <small>Yalnızca otomatik kullanım izni olan VoxCPM2 profilleri listelenir.</small>
            </label><div className="row-between">
              <label className="row" style={{ cursor: 'pointer', margin: 0 }}>
                <input type="checkbox" checked={approvalRequired} onChange={(e) => setApprovalRequired(e.target.checked)} style={{ width: 'auto' }} />
                <span>Yayın öncesi insan onayı iste (Sessiz saatler: 23:30–07:30)</span>
              </label>
              <button type="button" className="btn btn-primary btn-sm" onClick={handleCreateRule}>
                <Plus size={14} /> Kuralı Kaydet
              </button>
            </div>
          </div>

          {/* RULES TABLE */}
          <div className="panel stack-sm">
            <div className="row-between">
              <strong style={{ fontSize: 15 }}>Aktif & Kayıtlı Otomasyon Kuralları</strong>
              <button type="button" className="btn btn-sm btn-ghost" onClick={load}><RefreshCw size={13} /> Yenile</button>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Kural</th>
                    <th>Mod</th>
                    <th>Durum</th>
                    <th>Sonraki 5 Çalışma (Yerel Saat · UTC Kayıtlı)</th>
                    <th>Kontroller</th>
                  </tr>
                </thead>
                <tbody>
                  {(overview?.rules || []).length === 0 ? (
                    <tr><td colSpan={5} className="muted">Henüz otomasyon kuralı oluşturulmadı. Yukarıdan ilk kuralı ekleyin.</td></tr>
                  ) : (
                    (overview?.rules || []).map((r: any) => (
                      <tr key={r.id}>
                        <td><strong>{r.name}</strong><div className="muted mono" style={{ fontSize: 11 }}>{r.schedule_type} · {r.timezone_iana} · limit {r.max_per_day}/gün</div></td>
                        <td><span className="badge badge-info">{r.mode}</span></td>
                        <td>
                          <span className={`badge ${r.enabled && !r.paused ? 'badge-ok' : r.paused ? 'badge-warn' : ''}`}>
                            {r.enabled && !r.paused ? 'AKTİF' : r.paused ? 'DURAKLATILDI' : 'DURDURULDU'}
                          </span>
                        </td>
                        <td className="mono" style={{ fontSize: 11.5 }}>
                          {(r.next_5_runs || []).length > 0 ? (
                            <details>
                              <summary>{r.next_5_runs[0].local}</summary>
                              <ol style={{ margin: '4px 0 0 16px', padding: 0 }}>
                                {r.next_5_runs.map((nr: any, i: number) => (
                                  <li key={i}>{nr.local} <span className="muted">({nr.utc.slice(0, 16)}Z)</span></li>
                                ))}
                              </ol>
                            </details>
                          ) : (
                            r.next_run_utc ? r.next_run_utc.slice(0, 16).replace('T', ' ') : '—'
                          )}
                        </td>
                        <td>
                          <div className="row" style={{ gap: 5 }}>
                            {(!r.enabled || r.paused) ? (
                              <button type="button" className="btn btn-sm btn-primary" onClick={() => runAction(r.id, r.paused ? 'resume' : 'start')}>
                                <Play size={12} /> {r.paused ? 'Devam' : 'Başlat'}
                              </button>
                            ) : (
                              <button type="button" className="btn btn-sm" onClick={() => runAction(r.id, 'pause')}>
                                <Pause size={12} /> Duraklat
                              </button>
                            )}
                            <button type="button" className="btn btn-sm" onClick={() => runAction(r.id, 'stop')} title="Durdur">
                              <Square size={12} />
                            </button>
                            <button type="button" className="btn btn-sm" onClick={() => runAction(r.id, 'dry-run')}>Test</button>
                            <button type="button" className="btn btn-sm btn-danger" onClick={() => runAction(r.id, 'delete')} title="Sil">
                              <Trash2 size={12} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {tab === 'calendar' && <PublishCalendarPage notify={notify} />}
      {tab === 'accounts' && <AccountsPage notify={notify} />}
      {tab === 'n8n_byo' && <AutomationPage notify={notify} />}
    </div>
  );
};

/* ==========================================================================
   VOICE CLONING & DIRECTOR 3.0 STUDIO PANEL (`Sesimi Klonla` + Mic + Director)
   ========================================================================== */
export const VoiceCloningStudio3Panel: React.FC<{
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ notify }) => <VoxCPM2VoiceStudio notify={notify} />;

/* ==========================================================================
   SYSTEM CENTER PANEL (READ-ONLY SCANNER + SAFE REPAIR + REDACTED DIAG ZIP)
   ========================================================================== */
export const SystemCenterPanel: React.FC<{
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ notify }) => {
  const [scan, setScan] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [confirmComp, setConfirmComp] = useState<any>(null);
  const [diagUrl, setDiagUrl] = useState('');

  const runScan = async () => {
    setLoading(true);
    try {
      setScan(await api.scanSystemCenter());
    } catch (e: any) {
      notify(e.message || 'Sistem taraması başarısız', 'error');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    runScan();
  }, []);

  const handleConfirmAction = async (compKey: string, action: 'verify' | 'repair' | 'cleanup_cache') => {
    try {
      const res = await api.runSystemCenterAction({ component_key: compKey, action, user_confirmed: true });
      notify(res.smoke_test_passed ? `${compKey} doğrulandı (Smoke Test GEÇTİ).` : `İşlem tamamlandı: ${res.status}`, 'ok');
      setConfirmComp(null);
      await runScan();
    } catch (e: any) {
      notify(e.message || 'İşlem başarısız', 'error');
    }
  };

  const handleDiagZip = async () => {
    try {
      const res = await api.createDiagnosticsZip();
      setDiagUrl(res.download_url);
      notify(`Gizlilik temizli tanılama paketi hazır (${(res.size_bytes / 1024).toFixed(1)} KB).`, 'ok');
    } catch (e: any) {
      notify(e.message || 'Tanılama paketi oluşturulamadı', 'error');
    }
  };

  const hw = scan?.hardware;

  return (
    <div className="stack-lg">
      <div className="page-header">
        <div>
          <h2 className="page-title">Sistem Merkezi — Donanım & Bağımlılık Denetimi</h2>
          <p className="page-sub">
            Tarama %100 salt okunurdur; kullanıcı onayı olmadan hiçbir indirme veya sistem değişikliği yapılmaz.
          </p>
        </div>
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={handleDiagZip}>
            <Download size={13} /> Tanılama Paketi (Gizlilik Temizli ZIP)
          </button>
          {diagUrl && (
            <a className="btn btn-sm btn-primary" href={diagUrl} download>ZIP İndir</a>
          )}
          <button type="button" className="btn btn-sm btn-primary" disabled={loading} onClick={runScan}>
            <RefreshCw size={13} /> {loading ? 'Taranıyor...' : 'Yeniden Tara'}
          </button>
        </div>
      </div>

      {hw && (
        <div className="grid-4">
          <div className="kpi-card">
            <div className="kpi-label"><Cpu size={12} /> GPU / VRAM</div>
            <div className="kpi-value" style={{ fontSize: 16 }}>{hw.gpu?.present ? hw.gpu.name : 'CPU Modu'}</div>
            <div className="kpi-sub mono">{hw.gpu?.present ? `${hw.gpu.vram_used_mb}/${hw.gpu.vram_total_mb} MiB · ${hw.gpu.temperature_c}°C` : 'Harici GPU yok'}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">İşlemci & RAM</div>
            <div className="kpi-value" style={{ fontSize: 18 }}>{hw.ram_total_gb} GB RAM</div>
            <div className="kpi-sub mono">{hw.cpu_cores_physical}C/{hw.cpu_cores_logical}T · {hw.ram_available_gb} GB boş</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label"><HardDrive size={12} /> Disk Boş Alan</div>
            <div className="kpi-value" style={{ fontSize: 18 }}>{hw.disk_free_gb} GB</div>
            <div className="kpi-sub mono">Toplam {hw.disk_total_gb} GB</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Önerilen Profil</div>
            <div className="kpi-value" style={{ fontSize: 15, color: 'var(--success)' }}>{hw.recommended_profile}</div>
            <div className="kpi-sub">WebView2: {hw.webview2_ready ? 'Hazır' : 'Eksik'} · Mikrofon: {hw.audio_devices?.detected ? 'Algılandı' : 'Yok'}</div>
          </div>
        </div>
      )}

      <div className="panel stack-sm">
        <strong style={{ fontSize: 15 }}>Bağımlılık Manifesti & Lisans Durumu ({scan?.components?.length || 0} Bileşen)</strong>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Bileşen</th>
                <th>Durum</th>
                <th>Sürüm</th>
                <th>Ticari Lisans</th>
                <th>İşlem</th>
              </tr>
            </thead>
            <tbody>
              {(scan?.components || []).map((c: any) => (
                <tr key={c.component_key}>
                  <td>
                    <strong>{c.display_name}</strong>
                    <div className="muted" style={{ fontSize: 11.5 }}>{c.required ? 'Zorunlu' : 'Opsiyonel'} · {c.remediation_tr}</div>
                  </td>
                  <td>
                    <span className={`badge ${c.status === 'ready' ? 'badge-ok' : c.status === 'optional_offline' ? 'badge-info' : 'badge-warn'}`}>
                      {c.status === 'ready' ? <CheckCircle2 size={11} /> : <AlertTriangle size={11} />} {c.status.toUpperCase()}
                    </span>
                  </td>
                  <td className="mono" style={{ fontSize: 12 }}>{c.detected_version || '—'}</td>
                  <td style={{ fontSize: 12 }}>{c.license_name}</td>
                  <td>
                    <button type="button" className="btn btn-sm" onClick={() => setConfirmComp(c)}>
                      <Wrench size={12} /> Doğrula / Onar
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {confirmComp && (
        <div className="cs3-backdrop" onClick={() => setConfirmComp(null)}>
          <div className="cs3-modal stack-md" onClick={(e) => e.stopPropagation()}>
            <h3 className="panel-title">Kullanıcı Onayı Gerekiyor</h3>
            <p style={{ margin: 0 }}>
              <strong>{confirmComp.display_name}</strong> bileşeni için manifest tabanlı doğrulama / onarım çalıştırılacak.
              Lisans: <strong>{confirmComp.license_name}</strong>.
            </p>
            <div className="row">
              <button type="button" className="btn btn-primary btn-sm" onClick={() => handleConfirmAction(confirmComp.component_key, 'verify')}>
                Onaylıyorum — Smoke Test Çalıştır
              </button>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => setConfirmComp(null)}>Vazgeç</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

/* ==========================================================================
   SETTINGS HUB (`Ayarlar` hosting ALL Specialist Studios & System Tools)
   ========================================================================== */
export const UnifiedSettingsHub: React.FC<{
  initialSubTab?: string;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ initialSubTab, notify }) => {
  const [sub, setSub] = useState(initialSubTab || 'voice');
  const [lic, setLic] = useState<any>(null);

  useEffect(() => {
    if (initialSubTab) setSub(initialSubTab);
  }, [initialSubTab]);

  useEffect(() => {
    if (sub === 'licenses') {
      api.getLicensesSummary().then(setLic).catch(() => {});
    }
  }, [sub]);

  const items = [
    { id: 'voice', label: 'Ses Stüdyosu & Sesimi Klonla' },
    { id: 'system_center', label: 'Sistem Merkezi (Donanım & Onarım)' },
    { id: 'channels', label: 'Kanallar & Marka Kiti' },
    { id: 'models', label: 'Yerel Modeller & Lemonade' },
    { id: 'agents', label: 'Ajanlar & Promptlar' },
    { id: 'analytics', label: 'Analitik & Raporlar' },
    { id: 'experiments', label: 'A/B Deneyler' },
    { id: 'security', label: 'Güvenlik, Yedek & Denetim' },
    { id: 'licenses', label: 'Ticari Lisanslar & SBOM' },
  ];

  return (
    <div className="cs3-settings-layout">
      <nav className="cs3-settings-nav" aria-label="Ayarlar Alt Menü">
        {items.map((it) => (
          <button
            key={it.id}
            type="button"
            className={`cs3-settings-item ${sub === it.id ? 'active' : ''}`}
            onClick={() => setSub(it.id)}
          >
            {it.label}
          </button>
        ))}
      </nav>

      <div className="stack-md">
        {sub === 'voice' && <VoiceCloningStudio3Panel notify={notify} />}
        {sub === 'system_center' && <SystemCenterPanel notify={notify} />}
        {sub === 'channels' && <ChannelsPage notify={notify} />}
        {sub === 'models' && <ModelsPage notify={notify} />}
        {sub === 'agents' && <AgentsPage notify={notify} />}
        {sub === 'analytics' && <AnalyticsPage notify={notify} />}
        {sub === 'experiments' && <ExperimentsPage notify={notify} />}
        {sub === 'security' && <SystemSecurityPage notify={notify} />}
        {sub === 'licenses' && (
          <div className="panel stack-md">
            <div className="row-between">
              <h2 className="panel-title"><Shield size={16} /> Ticari Dağıtım Lisans & SBOM Şeffaflığı</h2>
              <span className="badge badge-ok">Ticari Dağıtıma Uygun (n8n Paket Dışı)</span>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Bileşen</th><th>Lisans</th><th>Ticari EXE İçinde</th></tr>
                </thead>
                <tbody>
                  {(lic?.core_licenses || []).map((row: any, i: number) => (
                    <tr key={i}>
                      <td><strong>{row.component}</strong></td>
                      <td>{row.license}</td>
                      <td><span className={`badge ${row.commercial ? 'badge-ok' : 'badge-warn'}`}>{row.commercial ? 'EVET' : 'HARİÇ (BYO)'}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
