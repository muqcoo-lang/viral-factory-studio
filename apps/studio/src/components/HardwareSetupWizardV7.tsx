import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Cpu,
  HardDrive,
  Key,
  Play,
  RefreshCw,
  Shield,
  Sparkles,
  X,
} from 'lucide-react';
import { api } from '../lib/api';

interface Props {
  open: boolean;
  onOpenComponents?: () => void;
  onClose: () => void;
  onCompleted: () => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}

export const HardwareSetupWizardV7: React.FC<Props> = ({ open, onClose, onCompleted, notify, onOpenComponents }) => {
  const [step, setStep] = useState<0 | 1 | 2>(0);
  const [analysis, setAnalysis] = useState<any>(null);
  const [routerCfg, setRouterCfg] = useState<any>(null);
  const [loading, setLoading] = useState(false);

  // User selections
  const [selectedDrive, setSelectedDrive] = useState('');
  const [dirProvider, setDirProvider] = useState('ollama');
  const [dirModel, setDirModel] = useState('qwen3:8b');
  const [vidProvider, setVidProvider] = useState('wan22_local');
  const [vidModel, setVidModel] = useState('wan22_ti2v_5b_q5');
  const [voiceProvider, setVoiceProvider] = useState('voxcpm2_local');
  const [voiceModel, setVoiceModel] = useState('VoxCPM2-48kHz');

  // Optional BYOK keys entered directly during wizard
  const [keyDrafts, setKeyDrafts] = useState<Record<string, string>>({});
  const [secretDrafts, setSecretDrafts] = useState<Record<string, string>>({});
  const [installLocalLlm, setInstallLocalLlm] = useState(true);
  const [pullLocalModel, setPullLocalModel] = useState(true);
  const [downloadMissingWan, setDownloadMissingWan] = useState(false);

  // Running task state
  const [setupTask, setSetupTask] = useState<any>(null);
  const [busy, setBusy] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [ana, prov] = await Promise.all([api.analyzeV7Hardware(), api.getV7Providers()]);
      setAnalysis(ana);
      setRouterCfg(prov);
      const rec = ana?.recommendation;
      if (rec) {
        setDirProvider(rec.recommended_director?.provider || 'ollama');
        setDirModel(rec.recommended_director?.model || 'qwen3:8b');
        setVidProvider(rec.recommended_video?.provider || 'wan22_local');
        setVidModel(rec.recommended_video?.model || 'wan22_ti2v_5b_q5');
        setVoiceProvider(rec.recommended_voice?.provider || 'voxcpm2_local');
        setVoiceModel(rec.recommended_voice?.model || 'VoxCPM2-48kHz');
      }
      const recDrive = (ana?.drives || []).find((d: any) => d.recommended) || (ana?.drives || [])[0];
      if (recDrive) setSelectedDrive(recDrive.suggested_ai_root || recDrive.drive);
    } catch (err: any) {
      notify(err?.message || 'Donanım analizi alınamadı.', 'error');
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    if (open) {
      setStep(0);
      setSetupTask(null);
      void loadData();
    }
  }, [open, loadData]);

  // Poll setup task while running
  useEffect(() => {
    if (!setupTask?.task_id || setupTask.status !== 'running') return;
    const id = window.setInterval(async () => {
      try {
        const t = await api.getV7SetupTask(setupTask.task_id);
        setSetupTask(t);
        if (t.status === 'completed') {
          notify('Donanım ve 3 slotlu AI kurulumu tamamlandı!', 'ok');
          onCompleted();
        } else if (t.status === 'failed') {
          notify(t.error || 'Kurulum sırasında hata oluştu.', 'error');
        }
      } catch {}
    }, 1500);
    return () => window.clearInterval(id);
  }, [setupTask?.task_id, setupTask?.status, notify, onCompleted]);

  if (!open) return null;

  const providersMap = routerCfg?.providers || {};
  const dirOptions = Object.values(providersMap).filter((p: any) => p.slot === 'director');
  const vidOptions = Object.values(providersMap).filter((p: any) => p.slot === 'video');
  const voiceOptions = Object.values(providersMap).filter((p: any) => p.slot === 'voice');
  const rec = analysis?.recommendation;
  const hw = analysis?.hardware;

  const selectedCloudProviders = [dirProvider, vidProvider, voiceProvider].filter(
    (pid) => providersMap[pid]?.mode === 'cloud',
  );

  const handleSaveCloudKeysAndRun = async (runAutoInstall: boolean) => {
    setBusy(true);
    try {
      for (const pid of selectedCloudProviders) {
        const k = (keyDrafts[pid] || '').trim();
        const s = (secretDrafts[pid] || '').trim();
        if (k || s) {
          await api.saveV7ProviderKey({ provider_id: pid, api_key: k || undefined, secret_key: s || undefined });
        }
      }
      if (runAutoInstall) {
        const res = await api.runV7SetupWizard({
          drive_or_path: selectedDrive || null,
          director_provider: dirProvider,
          director_model: dirModel,
          video_provider: vidProvider,
          video_model: vidModel,
          voice_provider: voiceProvider,
          voice_model: voiceModel,
          install_local_llm: dirProvider === 'ollama' && installLocalLlm,
          pull_local_llm_model: dirProvider === 'ollama' && pullLocalModel,
          download_missing_wan22: vidProvider === 'wan22_local' && downloadMissingWan,
        });
        setSetupTask(res.task);
        setStep(2);
      } else {
        await api.selectV7ProviderSlot({ slot: 'director', provider_id: dirProvider, model: dirModel });
        await api.selectV7ProviderSlot({ slot: 'video', provider_id: vidProvider, model: vidModel });
        await api.selectV7ProviderSlot({ slot: 'voice', provider_id: voiceProvider, model: voiceModel });
        await api.completeV7Onboarding(true);
        notify('3 slotlu AI yapılandırması kaydedildi.', 'ok');
        onCompleted();
        onClose();
      }
    } catch (err: any) {
      notify(err?.message || 'Kurulum başlatılamadı.', 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ap5-modal-backdrop" role="dialog" aria-modal="true" aria-label="Viral Factory v7.0 İlk Kurulum ve Donanım Sihirbazı" data-testid="v7-setup-wizard">
      <div className="ap5-modal" style={{ width: 'min(820px, 94vw)', maxHeight: '90vh', overflowY: 'auto' }} onClick={(e) => e.stopPropagation()}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 14 }}>
          <div>
            <div style={{ fontSize: 16.5, fontWeight: 700 }}>Viral Factory AI Studio 7.0 — Donanım &amp; AI Kurulum Sihirbazı</div>
            <div style={{ fontSize: 12.5, color: 'var(--ap5-label-2)', marginTop: 3 }}>
              Adım {step + 1} / 3 · Her bilgisayara özel otomatik Yerel veya Bulut AI eşleştirmesi
            </div>
          </div>
          <button type="button" className="ap5-icon-btn" onClick={onClose} aria-label="Kapat">
            <X size={16} />
          </button>
        </div>

        {step === 0 && onOpenComponents && <button type="button" className="ap5-btn" style={{marginBottom:12}} onClick={onOpenComponents}><HardDrive size={15}/> Kurulum Merkezi · FFmpeg, Blender ve modeller</button>}
        <div style={{ padding: '10px 12px', borderRadius: 10, background: 'var(--ap5-fill-2)', border: '0.5px solid var(--ap5-sep)', fontSize: 12, color: 'var(--ap5-label-2)', marginBottom: 14, display: 'flex', gap: 8, alignItems: 'flex-start' }}>
          <AlertTriangle size={15} style={{ color: 'var(--ap5-orange)', flex: 'none', marginTop: 1 }} />
          <span>{analysis?.consumer_web_vs_api_notice_tr || 'ChatGPT Plus, Claude Pro, Gemini Advanced veya Kling web abonelikleri API kredisi içermez; bulut için ilgili geliştirici API anahtarı gerekir.'}</span>
        </div>

        {loading && !analysis ? (
          <div style={{ padding: 28, textAlign: 'center', color: 'var(--ap5-label-2)' }}>Donanım ve yerel AI motorları taranıyor...</div>
        ) : null}

        {step === 0 && analysis && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))', gap: 10 }}>
              <div className="ap5-card" style={{ padding: 12 }}>
                <div style={{ fontSize: 11, color: 'var(--ap5-label-2)', display: 'flex', alignItems: 'center', gap: 6 }}><Cpu size={13} /> GPU &amp; Bellek</div>
                <div style={{ fontWeight: 650, fontSize: 13.5, marginTop: 4 }}>{hw?.gpu?.name || 'Harici CUDA GPU Yok'}</div>
                <div style={{ fontSize: 12, color: 'var(--ap5-label-2)', marginTop: 2 }}>
                  VRAM: {hw?.gpu?.vram_total_mb ? `${Math.round(hw.gpu.vram_total_mb / 1024)} GB` : '—'} · RAM: {hw?.ram_total_gb} GB · {hw?.cpu_cores_logical} çekirdek
                </div>
              </div>
              <div className="ap5-card" style={{ padding: 12 }}>
                <div style={{ fontSize: 11, color: 'var(--ap5-label-2)', display: 'flex', alignItems: 'center', gap: 6 }}><Sparkles size={13} /> Önerilen Donanım Sınıfı</div>
                <div style={{ fontWeight: 650, fontSize: 13.5, marginTop: 4, color: 'var(--ap5-blue)' }}>{rec?.tier_label_tr}</div>
                <div style={{ fontSize: 12, color: 'var(--ap5-label-2)', marginTop: 2 }}>
                  Yerel Wan 2.2: {rec?.can_run_local_wan22 ? 'Uygun' : 'Bulut Video Önerilir'}
                </div>
              </div>
              <div className="ap5-card" style={{ padding: 12 }}>
                <div style={{ fontSize: 11, color: 'var(--ap5-label-2)', display: 'flex', alignItems: 'center', gap: 6 }}><HardDrive size={13} /> Algılanan Yerel Motorlar</div>
                <div style={{ fontSize: 12, marginTop: 4, display: 'flex', flexDirection: 'column', gap: 2 }}>
                  <span>Ollama: {analysis.local_engines?.ollama?.running ? 'Çalışıyor' : analysis.local_engines?.ollama?.installed ? 'Kurulu' : 'Kurulu değil'}</span>
                  <span>Lemonade: {analysis.local_engines?.lemonade?.running ? 'Çalışıyor' : analysis.local_engines?.lemonade?.installed ? 'Kurulu' : 'Yok'}</span>
                  <span>Wan 2.2: {analysis.local_engines?.wan22?.installed ? 'Hazır' : `${(analysis.local_engines?.wan22?.missing_required || []).length} eksik`}</span>
                  <span>VoxCPM2: {analysis.local_engines?.voxcpm2?.installed ? 'Hazır' : 'Kurulu değil'}</span>
                </div>
              </div>
            </div>

            <div className="ap5-card" style={{ padding: 14, display: 'flex', flexDirection: 'column', gap: 8 }}>
              <div style={{ fontWeight: 650, fontSize: 13 }}>Bilgisayarınız İçin 3 Slotlu Akıllı Öneri</div>
              <div style={{ fontSize: 12.2, color: 'var(--ap5-label-2)' }}>
                <strong>1. Yönetmen / Senaryo:</strong> {rec?.recommended_director?.provider} ({rec?.recommended_director?.model}) — {rec?.recommended_director?.reason_tr}
              </div>
              <div style={{ fontSize: 12.2, color: 'var(--ap5-label-2)' }}>
                <strong>2. Video Motoru:</strong> {rec?.recommended_video?.provider} ({rec?.recommended_video?.model}) — {rec?.recommended_video?.reason_tr}
              </div>
              <div style={{ fontSize: 12.2, color: 'var(--ap5-label-2)' }}>
                <strong>3. Seslendirme:</strong> {rec?.recommended_voice?.provider} — {rec?.recommended_voice?.reason_tr}
              </div>
            </div>

            {((analysis.installed_local_models?.models || routerCfg?.installed_local_models?.models || []) as any[]).length > 0 && (
              <div className="ap5-card" style={{ padding: 12, display: 'flex', flexDirection: 'column', gap: 7 }} data-testid="wizard-installed-models">
                <div style={{ fontWeight: 650, fontSize: 12.5 }}>
                  Bilgisayarınızda Kurulu Bulunan Yerel Modeller (Donanım Sınırı Olmadan Gösterilir)
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  {((analysis.installed_local_models?.models || routerCfg?.installed_local_models?.models || []) as any[]).map((m: any, idx: number) => (
                    <span
                      key={idx}
                      title={m.hardware_note_tr}
                      style={{
                        fontSize: 11.2,
                        padding: '4px 9px',
                        borderRadius: 999,
                        background: 'var(--ap5-fill-2)',
                        border: '0.5px solid var(--ap5-sep)',
                      }}
                    >
                      <strong>{m.name || m.id}</strong> ({m.provider_label || m.provider_id}{Number(m.size_gb || 0) > 0 ? ` · ${Number(m.size_gb).toFixed(1)} GB` : ''})
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {step === 1 && analysis && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div>
              <label className="vf4-label">AI Model Depolama Diski (C: dolmaması için en geniş disk önerilir)</label>
              <select className="vf4-input" value={selectedDrive} onChange={(e) => setSelectedDrive(e.target.value)}>
                {(analysis.drives || []).map((d: any) => (
                  <option key={d.drive} value={d.suggested_ai_root}>
                    {d.drive} ({d.free_gb} GB boş / {d.total_gb} GB · {d.media_type}){d.recommended ? ' ★ Önerilen' : ''}
                  </option>
                ))}
              </select>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(230px, 1fr))', gap: 12 }}>
              <div className="ap5-card" style={{ padding: 12 }}>
                <div style={{ fontWeight: 650, fontSize: 12.5, marginBottom: 6 }}>Slot 1 · Yönetmen &amp; Senaryo AI</div>
                <select
                  className="vf4-input"
                  value={dirProvider}
                  onChange={(e) => {
                    const pid = e.target.value;
                    setDirProvider(pid);
                    setDirModel(providersMap[pid]?.default_model || '');
                  }}
                >
                  {dirOptions.map((p: any) => (
                    <option key={p.id} value={p.id}>{p.name}</option>
                  ))}
                </select>
                <select className="vf4-input" style={{ marginTop: 6 }} value={dirModel} onChange={(e) => setDirModel(e.target.value)}>
                  {(() => {
                    const installed: string[] = Array.isArray(providersMap[dirProvider]?.installed_models) ? providersMap[dirProvider].installed_models : [];
                    const all: string[] = Array.from(new Set([...(providersMap[dirProvider]?.models || []), ...(dirModel ? [dirModel] : [])]));
                    const inst = all.filter((m) => installed.includes(m));
                    const rest = all.filter((m) => !installed.includes(m));
                    return inst.length > 0 ? (
                      <>
                        <optgroup label="Bilgisayarınızda Kurulu (Hazır)">
                          {inst.map((m) => <option key={m} value={m}>{m}</option>)}
                        </optgroup>
                        {rest.length > 0 && (
                          <optgroup label="Önerilen / İndirilebilir">
                            {rest.map((m) => <option key={m} value={m}>{m}</option>)}
                          </optgroup>
                        )}
                      </>
                    ) : all.map((m) => <option key={m} value={m}>{m}</option>);
                  })()}
                </select>
              </div>

              <div className="ap5-card" style={{ padding: 12 }}>
                <div style={{ fontWeight: 650, fontSize: 12.5, marginBottom: 6 }}>Slot 2 · Video Üretim AI (Slaytsız)</div>
                <select
                  className="vf4-input"
                  value={vidProvider}
                  onChange={(e) => {
                    const pid = e.target.value;
                    setVidProvider(pid);
                    setVidModel(providersMap[pid]?.default_model || '');
                  }}
                >
                  {vidOptions.map((p: any) => (
                    <option key={p.id} value={p.id}>{p.name}</option>
                  ))}
                </select>
                <select className="vf4-input" style={{ marginTop: 6 }} value={vidModel} onChange={(e) => setVidModel(e.target.value)}>
                  {(() => {
                    const installed: string[] = Array.isArray(providersMap[vidProvider]?.installed_models) ? providersMap[vidProvider].installed_models : [];
                    const all: string[] = Array.from(new Set([...(providersMap[vidProvider]?.models || []), ...(vidModel ? [vidModel] : [])]));
                    const inst = all.filter((m) => installed.includes(m));
                    const rest = all.filter((m) => !installed.includes(m));
                    return inst.length > 0 ? (
                      <>
                        <optgroup label="Bilgisayarınızda Kurulu (Hazır)">
                          {inst.map((m) => <option key={m} value={m}>{m}</option>)}
                        </optgroup>
                        {rest.length > 0 && (
                          <optgroup label="Önerilen / İndirilebilir">
                            {rest.map((m) => <option key={m} value={m}>{m}</option>)}
                          </optgroup>
                        )}
                      </>
                    ) : all.map((m) => <option key={m} value={m}>{m}</option>);
                  })()}
                </select>
              </div>

              <div className="ap5-card" style={{ padding: 12 }}>
                <div style={{ fontWeight: 650, fontSize: 12.5, marginBottom: 6 }}>Slot 3 · Seslendirme AI</div>
                <select
                  className="vf4-input"
                  value={voiceProvider}
                  onChange={(e) => {
                    const pid = e.target.value;
                    setVoiceProvider(pid);
                    setVoiceModel(providersMap[pid]?.default_model || '');
                  }}
                >
                  {voiceOptions.map((p: any) => (
                    <option key={p.id} value={p.id}>{p.name}</option>
                  ))}
                </select>
                <select className="vf4-input" style={{ marginTop: 6 }} value={voiceModel} onChange={(e) => setVoiceModel(e.target.value)}>
                  {(providersMap[voiceProvider]?.models || [voiceModel]).map((m: string) => (
                    <option key={m} value={m}>{m}</option>
                  ))}
                </select>
              </div>
            </div>

            {selectedCloudProviders.length > 0 && (
              <div className="ap5-card" style={{ padding: 12, display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div style={{ fontWeight: 650, fontSize: 12.5, display: 'flex', alignItems: 'center', gap: 6 }}>
                  <Key size={14} /> Bulut API Anahtarları (Windows DPAPI Şifreli Kasada Saklanır)
                </div>
                {Array.from(new Set(selectedCloudProviders)).map((pid) => {
                  const p = providersMap[pid];
                  return (
                    <div key={pid} style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                      <input
                        type="password"
                        className="vf4-input"
                        placeholder={p?.has_key ? `${p.name} anahtarı kayıtlı (${p.masked_key})` : `${p?.name || pid} API Key girin...`}
                        value={keyDrafts[pid] || ''}
                        onChange={(e) => setKeyDrafts((prev) => ({ ...prev, [pid]: e.target.value }))}
                      />
                      {p?.supports_secret_key ? (
                        <input
                          type="password"
                          className="vf4-input"
                          placeholder={`${p.name} Secret Key (opsiyonel)`}
                          value={secretDrafts[pid] || ''}
                          onChange={(e) => setSecretDrafts((prev) => ({ ...prev, [pid]: e.target.value }))}
                        />
                      ) : (
                        <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)', alignSelf: 'center' }}>
                          {p?.has_key ? 'Kasada kayıtlı' : 'Zorunlu (BYOK)'}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            <div className="ap5-card" style={{ padding: 12, display: 'flex', flexDirection: 'column', gap: 6, fontSize: 12.5 }}>
              <div style={{ fontWeight: 650, display: 'flex', alignItems: 'center', gap: 6 }}><Shield size={14} /> Otomatik Yerel Kurulum Seçenekleri</div>
              {dirProvider === 'ollama' && (
                <>
                  <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <input type="checkbox" checked={installLocalLlm} onChange={(e) => setInstallLocalLlm(e.target.checked)} />
                    Ollama kurulu değilse resmi Windows kurulumunu indirip başlat
                  </label>
                  <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <input type="checkbox" checked={pullLocalModel} onChange={(e) => setPullLocalModel(e.target.checked)} />
                    Seçili Qwen 3 modelini ({dirModel}) seçilen diske otomatik indir
                  </label>
                </>
              )}
              {vidProvider === 'wan22_local' && (
                <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <input type="checkbox" checked={downloadMissingWan} onChange={(e) => setDownloadMissingWan(e.target.checked)} />
                  {(analysis.local_engines?.wan22?.missing_required || []).length > 0
                    ? `Eksik Wan 2.2 ağırlıklarını (${analysis.local_engines.wan22.missing_required.join(', ')}) seçilen diske indir`
                    : 'Seçilen diskte eksik Wan 2.2 ağırlığı varsa otomatik indir'}
                </label>
              )}
            </div>
          </div>
        )}

        {step === 2 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <strong>Kurulum Durumu: {setupTask?.status || 'Hazırlanıyor'}</strong>
              <span>%{Math.round(Number(setupTask?.progress_pct || 0))}</span>
            </div>
            <div className="ap5-bar" style={{ height: 8 }}>
              <i style={{ width: `${Math.min(100, Number(setupTask?.progress_pct || 5))}%` }} />
            </div>
            <div style={{ maxHeight: 220, overflowY: 'auto', padding: 10, borderRadius: 10, background: 'var(--ap5-content)', border: '0.5px solid var(--ap5-sep)', fontFamily: 'var(--ap5-mono)', fontSize: 11.5 }}>
              {(setupTask?.logs || []).map((l: any, idx: number) => (
                <div key={idx} style={{ marginBottom: 4 }}>
                  [{l.step}] {l.message}
                </div>
              ))}
            </div>
            {setupTask?.results?.health_checks && (
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 8 }}>
                {Object.entries(setupTask.results.health_checks).map(([slot, hc]: [string, any]) => (
                  <div key={slot} className="ap5-card" style={{ padding: 10 }}>
                    <div style={{ fontWeight: 650, fontSize: 12, display: 'flex', alignItems: 'center', gap: 6 }}>
                      {hc?.ok ? <CheckCircle2 size={14} color="var(--ap5-green)" /> : <AlertTriangle size={14} color="var(--ap5-orange)" />}
                      {slot.toUpperCase()}
                    </div>
                    <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)', marginTop: 4 }}>{hc?.message_tr}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 18, paddingTop: 12, borderTop: '0.5px solid var(--ap5-sep)' }}>
          <div style={{ display: 'flex', gap: 8 }}>
            {step > 0 && step < 2 && (
              <button type="button" className="ap5-btn" onClick={() => setStep(0)}>Geri</button>
            )}
            <button type="button" className="ap5-btn plain" onClick={() => void loadData()} disabled={loading}>
              <RefreshCw size={13} /> Yeniden Tara
            </button>
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            {step === 0 && (
              <button type="button" className="ap5-btn primary" onClick={() => setStep(1)}>
                AI Slotlarını Seç →
              </button>
            )}
            {step === 1 && (
              <>
                <button type="button" className="ap5-btn" disabled={busy} onClick={() => void handleSaveCloudKeysAndRun(false)}>
                  Sadece Ayarları Kaydet
                </button>
                <button type="button" className="ap5-btn primary" disabled={busy} onClick={() => void handleSaveCloudKeysAndRun(true)}>
                  <Play size={13} /> {busy ? 'Başlatılıyor...' : 'Otomatik Kur & Test Et'}
                </button>
              </>
            )}
            {step === 2 && (
              <button type="button" className="ap5-btn primary" onClick={onClose}>
                Stüdyoya Geç
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
