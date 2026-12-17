import React, { useCallback, useEffect, useState } from 'react';
import {
  Archive,
  Calendar as CalendarIcon,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Download,
  Film,
  FlaskConical,
  HardDrive,
  HelpCircle,
  KeyRound,
  Layers,
  Lock,
  Mic,
  Palette,
  Play,
  Send,
  Settings,
  Shield,
  ShieldAlert,
  Sparkles,
  Upload,
  Wand2,
} from 'lucide-react';
import { api } from '../lib/api';
import { StoryStudioPage, StoryTimelinePage, VoiceStudioPage } from './StoryAndVoiceStudio';
import { PublishAutomationHub, SystemCenterPanel, UnifiedSettingsHub, VoiceCloningStudio3Panel } from './AutomationVoiceSystemHub';
import { BundleCinemaDrawer } from './CreateAndLibraryHub';
import { ContentStudioPage } from './OverviewAndStudio';
import { LibraryPage, QualityControlPage } from './LibraryAndQC';

function stateDotClass(state?: string): string {
  if (state === 'connected') return 'ok';
  if (state === 'connection_error' || state === 'access_restricted') return 'err';
  if (state === 'setup_missing' || state === 'permission_required') return 'warn';
  return 'muted';
}

/* ==========================================================================
   YAYIN MERKEZİ (EXACT 02.PNG BOTTOM-RIGHT + P0-4 + CALENDAR + NL ASSISTANT)
   ========================================================================== */
export const PublishCenterV4View: React.FC<{
  onOpenEditor: (projectRef: string) => void;
  onStopsChanged: () => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ onOpenEditor, onStopsChanged, notify }) => {
  const [publishSub, setPublishSub] = useState<'center' | 'automation_rules' | 'n8n_byo'>('center');
  const [accounts, setAccounts] = useState<any[]>([]);
  const [statuses, setStatuses] = useState<Record<string, any>>({});
  const [intents, setIntents] = useState<any[]>([]);
  const [bundles, setBundles] = useState<any[]>([]);
  const [stops, setStops] = useState<any>({ publish_stopped: true, automation_stopped: false, production_stopped: false });
  const [igMethod, setIgMethod] = useState<'instagram_login' | 'facebook_login'>('instagram_login');
  const [wizardPlatform, setWizardPlatform] = useState<string | null>(null);
  const [wizClientId, setWizClientId] = useState('');
  const [wizClientSecret, setWizClientSecret] = useState('');
  const [calMode, setCalMode] = useState<'week' | 'day' | 'month'>('week');
  const [weekOffset, setWeekOffset] = useState(0);
  const [dragIntentId, setDragIntentId] = useState<string | null>(null);
  const [dragOverDay, setDragOverDay] = useState<string | null>(null);
  const [dryRunResult, setDryRunResult] = useState<any | null>(null);

  // Natural Language Studio Assistant state
  const [nlPrompt, setNlPrompt] = useState(
    'Bu hafta uzay hakkında beş adet 45 saniyelik video hazırla, izinli sesimi kullan, önce bana göster',
  );
  const [nlPlan, setNlPlan] = useState<any | null>(null);
  const [nlApplied, setNlApplied] = useState<any | null>(null);
  const [nlBusy, setNlBusy] = useState(false);

  const loadPublish = useCallback(async () => {
    const [accRes, intRes, autoRes, bunRes] = await Promise.allSettled([
      api.getAccounts(),
      api.getPublishIntents(),
      api.getAutomationOverview(),
      api.listBundles('ALL', true),
    ]);
    if (accRes.status === 'fulfilled') {
      setAccounts(accRes.value.data || []);
      setStatuses(accRes.value.platform_statuses || {});
    }
    if (intRes.status === 'fulfilled') setIntents(intRes.value.data || []);
    if (autoRes.status === 'fulfilled' && autoRes.value.emergency_stops) setStops(autoRes.value.emergency_stops);
    if (bunRes.status === 'fulfilled') setBundles(bunRes.value.project_groups || bunRes.value.bundles || []);
  }, []);

  useEffect(() => {
    loadPublish();
  }, [loadPublish]);

  const handleConnect = async (platform: string) => {
    try {
      const method = platform === 'instagram' ? igMethod : platform === 'tiktok' ? 'export_center' : 'oauth2_pkce';
      const res = await api.connectAccount(platform, method);
      if (res.authorization_url) {
        notify(`${platform.toUpperCase()} yetkilendirme bağlantısı hazırlandı (resmi OAuth PKCE).`, 'ok');
      } else {
        notify(res.notes?.[0] || `${platform.toUpperCase()} modu hazır.`, 'ok');
      }
      await loadPublish();
    } catch (err: any) {
      notify(err?.message || 'Bağlantı adımı tamamlanamadı', 'error');
    }
  };

  const handleSaveWizard = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!wizardPlatform) return;
    try {
      await api.saveOAuthConfigWizard({
        platform: wizardPlatform,
        client_id: wizClientId,
        client_secret: wizClientSecret || undefined,
      });
      notify(`${wizardPlatform.toUpperCase()} geliştirici kimliği Windows DPAPI kasasına güvenle kaydedildi.`, 'ok');
      setWizardPlatform(null);
      setWizClientId('');
      setWizClientSecret('');
      await loadPublish();
    } catch (err: any) {
      notify(err?.message || 'Kaydedilemedi', 'error');
    }
  };

  const toggleStop = async (field: 'publish_stopped' | 'automation_stopped' | 'production_stopped', nextVal: boolean) => {
    try {
      await api.setEmergencyStops({ [field]: nextVal, reason: 'Yayın Merkezi kullanıcı tercihi' });
      onStopsChanged();
      await loadPublish();
      notify('Güvenlik kilit durumu güncellendi.', 'ok');
    } catch (err: any) {
      notify(err?.message || 'Güncellenemedi', 'error');
    }
  };

  const handleIstanbulDryRun = async (cap?: number) => {
    try {
      const res = await api.runIstanbul3SlotDryRun(cap);
      setDryRunResult(res);
      notify(`İstanbul 09:00→12/18/21 dry-run tamamlandı (${res.filled_slots} dolu, ${res.empty_slots} boş, 0 dış yayın).`, 'ok');
    } catch (err: any) {
      notify(err?.message || 'Dry-run çalıştırılamadı', 'error');
    }
  };

  const handleMoveIntentToDay = async (intentId: string, targetDate: Date) => {
    const iso = new Date(Date.UTC(targetDate.getFullYear(), targetDate.getMonth(), targetDate.getDate(), 15, 0, 0)).toISOString();
    try {
      const res = await api.moveCalendarIntent(intentId, iso);
      notify(res.quiet_hours_warning || 'Yayın takvimi günü güncellendi.', res.quiet_hours_warning ? 'info' : 'ok');
      await loadPublish();
    } catch (err: any) {
      notify(err?.message || 'Takvim taşınamadı', 'error');
    }
  };

  const handlePlanNL = async () => {
    setNlBusy(true);
    setNlApplied(null);
    try {
      const plan = await api.planAssistant(nlPrompt);
      setNlPlan(plan);
      notify(`${plan.draft_items?.length || 0} taslak planlandı (0 dış yayın).`, 'ok');
    } catch (err: any) {
      notify(err?.message || 'Asistan planı oluşturulamadı', 'error');
    } finally {
      setNlBusy(false);
    }
  };

  const handleApplyNL = async () => {
    if (!nlPlan?.plan_id) return;
    setNlBusy(true);
    try {
      const applied = await api.applyAssistant(nlPlan.plan_id, false);
      setNlApplied(applied);
      notify(applied.message_tr, 'ok');
    } catch (err: any) {
      notify(err?.message || 'Taslaklar oluşturulamadı', 'error');
    } finally {
      setNlBusy(false);
    }
  };

  // Build 7-day calendar window
  const baseDay = new Date();
  baseDay.setDate(baseDay.getDate() + weekOffset * 7);
  const days = Array.from({ length: calMode === 'day' ? 1 : calMode === 'month' ? 14 : 7 }, (_, i) => {
    const d = new Date(baseDay);
    d.setDate(baseDay.getDate() + i);
    return d;
  });
  const dayNames = ['Paz', 'Pzt', 'Sal', 'Çar', 'Per', 'Cum', 'Cmt'];

  return (
    <div className="vf4-page" data-testid="vf4-publish-view">
      <div className="vf4-page-header">
        <div>
          <h1 className="vf4-page-title">Yayın merkezi</h1>
          <p className="vf4-page-sub">İçeriklerini planla, resmi hesap bağlantılarını yönet, periyodik otomasyon kuralları kur ve dry-run güvencesiyle kontrol et.</p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button type="button" className="vf4-btn-glass sm" onClick={() => handleIstanbulDryRun()} data-testid="istanbul-3slot-btn">
            İstanbul 09:00 → 12/18/21 Dry-Run
          </button>
          <button type="button" className="vf4-btn-glass sm" onClick={() => handleIstanbulDryRun(2)}>
            2 Adaylı Eksik Slot Testi
          </button>
        </div>
      </div>

      <div className="vf4-pill-bar">
        <button type="button" className={`vf4-pill ${publishSub === 'center' ? 'active' : ''}`} onClick={() => setPublishSub('center')}>
          Takvim, Hesaplar & Doğal Dil Asistanı
        </button>
        <button type="button" className={`vf4-pill ${publishSub === 'automation_rules' ? 'active' : ''}`} onClick={() => setPublishSub('automation_rules')}>
          Otomasyon Kuralları & Periyodik Yayın
        </button>
        <button type="button" className={`vf4-pill ${publishSub === 'n8n_byo' ? 'active' : ''}`} onClick={() => setPublishSub('n8n_byo')}>
          n8n BYO (Kişisel Gelişmiş)
        </button>
      </div>

      {publishSub !== 'center' && (
        <div className="vf4-glass-card">
          <PublishAutomationHub initialSubTab={publishSub === 'n8n_byo' ? 'n8n_byo' : 'automation_center'} notify={notify} />
        </div>
      )}

      {publishSub === 'center' && (
        <>
      {/* EXACT 02.PNG BOTTOM-RIGHT 2-COLUMN SPLIT: ACCOUNTS (LEFT) + WEEKLY CALENDAR (RIGHT) */}
      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(310px, 0.85fr) minmax(0, 1.55fr)', gap: 22, alignItems: 'start' }}>
        {/* LEFT GLASS CARD: HESAP BAĞLANTILARI + 3-WAY EMERGENCY STOPS */}
        <section className="vf4-glass-card" aria-label="Hesap bağlantıları">
          <h2 className="vf4-section-title" style={{ fontSize: '1.16rem', marginBottom: 14 }}>Hesap bağlantıları</h2>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {(['youtube', 'instagram', 'tiktok'] as const).map((plat) => {
              const st = statuses[plat] || {
                state: 'setup_missing',
                state_label_tr: 'Kurulum eksik',
                next_step_tr: 'Kendi geliştirici istemci kimliğinizi ekleyebilir veya manuel paket dışa aktarabilirsiniz.',
                manual_export_available: true,
              };
              const label = plat === 'youtube' ? 'YouTube' : plat === 'instagram' ? 'Instagram' : 'TikTok';
              return (
                <div
                  key={plat}
                  data-testid={`account-card-${plat}`}
                  style={{
                    borderRadius: 14,
                    border: '1px solid var(--vf4-border)',
                    background: 'rgba(255,255,255,0.03)',
                    padding: 13,
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 8,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <strong style={{ fontSize: '0.98rem' }}>{label}</strong>
                    <span className="vf4-dot-badge">
                      <span className={`vf4-dot ${stateDotClass(st.state)}`} />
                      <span>{st.status_label_tr || st.state_label_tr || 'Kurulum eksik'}</span>
                    </span>
                  </div>
                  <div style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)', lineHeight: 1.4 }}>
                    {st.direct_note_tr || st.next_step_tr || 'Resmi API bağlantısı için geliştirici istemci kimliği ekleyebilir veya manuel dışa aktarım paketi indirebilirsiniz.'}
                  </div>
                  {plat === 'instagram' && (
                    <div style={{ display: 'flex', gap: 6 }}>
                      <button
                        type="button"
                        className={`vf4-pill ${igMethod === 'instagram_login' ? 'active' : ''}`}
                        style={{ padding: '4px 10px', fontSize: '0.72rem' }}
                        onClick={() => setIgMethod('instagram_login')}
                      >
                        Instagram Girişi
                      </button>
                      <button
                        type="button"
                        className={`vf4-pill ${igMethod === 'facebook_login' ? 'active' : ''}`}
                        style={{ padding: '4px 10px', fontSize: '0.72rem' }}
                        onClick={() => setIgMethod('facebook_login')}
                      >
                        Facebook Sayfası
                      </button>
                    </div>
                  )}
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                    <button type="button" className="vf4-btn-glass sm" style={{ height: 30, fontSize: '0.76rem' }} onClick={() => handleConnect(plat)}>
                      {plat === 'tiktok' ? 'Dışa Aktarım Merkezi' : 'Bağla'}
                    </button>
                    <button
                      type="button"
                      className="vf4-btn-glass sm"
                      style={{ height: 30, fontSize: '0.76rem' }}
                      onClick={() => setWizardPlatform(plat)}
                    >
                      <KeyRound size={12} /> Geliştirici Kurulumu
                    </button>
                  </div>
                </div>
              );
            })}
          </div>

          {wizardPlatform && (
            <form onSubmit={handleSaveWizard} style={{ marginTop: 14, padding: 12, borderRadius: 12, border: '1px solid var(--vf4-amber-ring)', display: 'flex', flexDirection: 'column', gap: 8 }}>
              <strong style={{ fontSize: '0.86rem' }}>{wizardPlatform.toUpperCase()} DPAPI Geliştirici Kurulumu</strong>
              <p style={{ margin: 0, fontSize: '0.74rem', color: 'var(--vf4-ink-2)' }}>
                Anahtarlar EXE içine gömülmez; yalnızca bu Windows oturumunda DPAPI ile şifrelenerek saklanır.
              </p>
              <input className="vf4-input" value={wizClientId} onChange={(e) => setWizClientId(e.target.value)} placeholder="Client ID / App ID / Client Key" required />
              <input className="vf4-input" type="password" value={wizClientSecret} onChange={(e) => setWizClientSecret(e.target.value)} placeholder="Client Secret (isteğe bağlı)" />
              <div style={{ display: 'flex', gap: 8 }}>
                <button type="submit" className="vf4-btn-primary sm">Kasaya Kaydet</button>
                <button type="button" className="vf4-btn-glass sm" onClick={() => setWizardPlatform(null)}>Vazgeç</button>
              </div>
            </form>
          )}

          {/* 3-WAY EMERGENCY STOPS (02.PNG BOTTOM-LEFT SWITCH) */}
          <div style={{ marginTop: 16, paddingTop: 14, borderTop: '1px solid var(--vf4-border)', display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div>
                <div style={{ fontWeight: 650, fontSize: '0.9rem' }}>Yayın kilidi (Harici çıkış)</div>
                <div style={{ fontSize: '0.74rem', color: 'var(--vf4-ink-2)' }}>
                  {stops.publish_stopped ? 'Kilitli · Dış paylaşım engelli' : 'Açık · Onaylı çıkış etkin'}
                </div>
              </div>
              <button
                type="button"
                className={`vf4-pill ${stops.publish_stopped ? 'active' : ''}`}
                onClick={() => toggleStop('publish_stopped', !stops.publish_stopped)}
              >
                <Lock size={13} /> {stops.publish_stopped ? 'Kilitli' : 'Kilitle'}
              </button>
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div>
                <div style={{ fontWeight: 650, fontSize: '0.9rem' }}>Otomatik yayın</div>
                <div style={{ fontSize: '0.74rem', color: 'var(--vf4-ink-2)' }}>
                  {stops.automation_stopped ? 'Duraklatıldı' : 'Dry-run / onay modunda'}
                </div>
              </div>
              <button
                type="button"
                className={`vf4-pill ${stops.automation_stopped ? 'active' : ''}`}
                onClick={() => toggleStop('automation_stopped', !stops.automation_stopped)}
              >
                {stops.automation_stopped ? 'Duraklatıldı' : 'Duraklat'}
              </button>
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div>
                <div style={{ fontWeight: 650, fontSize: '0.9rem' }}>Acil üretim durdurma</div>
                <div style={{ fontSize: '0.74rem', color: 'var(--vf4-ink-2)' }}>
                  {stops.production_stopped ? 'Yeni GPU üretimi durdu' : 'Kuyruk açık'}
                </div>
              </div>
              <button
                type="button"
                className={`vf4-pill ${stops.production_stopped ? 'active' : ''}`}
                onClick={() => toggleStop('production_stopped', !stops.production_stopped)}
              >
                {stops.production_stopped ? 'Durduruldu' : 'Durdur'}
              </button>
            </div>
          </div>
        </section>

        {/* RIGHT GLASS CARD: HAFTALIK / GÜNLÜK / AYLIK TAKVİM (DRAG-DROP + KEYBOARD MOVE) */}
        <section className="vf4-glass-card" aria-label="Yayın takvimi">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14, flexWrap: 'wrap', gap: 10 }}>
            <h2 className="vf4-section-title" style={{ fontSize: '1.16rem' }}>Haftalık takvim</h2>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <div className="vf4-pill-bar">
                {(['day', 'week', 'month'] as const).map((m) => (
                  <button key={m} type="button" className={`vf4-pill ${calMode === m ? 'active' : ''}`} style={{ padding: '5px 12px', fontSize: '0.76rem' }} onClick={() => setCalMode(m)}>
                    {m === 'day' ? 'Günlük' : m === 'week' ? 'Haftalık' : '2 Hafta'}
                  </button>
                ))}
              </div>
              <button type="button" className="vf4-icon-circle" style={{ width: 30, height: 30, border: '1px solid var(--vf4-border)' }} onClick={() => setWeekOffset((w) => w - 1)} aria-label="Önceki hafta">
                <ChevronLeft size={14} />
              </button>
              <button type="button" className="vf4-icon-circle" style={{ width: 30, height: 30, border: '1px solid var(--vf4-border)' }} onClick={() => setWeekOffset((w) => w + 1)} aria-label="Sonraki hafta">
                <ChevronRight size={14} />
              </button>
            </div>
          </div>

          <div className="vf4-calendar-7">
            {days.map((d, di) => {
              const isoDay = d.toISOString().slice(0, 10);
              const dayIntents = intents.filter((it) => (it.scheduled_at || '').slice(0, 10) === isoDay);
              const realCalBundles = bundles.filter(
                (b) =>
                  b.content_type !== 'MANUAL_UPLOAD' &&
                  !String(b.title || '').toLowerCase().includes('sentetik'),
              );
              const calPool = realCalBundles.length > 0 ? realCalBundles : bundles;
              const sampleBundle = calPool[di % Math.max(1, calPool.length)];
              return (
                <div
                  key={isoDay}
                  className={`vf4-cal-day ${di === 0 && weekOffset === 0 ? 'today' : ''} ${dragOverDay === isoDay ? 'drag-over' : ''}`}
                  onDragOver={(e) => {
                    e.preventDefault();
                    setDragOverDay(isoDay);
                  }}
                  onDragLeave={() => setDragOverDay(null)}
                  onDrop={(e) => {
                    e.preventDefault();
                    setDragOverDay(null);
                    if (dragIntentId) {
                      handleMoveIntentToDay(dragIntentId, d);
                      setDragIntentId(null);
                    }
                  }}
                >
                  <div style={{ textAlign: 'center' }}>
                    <div style={{ fontSize: '0.78rem', fontWeight: 650 }}>{dayNames[d.getDay()]}</div>
                    <div style={{ fontSize: '0.72rem', color: 'var(--vf4-ink-muted)' }}>{d.getDate()} {d.toLocaleString('tr-TR', { month: 'short' })}</div>
                  </div>

                  {dayIntents.length > 0 ? (
                    dayIntents.map((it) => (
                      <div
                        key={it.id}
                        draggable
                        onDragStart={() => setDragIntentId(it.id)}
                        style={{
                          borderRadius: 10,
                          border: '1px solid var(--vf4-border-strong)',
                          background: 'rgba(142,216,248,0.1)',
                          padding: 7,
                          fontSize: '0.74rem',
                          cursor: 'grab',
                        }}
                      >
                        <div style={{ fontWeight: 650, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{it.title}</div>
                        <div style={{ color: 'var(--vf4-ink-2)', fontSize: '0.68rem', marginTop: 2 }}>{it.platform} · {it.status}</div>
                        <div style={{ display: 'flex', gap: 4, marginTop: 6 }}>
                          <button
                            type="button"
                            className="vf4-btn-glass sm"
                            style={{ height: 22, padding: '0 6px', fontSize: '0.68rem' }}
                            aria-label="Bir gün geri taşı"
                            onClick={() => {
                              const prevD = new Date(d);
                              prevD.setDate(d.getDate() - 1);
                              handleMoveIntentToDay(it.id, prevD);
                            }}
                          >
                            ←
                          </button>
                          <button
                            type="button"
                            className="vf4-btn-glass sm"
                            style={{ height: 22, padding: '0 6px', fontSize: '0.68rem' }}
                            aria-label="Bir gün ileri taşı"
                            onClick={() => {
                              const nextD = new Date(d);
                              nextD.setDate(d.getDate() + 1);
                              handleMoveIntentToDay(it.id, nextD);
                            }}
                          >
                            →
                          </button>
                        </div>
                      </div>
                    ))
                  ) : sampleBundle && di < 3 ? (
                    <button
                      type="button"
                      style={{ border: 0, background: 'transparent', padding: 0, cursor: 'pointer', textAlign: 'left', flex: 1, display: 'flex', flexDirection: 'column', gap: 6 }}
                      onClick={() => onOpenEditor(sampleBundle.id)}
                    >
                      {sampleBundle.selected_cover_url && (
                        <img
                          src={sampleBundle.selected_cover_url}
                          alt={sampleBundle.title}
                          style={{ width: '100%', height: 112, objectFit: 'cover', borderRadius: 10, opacity: 0.85 }}
                        />
                      )}
                      <span style={{ fontSize: '0.7rem', color: 'var(--vf4-ink-2)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        Taslak · {sampleBundle.title}
                      </span>
                    </button>
                  ) : (
                    <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: '0.72rem', color: 'var(--vf4-ink-muted)' }}>
                      Boş slot
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {/* ISTANBUL 3-SLOT DRY-RUN RESULT */}
          {dryRunResult && (
            <div style={{ marginTop: 14, padding: 12, borderRadius: 14, border: '1px solid rgba(142,216,248,0.35)', background: 'rgba(142,216,248,0.06)' }}>
              <strong style={{ fontSize: '0.86rem' }}>
                İstanbul 09:00 → 12:00 / 18:00 / 21:00 Dry-Run ({dryRunResult.filled_slots} dolu · {dryRunResult.empty_slots} boş · 0 dış yayın)
              </strong>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 8, marginTop: 8 }}>
                {(dryRunResult.slots || []).map((sl: any) => (
                  <div key={sl.slot_index} style={{ padding: 8, borderRadius: 10, background: 'rgba(8,10,15,0.65)', fontSize: '0.76rem' }}>
                    <div style={{ color: 'var(--vf4-amber)', fontWeight: 700 }}>Slot {sl.slot_index} · {sl.slot_time_istanbul.slice(11, 16)}</div>
                    <div style={{ marginTop: 3 }}>{sl.title || sl.note_tr}</div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>
      </div>

      {/* DOĞAL DİL STÜDYO ASİSTANI (NATURAL LANGUAGE BATCH PLANNER — 0 SILENT PUBLISHES) */}
      <section className="vf4-glass-card" data-testid="vf4-nl-assistant">
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
          <Wand2 size={18} color="var(--vf4-amber)" />
          <h2 className="vf4-section-title" style={{ fontSize: '1.15rem' }}>Doğal Dil Stüdyo Asistanı</h2>
        </div>
        <p style={{ margin: '0 0 12px', color: 'var(--vf4-ink-2)', fontSize: '0.86rem' }}>
          İstediğiniz haftalık üretim planını Türkçe yazın; asistan önce düzenlenebilir taslakları çıkarır, siz onaylamadan hiçbir dış paylaşım yapmaz.
        </p>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <input
            className="vf4-input"
            style={{ flex: '1 1 380px' }}
            value={nlPrompt}
            onChange={(e) => setNlPrompt(e.target.value)}
            aria-label="Doğal dil üretim komutu"
          />
          <button type="button" className="vf4-btn-primary sm" onClick={handlePlanNL} disabled={nlBusy} data-testid="nl-plan-btn">
            <Send size={14} /> {nlBusy ? 'Planlanıyor...' : 'Planı Hazırla'}
          </button>
        </div>

        {nlPlan && (
          <div style={{ marginTop: 14, display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
              <span style={{ fontSize: '0.86rem' }}>
                <strong>{nlPlan.parsed.count} taslak</strong> · Kategori: <strong>{nlPlan.parsed.category}</strong> · Süre: <strong>{nlPlan.parsed.target_duration_sec} sn</strong> · Dış yayın: <strong>0</strong>
              </span>
              <button type="button" className="vf4-btn-primary sm" onClick={handleApplyNL} disabled={nlBusy} data-testid="nl-apply-btn">
                Taslakları Oluştur (Yayınlama)
              </button>
            </div>
            {nlPlan.clarification_question && (
              <div style={{ padding: 10, borderRadius: 10, border: '1px solid var(--vf4-amber-ring)', fontSize: '0.82rem', color: 'var(--vf4-amber)' }}>
                {nlPlan.clarification_question}
              </div>
            )}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 10 }}>
              {(nlPlan.draft_items || []).map((it: any) => (
                <div key={it.index} style={{ padding: 10, borderRadius: 12, border: '1px solid var(--vf4-border)', background: 'rgba(255,255,255,0.03)', fontSize: '0.8rem' }}>
                  <div style={{ fontWeight: 650 }}>{it.index}. {it.title}</div>
                  <div style={{ color: 'var(--vf4-ink-2)', marginTop: 4 }}>“{it.selected_hook}”</div>
                </div>
              ))}
            </div>
          </div>
        )}

        {nlApplied && (
          <div style={{ marginTop: 12, padding: 12, borderRadius: 12, border: '1px solid rgba(74,222,128,0.45)', fontSize: '0.84rem' }}>
            <strong style={{ color: 'var(--vf4-ok)' }}>{nlApplied.message_tr}</strong>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 8 }}>
              {(nlApplied.drafts || []).map((d: any) => (
                <button key={d.project_ref} type="button" className="vf4-btn-glass sm" onClick={() => onOpenEditor(d.project_ref)}>
                  Editörde Aç: {d.title.slice(0, 28)}
                </button>
              ))}
            </div>
          </div>
        )}
      </section>
        </>
      )}
    </div>
  );
};

/* ==========================================================================
   PROJELER & VİRAL LAB & REFERANS ANALİZİ & HİKÂYE SERİLERİ
   ========================================================================== */
export const ProjectsAndLabV4View: React.FC<{
  initialSubTab?: string;
  onOpenEditor: (projectRef: string) => void;
  onOpenQueue: (jobId?: string) => void;
  onOpenUpload: () => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ initialSubTab, onOpenEditor, onOpenQueue, onOpenUpload, notify }) => {
  const [sub, setSub] = useState(initialSubTab || 'all');
  const [projects, setProjects] = useState<any[]>([]);
  const [drafts, setDrafts] = useState<any[]>([]);
  const [drawerBundle, setDrawerBundle] = useState<any | null>(null);
  const [selectedEpisodeId, setSelectedEpisodeId] = useState<string | undefined>(undefined);
  const [selectedProdId, setSelectedProdId] = useState<string | undefined>(undefined);
  const [labTopic, setLabTopic] = useState('Güneş Tutulması: 5 Derecelik Yörünge Sırrı');
  const [labMatrix, setLabMatrix] = useState<any | null>(null);
  const [refAnalysis, setRefAnalysis] = useState<any | null>(null);
  const [refBusy, setRefBusy] = useState(false);

  const loadAll = useCallback(async () => {
    const [bRes, eRes] = await Promise.allSettled([api.listBundles('ALL', true), api.listEditorProjects()]);
    if (bRes.status === 'fulfilled') setProjects(bRes.value.project_groups || bRes.value.bundles || []);
    if (eRes.status === 'fulfilled') setDrafts((eRes.value.projects || []).filter((p: any) => p.source_kind === 'DRAFT'));
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (initialSubTab) setSub(initialSubTab);
  }, [initialSubTab]);

  const handleRunViralLab = async () => {
    try {
      const res = await api.generateViralLabMatrix({ topic_title: labTopic, category: 'uzay' });
      setLabMatrix(res);
      notify('3×3 kanca × kapak × senaryo matrisi oluşturuldu.', 'ok');
    } catch (err: any) {
      notify(err?.message || 'Matris oluşturulamadı', 'error');
    }
  };

  const handleRefFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setRefBusy(true);
    try {
      const fd = new FormData();
      fd.append('video_file', file);
      const res = await api.analyzeReferenceVideo(fd);
      setRefAnalysis(res);
      notify('Referans video ritim ve renk analizi tamamlandı (kopyalama yok).', 'ok');
    } catch (err: any) {
      notify(err?.message || 'Referans analiz hatası', 'error');
    } finally {
      setRefBusy(false);
    }
  };

  return (
    <div className="vf4-page" data-testid="vf4-projects-view">
      <div className="vf4-page-header">
        <div>
          <h1 className="vf4-page-title">Projeler ve Stüdyo Araçları</h1>
          <p className="vf4-page-sub">Sürüm gruplu kütüphane, hikâye serileri, Viral Laboratuvar ve referans stil analizi.</p>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="vf4-btn-glass sm" onClick={() => onOpenQueue()}>Üretim Kuyruğu</button>
          <button type="button" className="vf4-btn-primary sm" onClick={onOpenUpload}><Upload size={14} /> Video Yükle</button>
        </div>
      </div>

      <div className="vf4-pill-bar">
        {[
          ['all', 'Tüm Projeler & Kapak Stüdyosu'],
          ['stories', 'Hikâye Serileri & Oylama'],
          ['timeline', 'Hikâye Zaman Çizelgesi'],
          ['classic_studio', 'Klasik İçerik Stüdyosu'],
          ['archive_qc', 'Üretim Arşivi & Detaylı QC'],
          ['lab', 'Viral Laboratuvar'],
          ['reference', 'Referans Analizi'],
        ].map(([k, lbl]) => (
          <button key={k} type="button" className={`vf4-pill ${sub === k ? 'active' : ''}`} onClick={() => setSub(k)}>
            {lbl}
          </button>
        ))}
      </div>

      {sub === 'all' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: 18 }}>
            {projects.map((p) => (
              <div key={p.id} className="vf4-glass-card" style={{ padding: 14, display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div style={{ position: 'relative', aspectRatio: '16/10', borderRadius: 12, overflow: 'hidden', background: '#10141f' }}>
                  {(p.banner_url || p.selected_cover_url) && (
                    <img src={p.banner_url || p.selected_cover_url} alt={p.title} style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
                  )}
                  <span className="vf4-duration-pill">v{p.version} {p.version_count > 1 ? `(${p.version_count} sürüm)` : ''}</span>
                </div>
                <strong style={{ fontSize: '1rem' }}>{p.title}</strong>
                <div style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>
                  {p.content_type} · {p.category} · {p.resolution || '1080x1920'}
                </div>
                <div style={{ display: 'flex', gap: 8, marginTop: 'auto', flexWrap: 'wrap' }}>
                  <button type="button" className="vf4-btn-primary sm" style={{ flex: 1 }} onClick={() => onOpenEditor(p.id)}>
                    <Play size={13} fill="currentColor" /> Sahne Editörü
                  </button>
                  <button
                    type="button"
                    className="vf4-btn-glass sm"
                    onClick={async () => {
                      try {
                        const detail = await api.getBundleDetail(p.id);
                        setDrawerBundle(detail || p);
                      } catch {
                        setDrawerBundle(p);
                      }
                    }}
                  >
                    <Film size={13} /> Kapak & Paket
                  </button>
                  {p.export_zip_url && (
                    <a className="vf4-btn-glass sm" href={p.export_zip_url} download style={{ textDecoration: 'none' }}>
                      <Download size={13} /> ZIP
                    </a>
                  )}
                </div>
              </div>
            ))}
          </div>

          {drafts.length > 0 && (
            <div className="vf4-glass-card">
              <h3 style={{ margin: '0 0 10px' }}>Düzenlenebilir Taslaklar ({drafts.length})</h3>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                {drafts.map((d) => (
                  <button key={d.project_ref} type="button" className="vf4-btn-glass sm" onClick={() => onOpenEditor(d.project_ref)}>
                    {d.title} ({d.duration_sec} sn)
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {sub === 'stories' && (
        <div className="vf4-glass-card">
          <StoryStudioPage
            lang="tr"
            selectedEpisodeId={selectedEpisodeId}
            notify={notify}
            onSelectEpisode={(epId: string) => setSelectedEpisodeId(epId)}
            navigate={(s) => {
              if (s === 'story_timeline') setSub('timeline');
              else if (s === 'queue') onOpenQueue();
            }}
          />
        </div>
      )}

      {sub === 'timeline' && (
        <div className="vf4-glass-card">
          <StoryTimelinePage
            lang="tr"
            selectedEpisodeId={selectedEpisodeId}
            onSelectEpisode={(epId: string) => setSelectedEpisodeId(epId)}
            notify={notify}
            navigate={(s) => {
              if (s === 'story_studio') setSub('stories');
              else if (s === 'queue') onOpenQueue();
            }}
          />
        </div>
      )}

      {sub === 'classic_studio' && (
        <div className="vf4-glass-card">
          <ContentStudioPage
            notify={notify}
            navigate={(s) => {
              if (s === 'queue') onOpenQueue();
            }}
          />
        </div>
      )}

      {sub === 'archive_qc' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
          <div className="vf4-glass-card">
            <LibraryPage
              selectedProductionId={selectedProdId}
              lang="tr"
              notify={notify}
              navigate={(_s, pid) => {
                if (pid) setSelectedProdId(pid);
              }}
            />
          </div>
          <div className="vf4-glass-card">
            <QualityControlPage
              selectedProductionId={selectedProdId}
              lang="tr"
              notify={notify}
              navigate={() => {}}
            />
          </div>
        </div>
      )}

      {sub === 'lab' && (
        <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <FlaskConical size={18} color="var(--vf4-amber)" />
            <h2 style={{ margin: 0, fontSize: '1.15rem' }}>Viral Laboratuvar · 3×3 Kanca × Kapak × Senaryo Matrisi</h2>
          </div>
          <div style={{ display: 'flex', gap: 10 }}>
            <input className="vf4-input" value={labTopic} onChange={(e) => setLabTopic(e.target.value)} />
            <button type="button" className="vf4-btn-primary sm" onClick={handleRunViralLab}>Matris Üret</button>
          </div>
          {labMatrix && (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 14 }}>
              {(labMatrix.matrix || []).map((v: any) => (
                <div key={v.variant_id} style={{ border: '1px solid var(--vf4-border)', borderRadius: 14, padding: 14, display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <span className="vf4-eyebrow">{v.variant_id} · {v.hook_style}</span>
                  <strong>{v.title}</strong>
                  <div style={{ fontSize: '0.82rem', color: 'var(--vf4-ink-2)' }}>“{v.opening_spoken_line}”</div>
                  <div style={{ fontSize: '0.76rem', color: 'var(--vf4-ice)' }}>Kapak önerisi: {v.cover_proposal?.style_tr} — {v.cover_proposal?.headline}</div>
                  <pre style={{ margin: 0, whiteSpace: 'pre-wrap', fontSize: '0.74rem', color: 'var(--vf4-ink-muted)', fontFamily: 'inherit' }}>{v.script_preview_tr}</pre>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {sub === 'reference' && (
        <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <h2 style={{ margin: 0, fontSize: '1.15rem' }}>Referans Video Stil & Ritim Analizi (Kopyalama Yok)</h2>
          <p style={{ margin: 0, fontSize: '0.86rem', color: 'var(--vf4-ink-2)' }}>
            Bir referans MP4 yükleyin; kesme ritmi, ortalama plan süresi, baskın 5 renk paleti ve önerilen yönetmen stili çıkarılır.
          </p>
          <input type="file" accept=".mp4,.mov,.mkv,.webm" onChange={handleRefFile} disabled={refBusy} />
          {refBusy && <div style={{ color: 'var(--vf4-ice)' }}>FFprobe + sahne ritmi + renk paleti analiz ediliyor...</div>}
          {refAnalysis && (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 12 }}>
              <div style={{ padding: 12, borderRadius: 12, border: '1px solid var(--vf4-border)' }}>
                <div style={{ fontSize: '0.76rem', color: 'var(--vf4-ink-2)' }}>Çözünürlük & Tempo</div>
                <strong style={{ fontSize: '1.05rem' }}>{refAnalysis.resolution} · {refAnalysis.fps} FPS</strong>
                <div style={{ fontSize: '0.8rem', marginTop: 4 }}>{refAnalysis.pace_profile_tr} (Ort. {refAnalysis.avg_shot_duration_sec} sn/plan)</div>
              </div>
              <div style={{ padding: 12, borderRadius: 12, border: '1px solid var(--vf4-border)' }}>
                <div style={{ fontSize: '0.76rem', color: 'var(--vf4-ink-2)' }}>Baskın Renk Paleti</div>
                <div style={{ display: 'flex', gap: 6, marginTop: 8 }}>
                  {(refAnalysis.color_palette || []).map((hex: string) => (
                    <div key={hex} style={{ width: 32, height: 32, borderRadius: 8, background: hex, border: '1px solid rgba(255,255,255,0.2)' }} title={hex} />
                  ))}
                </div>
              </div>
              <div style={{ padding: 12, borderRadius: 12, border: '1px solid var(--vf4-border)', fontSize: '0.78rem', color: 'var(--vf4-ok)' }}>
                {refAnalysis.ethics_note}
              </div>
            </div>
          )}
        </div>
      )}

      {drawerBundle && (
        <BundleCinemaDrawer
          bundle={drawerBundle}
          onClose={() => setDrawerBundle(null)}
          onUpdated={(updated) => {
            setDrawerBundle(updated);
            loadAll();
          }}
          notify={notify}
        />
      )}
    </div>
  );
};

/* ==========================================================================
   PROFİL & AYARLAR MERKEZİ (ALL PRESERVED FEATURES + COMMERCIAL 4.0 SETTINGS)
   ========================================================================== */
export const StudioProfileSettingsV4View: React.FC<{
  initialSection?: string;
  onOpenWizard: () => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ initialSection, onOpenWizard, notify }) => {
  const [sec, setSec] = useState(initialSection || 'defaults');
  const [prodDefaults, setProdDefaults] = useState<any | null>(null);
  const [prodOptions, setProdOptions] = useState<any | null>(null);
  const [voiceClones, setVoiceClones] = useState<any[]>([]);
  const [savingDefaults, setSavingDefaults] = useState(false);
  const [channels, setChannels] = useState<any[]>([]);
  const [activeChId, setActiveChId] = useState<string>('');
  const [brandKit, setBrandKit] = useState<any | null>(null);
  const [storage, setStorage] = useState<any | null>(null);
  const [cleanupPrev, setCleanupPrev] = useState<any | null>(null);
  const [license, setLicense] = useState<any | null>(null);
  const [telemetry, setTelemetry] = useState<any | null>(null);
  const [updates, setUpdates] = useState<any | null>(null);
  const [helpArticles, setHelpArticles] = useState<any[]>([]);
  const [helpQ, setHelpQ] = useState('');

  useEffect(() => {
    if (initialSection) setSec(initialSection);
  }, [initialSection]);

  useEffect(() => {
    if (sec === 'defaults') {
      Promise.allSettled([api.getProductionDefaults(), api.listVoiceClones(), api.getChannels()]).then(([dRes, vcRes, chRes]) => {
        if (dRes.status === 'fulfilled') {
          setProdDefaults(dRes.value.defaults);
          setProdOptions(dRes.value.options);
        }
        if (vcRes.status === 'fulfilled') setVoiceClones(vcRes.value.clones || vcRes.value.data || []);
        if (chRes.status === 'fulfilled') setChannels(chRes.value.data || []);
      });
    } else if (sec === 'brand') {
      api.getChannels().then((r) => {
        const list = r.data || [];
        setChannels(list);
        if (list[0] && !activeChId) setActiveChId(list[0].id);
      }).catch(() => {});
    } else if (sec === 'commercial') {
      Promise.allSettled([
        api.getStorageBreakdown(),
        api.getLicenseState(),
        api.getTelemetryPref(),
        api.getUpdatesManifest(),
      ]).then(([st, lic, tel, upd]) => {
        if (st.status === 'fulfilled') setStorage(st.value);
        if (lic.status === 'fulfilled') setLicense(lic.value);
        if (tel.status === 'fulfilled') setTelemetry(tel.value);
        if (upd.status === 'fulfilled') setUpdates(upd.value);
      });
    } else if (sec === 'help') {
      api.getHelpCenter(helpQ).then((r) => setHelpArticles(r.articles || [])).catch(() => {});
    }
  }, [sec, activeChId, helpQ]);

  const saveProductionDefaults = async () => {
    if (!prodDefaults || savingDefaults) return;
    setSavingDefaults(true);
    try {
      const res = await api.updateProductionDefaults(prodDefaults);
      setProdDefaults(res.defaults);
      notify('Varsayılan üretim ayarları kaydedildi — tüm yeni videolar bu ayarlarla başlayacak.', 'ok');
    } catch (err: any) {
      notify(err?.message || 'Varsayılan ayarlar kaydedilemedi', 'error');
    } finally {
      setSavingDefaults(false);
    }
  };

  useEffect(() => {
    if (sec === 'brand' && activeChId) {
      api.getChannelBrandKit(activeChId).then(setBrandKit).catch(() => {});
    }
  }, [sec, activeChId]);

  const saveBrandKit = async () => {
    if (!activeChId || !brandKit) return;
    try {
      const updated = await api.updateChannelBrandKit(activeChId, brandKit);
      setBrandKit(updated);
      notify('Kanal marka kiti izole olarak kaydedildi.', 'ok');
    } catch (err: any) {
      notify(err?.message || 'Kaydedilemedi', 'error');
    }
  };

  return (
    <div className="vf4-page" data-testid="vf4-settings-view">
      <div className="vf4-page-header">
        <div>
          <h1 className="vf4-page-title">Stüdyo Ayarları ve Ticari Merkez</h1>
          <p className="vf4-page-sub">Ses Stüdyosu, İzole Kanal Marka Kiti, Sistem Merkezi, Depolama/Taşıma, Lisans ve Yardım Merkezi.</p>
        </div>
        <button type="button" className="vf4-btn-glass sm" onClick={onOpenWizard}>İlk Açılış Sihirbazı</button>
      </div>

      <div className="vf4-pill-bar">
        {[
          ['defaults', 'Varsayılan Üretim Ayarları'],
          ['voice', 'Ses Stüdyosu (VoxCPM2)'],
          ['brand', 'Kanal Marka Kiti'],
          ['system', 'Sistem Merkezi'],
          ['commercial', 'Depolama, Taşıma & Lisans'],
          ['help', 'Yardım Merkezi'],
          ['advanced', 'Kanallar, Modeller, Ajanlar, Analitik & SBOM'],
        ].map(([k, lbl]) => (
          <button key={k} type="button" className={`vf4-pill ${sec === k ? 'active' : ''}`} onClick={() => setSec(k)}>
            {lbl}
          </button>
        ))}
      </div>

      {sec === 'defaults' && (
        <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 16 }} data-testid="vf4-production-defaults">
          <div>
            <h2 style={{ margin: 0, fontSize: '1.15rem' }}>Tüm Videolar İçin Varsayılan Üretim Ayarları</h2>
            <p style={{ margin: '4px 0 0', fontSize: '0.84rem', color: 'var(--vf4-ink-2)' }}>
              Burada belirlediğiniz ses motoru, klon ses, ses tonu, çözünürlük, süre, müzik ve altyazı ayarları Trend Radarı, Otomasyon ve + Yeni video formlarına otomatik uygulanır; isterseniz tekil video oluştururken her ayarı o videoya özel değiştirebilirsiniz.
            </p>
          </div>
          {prodDefaults && (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(250px, 1fr))', gap: 14 }}>
              <div>
                <label style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)' }}>Varsayılan Türkçe Ses Motoru</label>
                <select className="vf4-select" value={prodDefaults.voice_engine || 'voxcpm2'} onChange={(e) => setProdDefaults({ ...prodDefaults, voice_engine: e.target.value })}>
                  {(prodOptions?.voice_engines || [{ key: 'voxcpm2', label: 'VoxCPM2 48 kHz (Yerel GPU · Tek Ses Motoru)' }]).map((o: any) => (
                    <option key={o.key} value={o.key}>{o.label}</option>
                  ))}
                </select>
              </div>
              <div>
                <label style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)' }}>Voice Director Anlatım Tonu</label>
                <select className="vf4-select" value={prodDefaults.voice_variant || 'dramatik'} onChange={(e) => setProdDefaults({ ...prodDefaults, voice_variant: e.target.value })}>
                  {(prodOptions?.voice_variants || []).map((o: any) => (
                    <option key={o.key} value={o.key}>{o.label}</option>
                  ))}
                </select>
              </div>
              <div>
                <label style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)' }}>Varsayılan Tasarlanan Sesin (Opsiyonel)</label>
                <select className="vf4-select" value={prodDefaults.voice_profile_id || ''} onChange={(e) => setProdDefaults({ ...prodDefaults, voice_profile_id: e.target.value })}>
                  <option value="">VoxCPM2 Varsayılan Anlatıcı Kullan</option>
                  {voiceClones
                    .filter((c: any) => !c.revoked && (c.engine_name === 'voxcpm2' || c.source_kind === 'voice_design'))
                    .map((c: any) => (
                      <option key={c.id} value={c.id}>{c.display_name} ({c.engine_name})</option>
                    ))}
                </select>
              </div>
              <div>
                <label style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)' }}>Çözünürlük / Kalite Profili</label>
                <select className="vf4-select" value={prodDefaults.profile || 'final'} onChange={(e) => setProdDefaults({ ...prodDefaults, profile: e.target.value })}>
                  {(prodOptions?.profiles || []).map((o: any) => (
                    <option key={o.key} value={o.key}>{o.label}</option>
                  ))}
                </select>
              </div>
              <div>
                <label style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)' }}>Varsayılan Yönetmen Stili</label>
                <select className="vf4-select" value={prodDefaults.director_style || 'belgesel_sinema'} onChange={(e) => setProdDefaults({ ...prodDefaults, director_style: e.target.value })}>
                  {(prodOptions?.director_styles || []).map((o: any) => (
                    <option key={o.key} value={o.key}>{o.label}</option>
                  ))}
                </select>
              </div>
              <div>
                <label style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)' }}>Varsayılan Hedef Süre (sn)</label>
                <input
                  type="number"
                  min={15}
                  max={180}
                  className="vf4-input"
                  value={prodDefaults.target_duration_sec ?? 40}
                  onChange={(e) => setProdDefaults({ ...prodDefaults, target_duration_sec: Math.max(15, Math.min(180, Number(e.target.value) || 40)) })}
                />
              </div>
              <div>
                <label style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)' }}>Altyazı Stili</label>
                <select className="vf4-select" value={prodDefaults.subtitle_style || 'cinema_warm_highlight'} onChange={(e) => setProdDefaults({ ...prodDefaults, subtitle_style: e.target.value })}>
                  {(prodOptions?.subtitle_styles || []).map((o: any) => (
                    <option key={o.key} value={o.key}>{o.label}</option>
                  ))}
                </select>
              </div>
              <div>
                <label style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)' }}>Arka Plan Müzik Atmosferi</label>
                <select className="vf4-select" value={prodDefaults.music_mood || 'auto'} onChange={(e) => setProdDefaults({ ...prodDefaults, music_mood: e.target.value })}>
                  {(prodOptions?.music_moods || []).map((o: any) => (
                    <option key={o.key} value={o.key}>{o.label}</option>
                  ))}
                </select>
              </div>
              <div>
                <label style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)' }}>En-Boy Oranı</label>
                <select className="vf4-select" value={prodDefaults.aspect_ratio || '9:16'} onChange={(e) => setProdDefaults({ ...prodDefaults, aspect_ratio: e.target.value })}>
                  {(prodOptions?.aspect_ratios || []).map((o: any) => (
                    <option key={o.key} value={o.key}>{o.label}</option>
                  ))}
                </select>
              </div>
              <div>
                <label style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)' }}>Varsayılan Kanal</label>
                <select className="vf4-select" value={prodDefaults.channel_id || ''} onChange={(e) => setProdDefaults({ ...prodDefaults, channel_id: e.target.value })}>
                  <option value="">Otomatik / Seçimsiz</option>
                  {channels.map((c: any) => (
                    <option key={c.id} value={c.id}>{c.brand_name} ({c.locale})</option>
                  ))}
                </select>
              </div>
              <div style={{ gridColumn: '1 / -1', display: 'flex', justifyContent: 'flex-end', gap: 10, marginTop: 6 }}>
                <button type="button" className="vf4-btn-primary sm" disabled={savingDefaults} onClick={saveProductionDefaults} data-testid="save-defaults-btn">
                  {savingDefaults ? 'Kaydediliyor...' : 'Tüm Yeni Videolar İçin Varsayılan Kaydet'}
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {sec === 'voice' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
          <div className="vf4-glass-card">
            <VoiceCloningStudio3Panel notify={notify} />
          </div>
        </div>
      )}

      {sec === 'brand' && (
        <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
            <strong>Kanal Marka Kiti İzolasyonu</strong>
            <select className="vf4-select" style={{ width: 260 }} value={activeChId} onChange={(e) => setActiveChId(e.target.value)}>
              {channels.map((c) => (
                <option key={c.id} value={c.id}>{c.brand_name} ({c.locale})</option>
              ))}
            </select>
          </div>
          {brandKit && (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
              <div>
                <label style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>Marka Adı</label>
                <input className="vf4-input" value={brandKit.brand_name || ''} onChange={(e) => setBrandKit({ ...brandKit, brand_name: e.target.value })} />
              </div>
              <div>
                <label style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>Ana Vurgu Rengi</label>
                <input className="vf4-input" value={brandKit.primary_color || '#E5A94C'} onChange={(e) => setBrandKit({ ...brandKit, primary_color: e.target.value })} />
              </div>
              <div>
                <label style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>İkincil Vurgu Rengi</label>
                <input className="vf4-input" value={brandKit.accent_color || '#8ED8F8'} onChange={(e) => setBrandKit({ ...brandKit, accent_color: e.target.value })} />
              </div>
              <div>
                <label style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>Yasaklı Konular (virgülle)</label>
                <input
                  className="vf4-input"
                  value={(brandKit.forbidden_topics || []).join(', ')}
                  onChange={(e) => setBrandKit({ ...brandKit, forbidden_topics: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })}
                />
              </div>
              <div style={{ gridColumn: '1 / -1' }}>
                <button type="button" className="vf4-btn-primary sm" onClick={saveBrandKit}>İzole Marka Kitini Kaydet</button>
              </div>
            </div>
          )}
        </div>
      )}

      {sec === 'system' && (
        <div className="vf4-glass-card">
          <SystemCenterPanel notify={notify} />
        </div>
      )}

      {sec === 'commercial' && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: 18 }}>
          <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <h3 style={{ margin: 0, display: 'flex', alignItems: 'center', gap: 8 }}><HardDrive size={17} /> Depolama & Önizlemeli Temizlik</h3>
            {storage && (
              <>
                <div style={{ fontSize: '0.88rem' }}>Toplam Stüdyo Diski: <strong>{storage.total_mb} MB</strong></div>
                {(storage.buckets || []).map((b: any) => (
                  <div key={b.label} style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.8rem', color: 'var(--vf4-ink-2)' }}>
                    <span>{b.label}</span>
                    <span>{b.size_mb} MB</span>
                  </div>
                ))}
              </>
            )}
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 6 }}>
              <button
                type="button"
                className="vf4-btn-glass sm"
                onClick={async () => {
                  const p = await api.cleanupStorage({ include_tmp: true, execute_delete: false });
                  setCleanupPrev(p);
                }}
              >
                Temizlik Önizlemesi (Dry-Run)
              </button>
              <button
                type="button"
                className="vf4-btn-primary sm"
                onClick={async () => {
                  const res = await api.exportMigrationZip();
                  notify(`Sırsız PC taşıma arşivi oluşturuldu: ${res.filename} (SHA-256: ${res.sha256.slice(0, 12)})`, 'ok');
                }}
              >
                <Archive size={13} /> PC Taşıma Paketi (.zip)
              </button>
            </div>
            {cleanupPrev && (
              <div style={{ fontSize: '0.78rem', color: 'var(--vf4-ice)' }}>
                {cleanupPrev.candidate_count} geçici dosya ({cleanupPrev.reclaimable_mb} MB) · {cleanupPrev.note_tr}
              </div>
            )}
          </div>

          <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <h3 style={{ margin: 0, display: 'flex', alignItems: 'center', gap: 8 }}><Shield size={17} /> Lisans, Güncelleme & Telemetri</h3>
            {license && (
              <div style={{ fontSize: '0.82rem', color: 'var(--vf4-ink-2)' }}>
                <div>Sağlayıcı: <strong>{license.mode}</strong> · Çevrimdışı süre: {license.offline_grace_days} gün</div>
                <div style={{ marginTop: 4 }}>{license.honest_note_tr}</div>
              </div>
            )}
            {updates && (
              <div style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)' }}>
                Sürüm: <strong>{updates.current_version}</strong> · Geri alma rehberi: <code>{updates.rollback_guide}</code>
              </div>
            )}
            {telemetry && (
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 6 }}>
                <span style={{ fontSize: '0.82rem' }}>İsteğe bağlı telemetri (varsayılan kapalı)</span>
                <button
                  type="button"
                  className={`vf4-pill ${telemetry.enabled ? 'active' : ''}`}
                  onClick={async () => {
                    const next = await api.setTelemetryPref(!telemetry.enabled);
                    setTelemetry(next);
                  }}
                >
                  {telemetry.enabled ? 'Açık' : 'Kapalı'}
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {sec === 'help' && (
        <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <HelpCircle size={18} color="var(--vf4-ice)" />
            <input className="vf4-input" value={helpQ} onChange={(e) => setHelpQ(e.target.value)} placeholder="Yardım konularında ara..." />
          </div>
          {helpArticles.map((a) => (
            <div key={a.id} style={{ padding: 12, borderRadius: 12, border: '1px solid var(--vf4-border)' }}>
              <div className="vf4-eyebrow" style={{ fontSize: '0.68rem' }}>{a.category}</div>
              <strong style={{ display: 'block', marginTop: 3 }}>{a.title}</strong>
              <p style={{ margin: '6px 0 0', fontSize: '0.84rem', color: 'var(--vf4-ink-2)' }}>{a.body}</p>
            </div>
          ))}
        </div>
      )}

      {sec === 'advanced' && (
        <div className="vf4-glass-card">
          <UnifiedSettingsHub initialSubTab="models" notify={notify} />
        </div>
      )}
    </div>
  );
};
