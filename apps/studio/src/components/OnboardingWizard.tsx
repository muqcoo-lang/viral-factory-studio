import React, { useEffect, useState } from 'react';
import { CheckCircle2, AlertTriangle, X } from 'lucide-react';
import { api } from '../lib/api';

interface Props {
  open: boolean;
  onClose: () => void;
  onCreatedSample: (productionId: string) => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}

const STEPS = [
  'Sistem Teşhisi',
  'Depolama',
  'Lemonade Modeli',
  'Üretim Profili',
  'Marka & Kanal',
  'Yayın Güvenliği',
  'Sosyal Hesaplar (Opsiyonel)',
  'İlk Örnek Video',
];

export const OnboardingWizard: React.FC<Props> = ({ open, onClose, onCreatedSample, notify }) => {
  const [step, setStep] = useState(0);
  const [diag, setDiag] = useState<any>(null);
  const [models, setModels] = useState<any[]>([]);
  const [profile, setProfile] = useState<'preview' | 'balanced' | 'premium'>('balanced');
  const [template, setTemplate] = useState('mechanical_loop');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    api.startCheck().then(setDiag).catch(() => {});
    api.getModels().then((r) => setModels(r.data || [])).catch(() => {});
  }, [open]);

  if (!open) return null;

  const finishWizard = async (launchSample: boolean) => {
    setBusy(true);
    try {
      await api.patchSetting('system.onboarding', { completed: true, current_step: STEPS.length });
      if (launchSample) {
        const res = await api.createProduction({
          title: 'Kinetic Brass Escapement — İlk Stüdyo Testi',
          brief_text: 'İlk 2 saniyede dönen pirinç dişli mekanizmasıyla açılan, kusursuz 20 saniyelik 3D döngü.',
          template_name: template,
          engine_type: 'blender_3d',
          render_profile: profile,
          target_duration_sec: 16,
          seed: 108,
          use_llm: true,
          voice_mode: 'non_verbal',
        });
        notify('Örnek yerel video üretimi kuyruğa alındı!', 'ok');
        onCreatedSample(res.production.id);
      } else {
        notify('Kurulum sihirbazı tamamlandı. Taslak modu etkin.', 'ok');
      }
      onClose();
    } catch (e: any) {
      notify(e.message, 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="İlk Kurulum Sihirbazı">
      <div className="modal-card stack-md">
        <div className="row-between">
          <div>
            <h2 style={{ margin: 0, fontSize: 18 }}>Viral Factory AI Studio — Kurulum Sihirbazı</h2>
            <p style={{ margin: '4px 0 0', color: 'var(--text-secondary)', fontSize: 13 }}>
              Adım {step + 1} / {STEPS.length}: {STEPS[step]} (Harici hesap bağlamadan tamamlanabilir)
            </p>
          </div>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Kapat">
            <X size={16} />
          </button>
        </div>

        <div className="meter-track">
          <div className="meter-fill" style={{ width: `${((step + 1) / STEPS.length) * 100}%` }} />
        </div>

        {step === 0 && (
          <div className="stack-sm">
            <p style={{ margin: 0, color: 'var(--text-secondary)' }}>
              Yerel motorlar, PostgreSQL 17, Lemonade Server, Blender 4.5 LTS ve FFmpeg durumu canlı denetleniyor.
            </p>
            {(diag?.checks || []).map((c: any) => (
              <div key={c.name} className="row-between panel" style={{ padding: '10px 14px' }}>
                <div className="row">
                  {c.ok ? <CheckCircle2 size={16} color="var(--ok)" /> : <AlertTriangle size={16} color="var(--warn)" />}
                  <strong>{c.name}</strong>
                </div>
                <span className={`badge ${c.ok ? 'badge-ok' : 'badge-warn'}`}>{c.ok ? 'HAZIR' : 'KONTROL'}</span>
              </div>
            ))}
          </div>
        )}

        {step === 1 && (
          <div className="stack-sm">
            <p style={{ margin: 0 }}>
              Uygulama veritabanı ve DPAPI şifreli sırlar NTFS üzerinde <span className="mono">%LOCALAPPDATA%\ViralFactoryAI</span> altında izole saklanır.
            </p>
            <div className="notice">
              <span>
                Mevcut C: disk boş alanı: <strong>{diag?.resources?.app_disk_free_gb ?? '—'} GB</strong> · Medya deposunu dilediğiniz zaman Sistem ve Güvenlik ekranından E: diskine taşıyabilirsiniz.
              </span>
            </div>
          </div>
        )}

        {step === 2 && (
          <div className="stack-sm">
            <p style={{ margin: 0 }}>Mevcut Lemonade Server (127.0.0.1:13305) kurulumunuz korunmuştur. Bulut yönlendirmesi kapalıdır.</p>
            {models.map((m) => (
              <div key={m.id} className="row-between panel" style={{ padding: '10px 14px' }}>
                <div>
                  <strong>{m.id}</strong>
                  <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                    {m.size_gb} GB · {m.supports_vision ? 'Görsel (VLM)' : 'Metin / JSON'} · {m.license_name || 'Yerel'}
                  </div>
                </div>
                <span className={`badge ${m.downloaded ? 'badge-ok' : 'badge-neutral'}`}>
                  {m.downloaded ? 'İndirildi' : 'İsteğe Bağlı'}
                </span>
              </div>
            ))}
          </div>
        )}

        {step === 3 && (
          <div className="stack-sm">
            <label style={{ fontWeight: 600 }}>RTX 3060 Ti (8 GB VRAM) Varsayılan Render Profili</label>
            <div className="grid-3">
              {([
                ['preview', 'Preview (360x640)', 'Hızlı prototip ve kare kontrolü'],
                ['balanced', 'Balanced (1080x1920 EEVEE)', 'Önerilen günlük 9:16 üretim profili'],
                ['premium', 'Premium (1080x1920 Yüksek)', 'Yüksek örnekleme ve seçici Cycles'],
              ] as const).map(([val, label, desc]) => (
                <button
                  type="button"
                  key={val}
                  className="panel"
                  style={{
                    textAlign: 'left',
                    cursor: 'pointer',
                    borderColor: profile === val ? 'var(--accent)' : undefined,
                  }}
                  onClick={() => setProfile(val)}
                >
                  <strong>{label}</strong>
                  <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginTop: 4 }}>{desc}</div>
                </button>
              ))}
            </div>
          </div>
        )}

        {step === 4 && (
          <div className="stack-sm">
            <p style={{ margin: 0 }}>
              Varsayılan kanal profili <strong>Kinetic Atelier Shorts</strong> (dünya geneli, konuşmasız/opsiyonel İngilizce, 15–35 sn özgün 3D/2D, günde 1 taslak, saat dilimi Europe/Istanbul) oluşturuldu. Marka ve Kanallar ekranından dilediğiniz gibi özelleştirebilirsiniz.
            </p>
          </div>
        )}

        {step === 5 && (
          <div className="notice notice-warn">
            <AlertTriangle size={18} />
            <div>
              <strong>Canlı Yayın Varsayılan Olarak Kapalıdır (LOCAL_DRAFT)</strong>
              <div style={{ marginTop: 4 }}>
                Global Yayın Kilidi (Kill Switch) aktiftir. Hiçbir video onayınız ve bağlı hesabınız olmadan dış platformlara gönderilmez.
              </div>
            </div>
          </div>
        )}

        {step === 6 && (
          <div className="stack-sm">
            <p style={{ margin: 0 }}>
              YouTube Shorts, Instagram Reels ve TikTok bağlantıları tamamen isteğe bağlıdır. Şu an hesap bağlamadan yerel 3D/2D üretim, QC ve TikTok Export Merkezi özelliklerini tam kapasite kullanabilirsiniz.
            </p>
          </div>
        )}

        {step === 7 && (
          <div className="stack-sm">
            <div className="field">
              <label htmlFor="wiz-template">Örnek 3D Şablon Seçimi</label>
              <select
                id="wiz-template"
                className="select"
                value={template}
                onChange={(e) => setTemplate(e.target.value)}
              >
                <option value="mechanical_loop">Mekanik Sonsuz Döngü (3D)</option>
                <option value="marble_physics">Mermer Fizik Zinciri (3D)</option>
                <option value="planet_scale">Gezegen Boyut Karşılaştırması (3D)</option>
                <option value="miniature_diorama">Minyatür Diorama (3D)</option>
                <option value="robot_story">Özgün Robot Kısa Hikâyesi (3D)</option>
                <option value="exploded_assembly">Patlatılmış Mühendislik Montajı (3D)</option>
              </select>
            </div>
            <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: 13 }}>
              Aşağıdaki düğmeyle sihirbazı bitirebilir veya ilk gerçek yerel MP4 üretiminizi hemen başlatabilirsiniz.
            </p>
          </div>
        )}

        <div className="row-between" style={{ paddingTop: 8, borderTop: '1px solid var(--border-subtle)' }}>
          <button type="button" className="btn" disabled={step === 0} onClick={() => setStep((s) => s - 1)}>
            Geri
          </button>
          <div className="row">
            {step < STEPS.length - 1 ? (
              <button type="button" className="btn btn-primary" onClick={() => setStep((s) => s + 1)}>
                Devam Et
              </button>
            ) : (
              <>
                <button type="button" className="btn" disabled={busy} onClick={() => finishWizard(false)}>
                  Sadece Tamamla
                </button>
                <button type="button" className="btn btn-primary" disabled={busy} onClick={() => finishWizard(true)}>
                  Tamamla ve Gerçek Video Üret
                </button>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
