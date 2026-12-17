import { useEffect, useRef, useState } from 'react';
import { Film, Layers, Sparkles, Volume2, Wand2 } from 'lucide-react';
import { api, apiRequest } from '../lib/api';
import type { NewVideoPrefill } from './NewVideoWizardPage';

interface Profile {
  id: string;
  display_name: string;
  revoked: boolean;
  consent_confirmed: boolean;
  engine_name: string;
  is_default?: boolean;
  expires_at_utc?: string;
}

type VisualStyle = '2d_motion' | '3d_blender' | 'ai_2_5d' | 'hybrid';
type SceneEngine = 'auto' | '2d_motion' | 'ai_2_5d' | '3d_blender';

interface Shot {
  narration: string;
  image_prompt: string;
  render_engine?: SceneEngine;
  template_2d?: string;
  on_screen_label?: string;
  emotion?: string;
  visual_data?: Record<string, unknown>;
}

const VISUAL_STYLES: Array<{
  id: VisualStyle;
  title: string;
  desc: string;
}> = [
  {
    id: '2d_motion',
    title: '2D Hareketli Grafik',
    desc: 'Bilgi kartları, harita rotası, karşılaştırma ve kronolojik sahneler',
  },
  {
    id: '3d_blender',
    title: '3D Blender Animasyon',
    desc: 'Yerel 3B sahne, kamera hareketi ve konuya özel hacimsel derinlik',
  },
  {
    id: 'ai_2_5d',
    title: 'AI Sinematik 2.5D',
    desc: 'SDXL-Turbo 9:16/16:9 yüksek çözünürlüklü kareler + derinlik paralaksı',
  },
  {
    id: 'hybrid',
    title: 'Hibrit (2D + 2.5D + 3D)',
    desc: 'Her sahnede anlatıma en uygun görsel motoru karma kullanır',
  },
];

const TEMPLATES_3D: Record<string, string> = {
  auto_topic: 'Otomatik (Konuya göre 3B sahne)',
  miniature_diorama: 'Minyatür diorama',
  mechanical_loop: 'Dişli mekanizması',
  planet_scale: 'Gezegen ölçekleri',
  marble_physics: 'Bilye hareketi',
  exploded_assembly: 'Parçalarına ayrılan mekanizma',
  robot_story: 'Robot sahnesi',
};

const TEMPLATES_2D: Array<{ id: string; label: string }> = [
  { id: 'news_brief', label: 'Haber Özeti Kartı' },
  { id: 'doc_highlight', label: 'Belge / Alıntı Vurgusu' },
  { id: 'comparison_ab', label: 'A vs B Karşılaştırma' },
  { id: 'myth_vs_fact', label: 'Yanılgı vs Gerçek' },
  { id: 'map_zoom', label: 'Harita / Konum Odağı' },
  { id: 'countdown_top5', label: 'Adım / Sıralama Kartı' },
  { id: 'biography_card', label: 'Kişi / Biyografi Kartı' },
];

const BUILTIN_VOICES: Array<{ id: string; label: string }> = [
  { id: 'builtin:tr_voxcpm2_belgesel_erkek', label: 'VoxCPM2 · Belgesel Erkek (Kilitli Referans)' },
  { id: 'builtin:tr_voxcpm2_hikaye_kadin', label: 'VoxCPM2 · Hikâye Kadın (Kilitli Referans)' },
  { id: 'builtin:tr_voxcpm2_sinema_gerilim', label: 'VoxCPM2 · Sinema Gerilim (Kilitli Referans)' },
  { id: 'builtin:tr_voxcpm2_podcast_samimi', label: 'VoxCPM2 · Sıcak Podcast Anlatıcı (Kilitli Referans)' },
];

export function TopicVideo({
  onQueued,
  prefill,
}: {
  onQueued: (id: string) => void;
  prefill?: NewVideoPrefill | null;
}) {
  const [topic, setTopic] = useState('');
  const [context, setContext] = useState('');
  const [enrichedContext, setEnrichedContext] = useState('');
  const [angle, setAngle] = useState('');
  const [style, setStyle] = useState<VisualStyle | ''>('');
  const [template3d, setTemplate3d] = useState('auto_topic');
  const [aspectRatio, setAspectRatio] = useState<'9:16' | '16:9'>('9:16');
  const [sceneCount, setSceneCount] = useState(5);

  const [hooks, setHooks] = useState<string[]>([]);
  const [hook, setHook] = useState('');
  const [shots, setShots] = useState<Shot[]>([]);
  const [planModel, setPlanModel] = useState('');

  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [voice, setVoice] = useState('builtin:tr_voxcpm2_belgesel_erkek');
  const [delivery, setDelivery] = useState('merak');
  const [useMoneyPrinter, setUseMoneyPrinter] = useState(false);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [preview, setPreview] = useState<{ url: string; key: string } | null>(null);
  const requestKey = useRef('');

  const previewKey = JSON.stringify([voice, delivery, hook.trim()]);

  function resetPlan() {
    setShots([]);
    setHooks([]);
    setHook('');
    setEnrichedContext('');
    setPlanModel('');
    requestKey.current = '';
    setError('');
  }

  useEffect(() => {
    resetPlan();
    if (prefill?.title) {
      setTopic(prefill.title || '');
      setContext(prefill.summary || '');
      setAngle(prefill.selectedHook || '');
    }
  }, [prefill]);

  useEffect(() => {
    let alive = true;
    api
      .listVoiceClones()
      .then((result) => {
        if (!alive) return;
        const active = (result?.profiles || []).filter(
          (p: Profile) =>
            !p.revoked &&
            p.consent_confirmed &&
            p.engine_name === 'voxcpm2' &&
            (!p.expires_at_utc || Date.parse(p.expires_at_utc) > Date.now()),
        );
        setProfiles(active);
        const defProf = active.find((p: Profile) => p.is_default);
        if (defProf) setVoice(defProf.id);
      })
      .catch(() => {
        // Built-in VoxCPM2 voices remain available even if custom profile list is empty
      });
    return () => {
      alive = false;
    };
  }, []);

  const brief = {
    topic: topic.trim(),
    context,
    angle,
    visual_style: style || '2d_motion',
    template: template3d,
    scene_count: sceneCount,
    aspect_ratio: aspectRatio,
  };

  async function prepare() {
    if (!style || topic.trim().length < 3) return;
    setBusy(true);
    setError('');
    requestKey.current = '';
    try {
      const res = await apiRequest('/api/v1/factory/pro/editorial-plan', {
        method: 'POST',
        body: JSON.stringify(brief),
        signal:
          typeof AbortSignal !== 'undefined' && typeof (AbortSignal as any).timeout === 'function'
            ? (AbortSignal as any).timeout(210000)
            : undefined,
      });
      setShots(res.scenes || []);
      setHooks(res.hooks || []);
      setEnrichedContext(res.enriched_context || '');
      setPlanModel(res.model_used || 'Gemma-4-12B-it-GGUF');
      const preHook = prefill?.selectedHook && angle === prefill.selectedHook ? angle : (res.hooks || [])[0] || '';
      setHook(preHook);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Açılış kancaları ve sahne planı hazırlanamadı.');
    } finally {
      setBusy(false);
    }
  }

  async function listen() {
    if (!voice || !delivery || hook.trim().length < 4) return;
    setBusy(true);
    setError('');
    setPreview(null);
    try {
      const reference = delivery === 'reference';
      const result = await apiRequest('/api/v1/voice/director/synthesize', {
        method: 'POST',
        body: JSON.stringify({
          text: hook.trim(),
          voice_profile_id: voice,
          engine: 'voxcpm2',
          broadcast_master: false,
          genre: reference ? 'educational' : 'selected_delivery',
          emotion: reference ? 'dogal_anlatici' : delivery,
        }),
        signal:
          typeof AbortSignal !== 'undefined' && typeof (AbortSignal as any).timeout === 'function'
            ? (AbortSignal as any).timeout(120000)
            : undefined,
      });
      setPreview({ url: result.audio_url, key: previewKey });
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Ses önizlemesi hazırlanamadı.');
    } finally {
      setBusy(false);
    }
  }

  async function produce() {
    if (!style || !voice || !delivery || hook.trim().length < 4 || shots.length < 4) return;
    setBusy(true);
    setError('');
    try {
      requestKey.current ||= crypto.randomUUID();
      const job = await apiRequest('/api/v1/factory/pro/render-hybrid-video', {
        method: 'POST',
        headers: { 'Idempotency-Key': requestKey.current },
        body: JSON.stringify({
          topic_title: brief.topic,
          studio_voice_profile_id: voice,
          approved_plan: {
            ...brief,
            visual_style: style,
            delivery,
            hook: hook.trim(),
            scenes: shots,
            use_moneyprinter: useMoneyPrinter,
            confirmed: true,
          },
        }),
      });
      requestKey.current = '';
      onQueued(job.job_id);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Üretim başlatılamadı.');
    } finally {
      setBusy(false);
    }
  }

  function editShot(index: number, patch: Partial<Shot>) {
    requestKey.current = '';
    setShots((old) => old.map((s, i) => (i === index ? { ...s, ...patch } : s)));
  }

  const allScenesValid =
    shots.length >= 4 && shots.every((s) => s.narration.trim().length >= 4 && s.image_prompt.trim().length >= 4);

  return (
    <section aria-label="Konudan video" className="ap5-card" style={{ padding: 22, marginBottom: 18 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10, marginBottom: 14 }}>
        <div>
          <h2 style={{ margin: 0, display: 'flex', alignItems: 'center', gap: 8 }}>
            <Wand2 size={18} aria-hidden="true" />
            <span>Konudan Video · Ön Onaylı Plan</span>
          </h2>
          <p style={{ margin: '4px 0 0', fontSize: 13, color: 'var(--vf4-ink-2)' }}>
            Görsel biçimi (2D / 3D / 2.5D / Hibrit), kancayı ve sahne metinlerini onaylamadan görsel üretim başlamaz.
          </p>
        </div>
        {planModel && (
          <span className="vf4-pill active" style={{ fontSize: 12 }}>
            {planModel}
          </span>
        )}
      </div>

      <fieldset disabled={busy} style={{ border: 0, padding: 0, display: 'grid', gap: 14 }}>
        {/* ADIM 1: KONU VE GÖRSEL BİÇİM SEÇİMİ */}
        <div style={{ display: 'grid', gap: 10 }}>
          <label htmlFor="topic-film" style={{ fontWeight: 600 }}>
            1. Video konusu
          </label>
          <input
            id="topic-film"
            className="vf4-input"
            maxLength={180}
            value={topic}
            placeholder="Örn: STM NETA akdenizde batık uçağı nasıl görüntüledi?"
            onChange={(e) => {
              resetPlan();
              setTopic(e.target.value);
            }}
          />

          <label htmlFor="topic-context" style={{ fontWeight: 600 }}>
            Kaynak özeti veya somut ayrıntılar (isteğe bağlı — boş bırakırsan Wikipedia ile zenginleştirilir)
          </label>
          <textarea
            id="topic-context"
            className="vf4-input"
            rows={3}
            maxLength={2500}
            value={context}
            placeholder="Tarih, olay özeti, teknik ayrıntılar veya haber metnini yapıştırabilirsiniz..."
            onChange={(e) => {
              resetPlan();
              setContext(e.target.value);
            }}
          />

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 160px 140px', gap: 10 }}>
            <div>
              <label htmlFor="topic-angle" style={{ fontSize: 13, color: 'var(--vf4-ink-2)' }}>
                Odak soru veya anlatım açısı (isteğe bağlı)
              </label>
              <input
                id="topic-angle"
                className="vf4-input"
                maxLength={450}
                value={angle}
                placeholder="Örn: Otonom araç bunu nasıl başardı?"
                onChange={(e) => {
                  resetPlan();
                  setAngle(e.target.value);
                }}
              />
            </div>
            <div>
              <label htmlFor="topic-aspect" style={{ fontSize: 13, color: 'var(--vf4-ink-2)' }}>
                Ekran oranı
              </label>
              <select
                id="topic-aspect"
                className="vf4-select"
                value={aspectRatio}
                onChange={(e) => {
                  resetPlan();
                  setAspectRatio(e.target.value as '9:16' | '16:9');
                }}
              >
                <option value="9:16">9:16 Dikey (Shorts/Reels)</option>
                <option value="16:9">16:9 Yatay (YouTube)</option>
              </select>
            </div>
            <div>
              <label htmlFor="topic-scenes-count" style={{ fontSize: 13, color: 'var(--vf4-ink-2)' }}>
                Sahne sayısı
              </label>
              <select
                id="topic-scenes-count"
                className="vf4-select"
                value={sceneCount}
                onChange={(e) => {
                  resetPlan();
                  setSceneCount(Number(e.target.value));
                }}
              >
                <option value={4}>4 Sahne (~30 sn)</option>
                <option value={5}>5 Sahne (~40 sn)</option>
                <option value={6}>6 Sahne (~48 sn)</option>
              </select>
            </div>
          </div>

          <div role="radiogroup" aria-label="Videonun görsel biçimi" style={{ display: 'grid', gap: 8 }}>
            <div style={{ fontWeight: 600 }}>2. Nasıl bir video üretilsin? (Görsel biçimi seçin)</div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))', gap: 10 }}>
              {VISUAL_STYLES.map((vs) => {
                const active = style === vs.id;
                return (
                  <button
                    key={vs.id}
                    type="button"
                    role="radio"
                    aria-checked={active}
                    className={`vf4-selectable-row ${active ? 'selected' : ''}`}
                    style={{ textAlign: 'left', padding: 12, display: 'grid', gap: 4 }}
                    onClick={() => {
                      resetPlan();
                      setStyle(vs.id);
                    }}
                  >
                    <strong style={{ fontSize: 14, display: 'flex', alignItems: 'center', gap: 6 }}>
                      {vs.id === '3d_blender' ? <Layers size={14} aria-hidden="true" /> : <Film size={14} aria-hidden="true" />}
                      <span>{vs.title}</span>
                    </strong>
                    <span style={{ fontSize: 12.5, color: 'var(--vf4-ink-2)', lineHeight: 1.35 }}>{vs.desc}</span>
                  </button>
                );
              })}
            </div>
          </div>

          {(style === '3d_blender' || style === 'hybrid') && (
            <label style={{ display: 'grid', gap: 5 }}>
              <span style={{ fontSize: 13, fontWeight: 600 }}>3D Blender Sahne Şablonu</span>
              <select
                className="vf4-select"
                value={template3d}
                onChange={(e) => {
                  resetPlan();
                  setTemplate3d(e.target.value);
                }}
              >
                {Object.entries(TEMPLATES_3D).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
          )}

          <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
            <button
              type="button"
              className="ap5-btn primary"
              disabled={!style || topic.trim().length < 3}
              onClick={prepare}
            >
              <Sparkles size={15} aria-hidden="true" />
              <span>
                {busy
                  ? 'Yerel AI derin senaryo ve 5 kanca yazıyor...'
                  : shots.length
                    ? 'Planı ve Kancaları Yeniden Oluştur'
                    : 'Açılış Kancalarını ve Sahne Planını Hazırla'}
              </span>
            </button>
            {!style && (
              <span style={{ fontSize: 12.5, color: 'var(--vf4-amber)' }}>
                Devam etmek için yukarıdan video görsel biçimini seçin (2D / 3D / 2.5D / Hibrit).
              </span>
            )}
          </div>
        </div>

        {/* ADIM 2 & 3: KANCA, SAHNE DÜZENLEME VE SON ONAY */}
        {shots.length > 0 && (
          <div style={{ display: 'grid', gap: 14, borderTop: '1px solid var(--vf4-border)', paddingTop: 16 }}>
            {enrichedContext && (
              <div className="vf4-glass-card" style={{ padding: 12, fontSize: 12.5, color: 'var(--vf4-ink-2)' }}>
                <strong>Kullanılan Kaynak Bağlamı:</strong> {enrichedContext.slice(0, 320)}
                {enrichedContext.length > 320 ? '…' : ''}
              </div>
            )}

            <div style={{ display: 'grid', gap: 8 }}>
              <h3 style={{ margin: 0 }}>3. Açılış kancası seç veya düzenle ({hooks.length} seçenek)</h3>
              <div style={{ display: 'grid', gap: 6 }}>
                {hooks.map((h, i) => (
                  <button
                    key={`${h}_${i}`}
                    type="button"
                    className={`vf4-selectable-row ${hook.trim() === h.trim() ? 'selected' : ''}`}
                    style={{ textAlign: 'left', padding: '9px 12px', fontSize: 13.5 }}
                    onClick={() => {
                      setHook(h);
                      requestKey.current = '';
                    }}
                  >
                    {h}
                  </button>
                ))}
              </div>
              <label style={{ display: 'grid', gap: 4 }}>
                <span style={{ fontSize: 13, fontWeight: 600 }}>Videonun ilk cümlesi (düzenlenebilir)</span>
                <textarea
                  className="vf4-input"
                  rows={2}
                  maxLength={300}
                  value={hook}
                  onChange={(e) => {
                    setHook(e.target.value);
                    requestKey.current = '';
                  }}
                />
              </label>
            </div>

            <div style={{ display: 'grid', gap: 10 }}>
              <h3 style={{ margin: 0 }}>4. Sahne planı & görsel motor seçimi ({shots.length} sahne)</h3>
              {shots.map((s, i) => {
                const effSceneEng = s.render_engine || (style as SceneEngine) || 'auto';
                const show2dOpts = effSceneEng === '2d_motion' || (effSceneEng === 'auto' && style === '2d_motion');
                return (
                  <fieldset
                    key={i}
                    className="vf4-glass-card"
                    style={{ padding: 14, display: 'grid', gap: 8, margin: 0 }}
                  >
                    <legend style={{ fontWeight: 650, fontSize: 13.5, padding: '0 6px' }}>Sahne {i + 1}</legend>
                    <div style={{ display: 'grid', gridTemplateColumns: show2dOpts ? '1fr 1fr 1fr' : '1fr 1fr', gap: 8 }}>
                      <label style={{ display: 'grid', gap: 4 }}>
                        <span style={{ fontSize: 12, color: 'var(--vf4-ink-2)' }}>Sahne Motoru</span>
                        <select
                          className="vf4-select"
                          value={effSceneEng}
                          onChange={(e) => editShot(i, { render_engine: e.target.value as SceneEngine })}
                        >
                          <option value="2d_motion">2D Hareketli Grafik</option>
                          <option value="ai_2_5d">AI Sinematik 2.5D</option>
                          <option value="3d_blender">3D Blender Animasyon</option>
                          <option value="auto">Ana Seçimle Otomatik</option>
                        </select>
                      </label>
                      {show2dOpts && (
                        <label style={{ display: 'grid', gap: 4 }}>
                          <span style={{ fontSize: 12, color: 'var(--vf4-ink-2)' }}>2D Grafik Şablonu</span>
                          <select
                            className="vf4-select"
                            value={s.template_2d || 'news_brief'}
                            onChange={(e) => editShot(i, { template_2d: e.target.value })}
                          >
                            {TEMPLATES_2D.map((t2) => (
                              <option key={t2.id} value={t2.id}>
                                {t2.label}
                              </option>
                            ))}
                          </select>
                        </label>
                      )}
                      <label style={{ display: 'grid', gap: 4 }}>
                        <span style={{ fontSize: 12, color: 'var(--vf4-ink-2)' }}>Kısa Ekran Etiketi</span>
                        <input
                          className="vf4-input"
                          maxLength={60}
                          value={s.on_screen_label || ''}
                          onChange={(e) => editShot(i, { on_screen_label: e.target.value })}
                        />
                      </label>
                    </div>
                    <label style={{ display: 'grid', gap: 4 }}>
                      <span style={{ fontSize: 12, color: 'var(--vf4-ink-2)' }}>Türkçe Anlatım Metni</span>
                      <textarea
                        className="vf4-input"
                        rows={2}
                        maxLength={450}
                        value={s.narration}
                        onChange={(e) => editShot(i, { narration: e.target.value })}
                      />
                    </label>
                    <label style={{ display: 'grid', gap: 4 }}>
                      <span style={{ fontSize: 12, color: 'var(--vf4-ink-2)' }}>Görsel Sahne Tarifi (2.5D / 3D için)</span>
                      <textarea
                        className="vf4-input"
                        rows={2}
                        maxLength={1000}
                        value={s.image_prompt}
                        onChange={(e) => editShot(i, { image_prompt: e.target.value })}
                      />
                    </label>
                  </fieldset>
                );
              })}
            </div>

            {/* ADIM 5: SES, DUYGU VE KESİN ONAY */}
            <div style={{ display: 'grid', gap: 10, borderTop: '1px solid var(--vf4-border)', paddingTop: 14 }}>
              <h3 style={{ margin: 0 }}>5. VoxCPM2 seslendirme ve son onay</h3>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                <label style={{ display: 'grid', gap: 4 }}>
                  <span style={{ fontSize: 13, fontWeight: 600 }}>Anlatıcı Profili (VoxCPM2)</span>
                  <select
                    id="topic-film-profile"
                    className="vf4-select"
                    value={voice}
                    onChange={(e) => {
                      setVoice(e.target.value);
                      requestKey.current = '';
                    }}
                  >
                    {profiles.length > 0 && (
                      <optgroup label="Özel VoxCPM2 Profilleriniz">
                        {profiles.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.display_name}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    <optgroup label="Yerleşik Kilitli Referans Sesler">
                      {BUILTIN_VOICES.map((bv) => (
                        <option key={bv.id} value={bv.id}>
                          {bv.label}
                        </option>
                      ))}
                    </optgroup>
                  </select>
                </label>

                <label style={{ display: 'grid', gap: 4 }}>
                  <span style={{ fontSize: 13, fontWeight: 600 }}>Seslendirme Duygusu</span>
                  <select
                    id="topic-delivery"
                    className="vf4-select"
                    value={delivery}
                    onChange={(e) => {
                      setDelivery(e.target.value);
                      requestKey.current = '';
                    }}
                  >
                    <option value="merak">Meraklı ve Sürükleyici</option>
                    <option value="reference">Ses profilinin kendi anlatımı</option>
                    <option value="sakin_aciklama">Sakin ve Açıklayıcı</option>
                    <option value="gizem">Gizemli</option>
                    <option value="sicak_samimi">Sıcak ve Samimi</option>
                    <option value="gerilim">Gerilimli</option>
                    <option value="heyecan">Heyecanlı</option>
                    <option value="uzgunluk">Hüzünlü</option>
                    <option value="mizah">Neşeli ve Esprili</option>
                  </select>
                </label>
              </div>

              <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5, color: 'var(--vf4-ink-2)' }}>
                <input
                  type="checkbox"
                  checked={useMoneyPrinter}
                  onChange={(e) => {
                    setUseMoneyPrinter(e.target.checked);
                    requestKey.current = '';
                  }}
                />
                <span>Son montajda MoneyPrinterTurbo eklentisini de çalıştır (isteğe bağlı)</span>
              </label>

              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
                <button
                  type="button"
                  className="ap5-btn"
                  disabled={!voice || !delivery || hook.trim().length < 4}
                  onClick={listen}
                >
                  <Volume2 size={15} aria-hidden="true" />
                  <span>Açılışı Bu Sesle Dinle</span>
                </button>
                <button
                  type="button"
                  className="ap5-btn primary"
                  disabled={!style || !voice || !delivery || hook.trim().length < 4 || !allScenesValid}
                  onClick={produce}
                >
                  <span>Planı Onayla ve Üretimi Başlat</span>
                </button>
              </div>

              {preview?.key === previewKey && (
                <audio aria-label="Seslendirme önizlemesi" controls src={preview.url} style={{ width: '100%' }} />
              )}
            </div>
          </div>
        )}

        {error && (
          <p role="alert" style={{ color: 'var(--vf4-rose, #ff6b6b)', margin: 0, fontWeight: 500 }}>
            {error}
          </p>
        )}
      </fieldset>
    </section>
  );
}
