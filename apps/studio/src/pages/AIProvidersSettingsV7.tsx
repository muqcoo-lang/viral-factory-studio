import {ComponentCenter} from '../components/ComponentCenter';
import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  Bot,
  Check,
  CheckCircle2,
  Cpu,
  HardDrive,
  Key,
  Play,
  RefreshCw,
  Send,
  Shield,
  Square,
  X,
} from 'lucide-react';
import { api } from '../lib/api';
import { ModelManagerV6Page } from './ModelManagerV6Page';
import { AppleSettingsPage } from './AppleWorkspaces';

type NotifyFn = (msg: string, tone?: 'ok' | 'error' | 'info') => void;

interface Props {
  showComponents?:boolean;
  themePref: 'system' | 'dark' | 'light';
  onThemePrefChange: (t: 'system' | 'dark' | 'light') => void;
  hardwareLive: any;
  onRefreshTelemetry: () => void;
  onOpenHardwareWizard: () => void;
  onOpenEditor: (ref: string) => void;
  initialQueueJobId: string | null;
  notify: NotifyFn;
}

export const AIProvidersSettingsV7: React.FC<Props> = ({
  themePref,
  onThemePrefChange,
  showComponents,
  hardwareLive,
  onRefreshTelemetry,
  onOpenHardwareWizard,
  onOpenEditor,
  initialQueueJobId,
  notify,
}) => {
  const [subTab, setSubTab] = useState<'providers' | 'components' | 'telegram' | 'models' | 'accounts' | 'channels' | 'system'>('providers');
  useEffect(()=>{if(showComponents)setSubTab('components')},[showComponents]);
  const [routerCfg, setRouterCfg] = useState<any>(null);
  const [keyInputs, setKeyInputs] = useState<Record<string, string>>({});
  const [secretInputs, setSecretInputs] = useState<Record<string, string>>({});
  const [testResults, setTestResults] = useState<Record<string, any>>({});

  // Telegram Bot State
  const [tgStatus, setTgStatus] = useState<any>(null);
  const [tgToken, setTgToken] = useState('');
  const [tgChatIds, setTgChatIds] = useState('');
  const [tgEnabled, setTgEnabled] = useState(false);
  const [tgAutoSend, setTgAutoSend] = useState(true);
  const [rejectDrafts, setRejectDrafts] = useState<Record<string, string>>({});
  const [cgMaxAutoRev, setCgMaxAutoRev] = useState<number>(1);
  const [cgJobCap, setCgJobCap] = useState<number>(2.0);
  const [cgSessionCap, setCgSessionCap] = useState<number>(10.0);
  const [scanDirInput, setScanDirInput] = useState('');
  const [rescanBusy, setRescanBusy] = useState(false);
  const [busy, setBusy] = useState(false);

  const loadProviders = useCallback(async () => {
    try {
      const cfg = await api.getV7Providers();
      setRouterCfg(cfg);
      if (cfg?.cost_guard) {
        setCgMaxAutoRev(Number(cfg.cost_guard.max_cloud_auto_revisions ?? 1));
        setCgJobCap(Number(cfg.cost_guard.job_budget_usd_cap ?? 2.0));
        setCgSessionCap(Number(cfg.cost_guard.session_budget_usd_cap ?? 10.0));
      }
    } catch {}
  }, []);

  const loadTelegram = useCallback(async () => {
    try {
      const st = await api.getV7TelegramStatus();
      setTgStatus(st);
      setTgChatIds((st.allowed_chat_ids || []).join(', '));
      setTgEnabled(Boolean(st.enabled));
      setTgAutoSend(Boolean(st.auto_send_on_complete ?? true));
    } catch {}
  }, []);

  useEffect(() => {
    void loadProviders();
    void loadTelegram();
  }, [loadProviders, loadTelegram]);

  const providersMap = routerCfg?.providers || {};

  const handleSelectSlot = async (slot: 'director' | 'video' | 'voice', providerId: string, model?: string) => {
    try {
      const res = await api.selectV7ProviderSlot({ slot, provider_id: providerId, model });
      setRouterCfg(res.config);
      notify(`${slot.toUpperCase()} slotu güncellendi: ${providerId}`, 'ok');
    } catch (err: any) {
      notify(err?.message || 'Slot güncellenemedi.', 'error');
    }
  };

  const handleSaveKey = async (providerId: string, clear = false) => {
    try {
      await api.saveV7ProviderKey({
        provider_id: providerId,
        api_key: clear ? undefined : (keyInputs[providerId] || '').trim() || undefined,
        secret_key: clear ? undefined : (secretInputs[providerId] || '').trim() || undefined,
        clear,
      });
      setKeyInputs((p) => ({ ...p, [providerId]: '' }));
      setSecretInputs((p) => ({ ...p, [providerId]: '' }));
      notify(clear ? `${providerId} anahtarı kasadan silindi.` : `${providerId} API anahtarı Windows DPAPI ile şifrelendi.`, 'ok');
      await loadProviders();
    } catch (err: any) {
      notify(err?.message || 'API anahtarı kaydedilemedi.', 'error');
    }
  };

  const handleTestProvider = async (providerId: string) => {
    setBusy(true);
    try {
      const res = await api.testV7Provider(providerId);
      setTestResults((p) => ({ ...p, [providerId]: res }));
      notify(res.message_tr || (res.ok ? 'Bağlantı başarılı' : 'Bağlantı başarısız'), res.ok ? 'ok' : 'error');
    } catch (err: any) {
      notify(err?.message || 'Test başarısız.', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleSaveCostGuard = async (patch: Record<string, any>) => {
    try {
      const res = await api.updateV7CostGuard(patch);
      setRouterCfg(res.config);
      notify('Maliyet Koruması güncellendi.', 'ok');
    } catch (err: any) {
      notify(err?.message || 'Güncellenemedi.', 'error');
    }
  };

  const handleRescanLocalModels = async () => {
    setRescanBusy(true);
    try {
      const res = await api.rescanV7Providers();
      if (res?.config) setRouterCfg(res.config);
      const count = (res?.installed_local_models?.models || []).length;
      notify(`Yerel AI taraması tamamlandı: ${count} kurulu model bulundu.`, 'ok');
    } catch (err: any) {
      notify(err?.message || 'Modeller taranamadı.', 'error');
    } finally {
      setRescanBusy(false);
    }
  };

  const handleAddScanDir = async () => {
    const clean = scanDirInput.trim();
    if (!clean) return;
    const existing: string[] = Array.isArray(routerCfg?.custom_model_scan_dirs) ? routerCfg.custom_model_scan_dirs : [];
    const next = Array.from(new Set([...existing, clean]));
    setRescanBusy(true);
    try {
      const res = await api.updateV7ScanDirs(next);
      if (res?.config) setRouterCfg(res.config);
      setScanDirInput('');
      notify(`Tarama klasörü eklendi: ${clean}`, 'ok');
    } catch (err: any) {
      notify(err?.message || 'Tarama klasörü eklenemedi.', 'error');
    } finally {
      setRescanBusy(false);
    }
  };

  const handleRemoveScanDir = async (dirToRemove: string) => {
    const existing: string[] = Array.isArray(routerCfg?.custom_model_scan_dirs) ? routerCfg.custom_model_scan_dirs : [];
    const next = existing.filter((d) => d !== dirToRemove);
    setRescanBusy(true);
    try {
      const res = await api.updateV7ScanDirs(next);
      if (res?.config) setRouterCfg(res.config);
      notify('Tarama klasörü kaldırıldı.', 'info');
    } catch (err: any) {
      notify(err?.message || 'Kaldırılamadı.', 'error');
    } finally {
      setRescanBusy(false);
    }
  };

  const handleSaveTelegram = async () => {
    setBusy(true);
    try {
      const res = await api.updateV7TelegramConfig({
        bot_token: tgToken.trim() || undefined,
        allowed_chat_ids: tgChatIds.split(/[,\s;]+/).filter(Boolean),
        enabled: tgEnabled,
        auto_send_on_complete: tgAutoSend,
      });
      setTgToken('');
      setTgStatus(res.status);
      notify('Telegram Onay Botu ayarları DPAPI ile kaydedildi.', 'ok');
    } catch (err: any) {
      notify(err?.message || 'Telegram ayarları kaydedilemedi.', 'error');
    } finally {
      setBusy(false);
    }
  };

  const renderSlotCard = (slot: 'director' | 'video' | 'voice', title: string, desc: string) => {
    const active = routerCfg?.slots?.[slot] || {};
    const options = Object.values(providersMap).filter((p: any) => p.slot === slot);
    const activeSpec: any = providersMap[active.provider];
    const tRes = testResults[active.provider];

    return (
      <div className="ap5-card" style={{ padding: 15, display: 'flex', flexDirection: 'column', gap: 10 }} data-testid={`slot-card-${slot}`}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
          <div>
            <div style={{ fontWeight: 700, fontSize: 13.5 }}>{title}</div>
            <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)' }}>{desc}</div>
          </div>
          <span style={{ fontSize: 10.5, padding: '3px 9px', borderRadius: 999, whiteSpace: 'nowrap', flex: 'none', background: activeSpec?.mode === 'cloud' ? 'rgba(255,159,10,.16)' : 'rgba(48,209,88,.16)', color: activeSpec?.mode === 'cloud' ? 'var(--ap5-orange)' : 'var(--ap5-green)', fontWeight: 650 }}>
            {activeSpec?.mode === 'cloud' ? 'Bulut BYOK' : 'Yerel · $0'}
          </span>
        </div>

        <select
          className="vf4-input"
          value={active.provider || ''}
          onChange={(e) => {
            const pid = e.target.value;
            void handleSelectSlot(slot, pid, providersMap[pid]?.default_model);
          }}
        >
          {options.map((p: any) => (
            <option key={p.id} value={p.id}>{p.name}</option>
          ))}
        </select>

        {activeSpec && (
          <select
            className="vf4-input"
            value={active.model || activeSpec.default_model}
            onChange={(e) => void handleSelectSlot(slot, active.provider, e.target.value)}
          >
            {(() => {
              const installedIds: string[] = Array.isArray(activeSpec.installed_models) ? activeSpec.installed_models : [];
              const detailById = new Map<string, any>(
                ((activeSpec.model_details || []) as any[]).map((d) => [String(d.id), d]),
              );
              const allModels = Array.from(new Set([...(activeSpec.models || []), ...(active.model ? [active.model] : [])]));
              const installedGroup = allModels.filter((m: string) => installedIds.includes(m));
              const otherGroup = allModels.filter((m: string) => !installedIds.includes(m));
              const fmtOpt = (m: string) => {
                const det = detailById.get(m);
                if (!det) return m;
                const sz = Number(det.size_gb || 0) > 0 ? ` · ${Number(det.size_gb).toFixed(1)} GB` : '';
                const warn = det.hardware_fit === 'heavy' ? ' · Ağır (Offload)' : det.hardware_fit === 'offload_needed' ? ' · Offload' : '';
                return `${m}${sz}${warn}`;
              };
              if (installedGroup.length === 0) {
                return allModels.map((m: string) => (
                  <option key={m} value={m}>{fmtOpt(m)}</option>
                ));
              }
              return (
                <>
                  <optgroup label="Bilgisayarınızda Kurulu (Hazır)">
                    {installedGroup.map((m: string) => (
                      <option key={m} value={m}>{fmtOpt(m)}</option>
                    ))}
                  </optgroup>
                  {otherGroup.length > 0 && (
                    <optgroup label="Önerilen / İndirilebilir">
                      {otherGroup.map((m: string) => (
                        <option key={m} value={m}>{fmtOpt(m)}</option>
                      ))}
                    </optgroup>
                  )}
                </>
              );
            })()}
          </select>
        )}

        {activeSpec?.requires_api_key && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, padding: 10, borderRadius: 8, background: 'var(--ap5-fill-2)' }}>
            <div style={{ fontSize: 11.5, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span><Key size={12} style={{ marginRight: 4 }} />DPAPI Kasası:</span>
              <strong>{activeSpec.has_key ? `Kayıtlı (${activeSpec.masked_key})` : 'Anahtar Yok'}</strong>
            </div>
            <input
              type="password"
              className="vf4-input"
              placeholder={`${activeSpec.name} API Key...`}
              value={keyInputs[active.provider] || ''}
              onChange={(e) => setKeyInputs((p) => ({ ...p, [active.provider]: e.target.value }))}
            />
            {activeSpec.supports_secret_key && (
              <input
                type="password"
                className="vf4-input"
                placeholder="Secret Key (Kling / Higgsfield)"
                value={secretInputs[active.provider] || ''}
                onChange={(e) => setSecretInputs((p) => ({ ...p, [active.provider]: e.target.value }))}
              />
            )}
            <div style={{ display: 'flex', gap: 6 }}>
              <button type="button" className="ap5-btn primary" style={{ height: 26, fontSize: 11.5 }} onClick={() => void handleSaveKey(active.provider, false)}>
                Şifrele &amp; Kaydet
              </button>
              {activeSpec.has_key && (
                <button type="button" className="ap5-btn danger" style={{ height: 26, fontSize: 11.5 }} onClick={() => void handleSaveKey(active.provider, true)}>
                  Temizle
                </button>
              )}
            </div>
          </div>
        )}

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, marginTop: 'auto', paddingTop: 2 }}>
          <span style={{ fontSize: 11.5, lineHeight: 1.35, color: tRes ? (tRes.ok ? 'var(--ap5-green)' : 'var(--ap5-red)') : 'var(--ap5-label-2)' }}>
            {tRes ? tRes.message_tr : activeSpec?.description_tr}
          </span>
          <button type="button" className="ap5-btn" style={{ height: 27, fontSize: 11.5, flex: 'none' }} disabled={busy} onClick={() => void handleTestProvider(active.provider)}>
            Bağlantıyı Test Et
          </button>
        </div>
      </div>
    );
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }} data-testid="page-ai-settings-v7">
      <div className="ap5-page-pad" style={{ paddingBottom: 0, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
        <div className="ap5-seg" style={{flexWrap:"wrap"}} role="tablist" aria-label="AI Motorları ve Ayar Sekmeleri">
          {(
            [
              ['providers', '3 Slotlu AI Router'], ['components', 'Kurulum Merkezi'],
              ['telegram', 'Telegram Onay Botu'],
              ['models', 'Model & Disk'],
              ['accounts', 'Sosyal Hesaplar'],
              ['channels', 'Kanallar'],
              ['system', 'Sistem'],
            ] as const
          ).map(([k, lbl]) => (
            <button key={k} type="button" data-testid={`settings-subtab-${k}`} className={`ap5-seg-btn ${subTab === k ? 'on' : ''}`} onClick={() => {setSubTab(k);if(showComponents && k!=='components')window.location.hash='#/ayarlar'}}>
              {lbl}
            </button>
          ))}
        </div>
        <button type="button" data-testid="btn-open-hw-wizard" className="ap5-btn primary" onClick={onOpenHardwareWizard}>
          <Cpu size={14} /> Donanım &amp; Kurulum Sihirbazı
        </button>
      </div>

      {subTab === 'components' && <div className="ap5-page-pad"><ComponentCenter/></div>}
      {subTab === 'providers' && (
        <div className="ap5-page-pad" style={{ paddingTop: 4, display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="ap5-card" style={{ padding: 12, fontSize: 12, color: 'var(--ap5-label-2)', display: 'flex', gap: 8, alignItems: 'center' }}>
            <AlertTriangle size={15} style={{ color: 'var(--ap5-orange)', flex: 'none' }} />
            <span>{routerCfg?.consumer_web_vs_api_notice_tr || 'ChatGPT Plus, Claude Pro, Gemini Advanced ve web abonelikleri API kredisi içermez; bulut için geliştirici API anahtarı gerekir.'}</span>
          </div>

          {(routerCfg?.slot_warnings || []).map((w: any, idx: number) => (
            <div
              key={idx}
              data-testid={`slot-warning-${w.slot || idx}`}
              style={{
                padding: '10px 12px',
                borderRadius: 10,
                background: w.severity === 'warning' ? 'rgba(255,159,10,0.14)' : 'rgba(10,132,255,0.12)',
                border: `0.5px solid ${w.severity === 'warning' ? 'var(--ap5-orange)' : 'var(--ap5-blue)'}`,
                fontSize: 12.2,
                display: 'flex',
                gap: 8,
                alignItems: 'center',
              }}
            >
              <AlertTriangle size={14} style={{ color: w.severity === 'warning' ? 'var(--ap5-orange)' : 'var(--ap5-blue)', flex: 'none' }} />
              <span>{w.message_tr}</span>
            </div>
          ))}

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: 14 }}>
            {renderSlotCard('director', 'Slot 1 · Yönetmen / Beyin / Senaryo', 'Lemonade, Ollama veya OpenAI / Gemini / Claude / OpenRouter')}
            {renderSlotCard('video', 'Slot 2 · Video Motoru (Slaytsız)', 'Yerel Wan 2.2 TI2V 5B veya Bulut Higgsfield / Kling / fal.ai')}
            {renderSlotCard('voice', 'Slot 3 · Seslendirme Motoru', 'Yerel VoxCPM2 48 kHz veya Bulut ElevenLabs / OpenAI TTS')}
          </div>

          {/* Uncapped Installed Local AI Models Discovery Panel */}
          <div className="ap5-card" style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 11 }} data-testid="installed-local-models-panel">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              <div>
                <div style={{ fontWeight: 700, fontSize: 14, display: 'flex', alignItems: 'center', gap: 8 }}>
                  <HardDrive size={15} color="var(--ap5-blue)" /> Bilgisayarınızda Kurulu Bulunan Modeller (Donanım Sınırı Olmadan)
                </div>
                <div style={{ fontSize: 11.8, color: 'var(--ap5-label-2)', marginTop: 2 }}>
                  Lemonade, Ollama, ComfyUI/Wan 2.2 ve yerel GGUF klasörlerinizdeki TÜM indirilen modeller VRAM sınırıyla gizlenmeden listelenir; bilgi rozetleri yalnızca bilgilendirme amaçlıdır.
                </div>
              </div>
              <button
                type="button"
                data-testid="btn-rescan-models"
                className="ap5-btn"
                disabled={rescanBusy}
                onClick={() => void handleRescanLocalModels()}
              >
                <RefreshCw size={13} /> {rescanBusy ? 'Taranıyor...' : 'Kurulu Modelleri Yeniden Tara'}
              </button>
            </div>

            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <input
                className="vf4-input"
                style={{ flex: 1, minWidth: 220 }}
                placeholder="Özel model klasörü ekle (örn: E:\MyModels veya D:\AI\GGUF)..."
                value={scanDirInput}
                onChange={(e) => setScanDirInput(e.target.value)}
              />
              <button type="button" className="ap5-btn" disabled={rescanBusy || !scanDirInput.trim()} onClick={() => void handleAddScanDir()}>
                Klasör Ekle &amp; Tara
              </button>
            </div>

            {(routerCfg?.custom_model_scan_dirs || []).length > 0 && (
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {(routerCfg.custom_model_scan_dirs || []).map((dir: string) => (
                  <span key={dir} style={{ fontSize: 11.5, padding: '3px 8px', borderRadius: 999, background: 'var(--ap5-fill-2)', border: '0.5px solid var(--ap5-sep)', display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                    {dir}
                    <button type="button" style={{ border: 0, background: 'transparent', color: 'inherit', cursor: 'pointer', padding: 0, lineHeight: 1 }} onClick={() => void handleRemoveScanDir(dir)} aria-label="Klasörü kaldır">×</button>
                  </span>
                ))}
              </div>
            )}

            {(routerCfg?.installed_local_models?.models || []).length === 0 ? (
              <div style={{ fontSize: 12.2, color: 'var(--ap5-label-2)' }}>
                Şu anda çalışan Lemonade / Ollama / ComfyUI veya taranan GGUF dizinlerinde kurulu model bulunamadı. Yukarıdan özel klasör ekleyebilirsiniz.
              </div>
            ) : (
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(290px, 1fr))', gap: 9 }}>
                {(routerCfg.installed_local_models.models || []).map((m: any, idx: number) => {
                  const targetSlot: 'director' | 'video' = m.slot === 'video' ? 'video' : 'director';
                  const activeForSlot = routerCfg?.slots?.[targetSlot];
                  const isActive = Boolean(m.selectable) && activeForSlot?.provider === m.provider_id && activeForSlot?.model === m.id;
                  const fitColor =
                    m.hardware_fit === 'ideal'
                      ? 'var(--ap5-green)'
                      : m.hardware_fit === 'offload_needed'
                      ? 'var(--ap5-orange)'
                      : 'var(--ap5-red)';
                  const fitBg =
                    m.hardware_fit === 'ideal'
                      ? 'rgba(48,209,88,0.14)'
                      : m.hardware_fit === 'offload_needed'
                      ? 'rgba(255,159,10,0.14)'
                      : 'rgba(255,69,58,0.14)';
                  return (
                    <div
                      key={`${m.provider_id}-${m.id}-${idx}`}
                      data-testid={`installed-model-card-${m.provider_id}-${m.id}`}
                      style={{
                        padding: 11,
                        borderRadius: 10,
                        border: isActive ? '1.5px solid var(--ap5-blue)' : '0.5px solid var(--ap5-sep)',
                        background: isActive ? 'var(--ap5-fill)' : 'var(--ap5-fill-2)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 6,
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 6 }}>
                        <strong style={{ fontSize: 12.8, wordBreak: 'break-word' }}>{m.name || m.id}</strong>
                        <span style={{ fontSize: 10.5, padding: '2px 7px', borderRadius: 999, background: fitBg, color: fitColor, fontWeight: 650, whiteSpace: 'nowrap' }}>
                          {Number(m.size_gb || 0) > 0 ? `${Number(m.size_gb).toFixed(1)} GB` : 'Kurulu'}
                        </span>
                      </div>
                      <div style={{ fontSize: 11.2, color: 'var(--ap5-label-2)' }}>
                        {m.provider_label || m.provider_id} · {m.slot === 'video' ? 'Video Slot' : m.slot === 'auxiliary' ? 'Yardımcı (Görsel/Ses/Upscale)' : 'Yönetmen Slot'}
                      </div>
                      <div style={{ fontSize: 11, color: fitColor }}>{m.hardware_note_tr}</div>
                      {m.selectable ? (
                        <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 'auto', paddingTop: 4 }}>
                          <button
                            type="button"
                            data-testid={`btn-pick-installed-${m.provider_id}-${m.id}`}
                            className={`ap5-btn ${isActive ? 'primary' : ''}`}
                            style={{ height: 25, fontSize: 11.2 }}
                            disabled={isActive}
                            onClick={() => void handleSelectSlot(targetSlot, m.provider_id, m.id)}
                          >
                            {isActive ? '✓ Aktif Seçili' : 'Bu Slotta Seç'}
                          </button>
                        </div>
                      ) : (
                        <div style={{ fontSize: 10.5, color: 'var(--ap5-label-2)', marginTop: 'auto', paddingTop: 2 }} title={m.path || ''}>
                          {m.provider_id === 'local_disk'
                            ? 'Ollama veya Lemonade üzerinden kaydederek slotta seçebilirsiniz.'
                            : m.path || 'Otomatik yardımcı model'}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Cost Guard Panel */}
          <div className="ap5-card" style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ fontWeight: 700, fontSize: 14, display: 'flex', alignItems: 'center', gap: 8 }}>
              <Shield size={16} color="var(--ap5-green)" /> Maliyet Koruması (Cost Guard)
            </div>
            <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>
              Sessiz ücretli bulut geçişi kalıcı olarak kilitli kapalıdır. Yerel motor başarısız olursa sistem asla haberiniz olmadan ücretli bulut API&apos;ye geçmez.
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(175px, 1fr))', gap: 10, alignItems: 'end' }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5 }}>
                <input
                  type="checkbox"
                  checked={Boolean(routerCfg?.cost_guard?.allow_paid_cloud)}
                  onChange={(e) => void handleSaveCostGuard({ allow_paid_cloud: e.target.checked })}
                />
                Seçili Bulut BYOK Çağrılarına İzin Ver
              </label>
              <div>
                <label className="vf4-label">Bulut Otomatik Revize Limiti (0–2)</label>
                <input
                  type="number"
                  min={0}
                  max={2}
                  className="vf4-input"
                  value={cgMaxAutoRev}
                  onChange={(e) => setCgMaxAutoRev(Math.max(0, Math.min(2, Number(e.target.value) || 0)))}
                />
              </div>
              <div>
                <label className="vf4-label">İş Başına Bütçe Sınırı (USD)</label>
                <input
                  type="number"
                  step="0.5"
                  min={0}
                  className="vf4-input"
                  value={cgJobCap}
                  onChange={(e) => setCgJobCap(Math.max(0, Number(e.target.value) || 0))}
                />
              </div>
              <div>
                <label className="vf4-label">Oturum Bütçe Sınırı (USD)</label>
                <input
                  type="number"
                  step="1"
                  min={0}
                  className="vf4-input"
                  value={cgSessionCap}
                  onChange={(e) => setCgSessionCap(Math.max(0, Number(e.target.value) || 0))}
                />
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <label className="vf4-label">Harcanan: ${(routerCfg?.spend_ledger?.session_spent_usd ?? 0).toFixed(2)} / ${(routerCfg?.cost_guard?.session_budget_usd_cap ?? 10).toFixed(2)}</label>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button
                    type="button"
                    className="ap5-btn primary"
                    onClick={() =>
                      void handleSaveCostGuard({
                        max_cloud_auto_revisions: cgMaxAutoRev,
                        job_budget_usd_cap: cgJobCap,
                        session_budget_usd_cap: cgSessionCap,
                      })
                    }
                  >
                    Limitleri Kaydet
                  </button>
                  <button
                    type="button"
                    className="ap5-btn"
                    onClick={async () => {
                      try {
                        await api.resetV7SpendLedger();
                        await loadProviders();
                        notify('Harcama sayacı sıfırlandı.', 'info');
                      } catch (err: any) {
                        notify(err?.message || 'Sayaç sıfırlanamadı.', 'error');
                      }
                    }}
                  >
                    Sıfırla
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {subTab === 'telegram' && (
        <div className="ap5-page-pad" data-testid="panel-telegram-bot-v7" style={{ paddingTop: 4, display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1.1fr)', gap: 16 }}>
          <div className="ap5-card" style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ fontWeight: 700, fontSize: 14.5, display: 'flex', alignItems: 'center', gap: 8 }}>
              <Bot size={16} color="var(--ap5-blue)" /> Telegram Long Polling Onay &amp; Revize Botu
            </div>
            <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>
              Açık port veya webhook gerekmez! Token DPAPI ile şifrelenir; yalnızca aşağıda izin verilen Chat ID&apos;lerden gelen Onayla / Reddet yanıtları kabul edilir. Önizleme ≤42 MB gönderilir, onayda orijinal yüksek kaliteli master paylaşılır.
            </div>
            <div>
              <label className="vf4-label">BotFather Token ({tgStatus?.has_token ? `Kayıtlı: ${tgStatus.masked_token}` : 'Kayıtlı Değil'})</label>
              <input type="password" className="vf4-input" placeholder="123456789:AAH..." value={tgToken} onChange={(e) => setTgToken(e.target.value)} />
            </div>
            <div>
              <label className="vf4-label">İzinli Chat ID&apos;ler (allowed_chat_ids, virgülle ayrılmış)</label>
              <input className="vf4-input" placeholder="Örn: 123456789" value={tgChatIds} onChange={(e) => setTgChatIds(e.target.value)} />
            </div>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5 }}>
              <input type="checkbox" checked={tgEnabled} onChange={(e) => setTgEnabled(e.target.checked)} />
              Telegram Long Polling Botunu Etkinleştir
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5 }}>
              <input type="checkbox" checked={tgAutoSend} onChange={(e) => setTgAutoSend(e.target.checked)} />
              Video QC&apos;den geçince otomatik Telegram onayına gönder
            </label>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button type="button" className="ap5-btn primary" disabled={busy} onClick={() => void handleSaveTelegram()}>
                Kaydet
              </button>
              <button
                type="button"
                className="ap5-btn"
                disabled={busy}
                onClick={async () => {
                  try {
                    const r = await api.testV7Telegram(true);
                    notify(r.message_tr, r.ok ? 'ok' : 'error');
                    await loadTelegram();
                  } catch (err: any) {
                    notify(err?.message || 'Telegram testi başarısız.', 'error');
                  }
                }}
              >
                <Send size={13} /> Test Ping Gönder
              </button>
              {tgStatus?.polling_running ? (
                <button
                  type="button"
                  className="ap5-btn danger"
                  onClick={async () => {
                    try {
                      await api.stopV7TelegramPolling();
                      await loadTelegram();
                      notify('Long Polling durduruldu.', 'info');
                    } catch (err: any) {
                      notify(err?.message || 'Durdurulamadı.', 'error');
                    }
                  }}
                >
                  <Square size={12} /> Polling Durdur
                </button>
              ) : (
                <button
                  type="button"
                  className="ap5-btn"
                  onClick={async () => {
                    try {
                      await api.startV7TelegramPolling();
                      await loadTelegram();
                      notify('Long Polling başlatıldı.', 'ok');
                    } catch (err: any) {
                      notify(err?.message || 'Başlatılamadı.', 'error');
                    }
                  }}
                >
                  <Play size={12} /> Polling Başlat
                </button>
              )}
            </div>
            <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)' }}>
              Durum: <strong>{tgStatus?.polling_running ? 'Dinliyor (Long Polling Aktif)' : 'Durgun'}</strong>
              {tgStatus?.bot_username ? ` · @${tgStatus.bot_username}` : ''}
              {tgStatus?.last_error ? ` · Hata: ${tgStatus.last_error}` : ''}
            </div>
          </div>

          <div className="ap5-card" style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <strong style={{ fontSize: 14 }}>Telegram Onay &amp; Revize Geçmişi ({(tgStatus?.approvals || []).length})</strong>
              <button type="button" className="ap5-icon-btn" onClick={() => void loadTelegram()} aria-label="Yenile"><RefreshCw size={14} /></button>
            </div>
            {(tgStatus?.approvals || []).length === 0 ? (
              <div style={{ fontSize: 12.2, color: 'var(--ap5-label-2)' }}>Henüz Telegram onayına gönderilmiş video yok.</div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 380, overflowY: 'auto' }}>
                {(tgStatus.approvals || []).map((a: any) => (
                  <div key={a.id} style={{ padding: 10, borderRadius: 10, border: '0.5px solid var(--ap5-sep)', fontSize: 12 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                      <strong>{a.title} (v{a.revision_number})</strong>
                      <span style={{ color: a.status === 'APPROVED' ? 'var(--ap5-green)' : 'var(--ap5-orange)', fontWeight: 650 }}>{a.status}</span>
                    </div>
                    <div style={{ fontSize: 11, color: 'var(--ap5-label-2)', marginTop: 2 }}>
                      QC: {a.qc_score}/100 · Master: {(Number(a.original_bytes || 0) / (1024 * 1024)).toFixed(1)} MB
                      {a.publish_outcome?.message_tr ? ` · ${a.publish_outcome.message_tr}` : ''}
                    </div>
                    {(a.status === 'PENDING_APPROVAL' || a.status === 'AWAITING_FEEDBACK') && (
                      <div style={{ display: 'flex', gap: 6, marginTop: 8, flexWrap: 'wrap' }}>
                        <button
                          type="button"
                          className="ap5-btn primary"
                          style={{ height: 26, fontSize: 11.5 }}
                          onClick={async () => {
                            try {
                              const r = await api.approveV7Telegram(a.id);
                              notify(r.publish_outcome?.message_tr || 'Onaylandı.', 'ok');
                              await loadTelegram();
                            } catch (err: any) {
                              notify(err?.message || 'Onay işlemi başarısız.', 'error');
                            }
                          }}
                        >
                          <Check size={12} /> Onayla &amp; Paylaş
                        </button>
                        <input
                          className="vf4-input"
                          style={{ flex: 1, height: 26, fontSize: 11.5 }}
                          placeholder="Red / revize nedeni..."
                          value={rejectDrafts[a.id] || ''}
                          onChange={(e) => setRejectDrafts((p) => ({ ...p, [a.id]: e.target.value }))}
                        />
                        <button
                          type="button"
                          className="ap5-btn danger"
                          style={{ height: 26, fontSize: 11.5 }}
                          onClick={async () => {
                            try {
                              const txt = (rejectDrafts[a.id] || '').trim() || 'Kurgu ve renk iyileştirilsin';
                              const r = await api.rejectV7Telegram(a.id, { feedback_text: txt });
                              notify(`Revize kuyruğa alındı (${r.revision?.layer}).`, 'info');
                              await loadTelegram();
                            } catch (err: any) {
                              notify(err?.message || 'Revize kuyruklanamadı.', 'error');
                            }
                          }}
                        >
                          <X size={12} /> Reddet &amp; Revize
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {subTab === 'models' && (
        <div className="ap5-page-pad" style={{ paddingTop: 4 }}>
          <ModelManagerV6Page notify={notify} />
        </div>
      )}

      {(subTab === 'accounts' || subTab === 'channels' || subTab === 'system') && (
        <AppleSettingsPage
          tab={subTab}
          themePref={themePref}
          onThemePrefChange={onThemePrefChange}
          hardwareLive={hardwareLive}
          onRefreshTelemetry={onRefreshTelemetry}
          onOpenWizard={onOpenHardwareWizard}
          onOpenEditor={onOpenEditor}
          initialQueueJobId={initialQueueJobId}
          notify={notify}
        />
      )}
    </div>
  );
};
