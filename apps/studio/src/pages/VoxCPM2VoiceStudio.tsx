import React, { useCallback, useEffect, useState } from 'react';
import {
  Check,
  Play,
  RefreshCw,
  Shuffle,
  Sliders,
  Sparkles,
  Trash2,
  Volume2,
} from 'lucide-react';
import { VoiceCapture } from './VoiceCapture';
import { api } from '../lib/api';

type NotifyFn = (msg: string, tone?: 'ok' | 'error' | 'info') => void;

const BUILTIN_VOXCPM2_VOICES = [
  {
    id: 'tr_voxcpm2_belgesel_erkek',
    label: 'Kaan Belgesel — Derin Erkek Anlatıcı (48 kHz)',
  },
  {
    id: 'tr_voxcpm2_hikaye_kadin',
    label: 'Selin Hikâye — Duygulu Kadın Anlatıcı (48 kHz)',
  },
  {
    id: 'tr_voxcpm2_sinema_gerilim',
    label: 'Sinematik Gerilim — Koyu Dramatik Ses (48 kHz)',
  },
  {
    id: 'tr_voxcpm2_podcast_samimi',
    label: 'Ece Samimi — Sıcak Podcast & Sosyal Medya (48 kHz)',
  },
];

const DESIGN_EMOTIONS = [
  { id: 'dogal_anlatici', label: 'Doğal Anlatıcı' },
  { id: 'merak', label: 'Merak' },
  { id: 'gizem', label: 'Gizem' },
  { id: 'gerilim', label: 'Gerilim' },
  { id: 'heyecanli', label: 'Heyecanlı' },
  { id: 'hayranlik', label: 'Hayranlık' },
  { id: 'sicak_samimi', label: 'Sıcak & Samimi' },
  { id: 'kararli', label: 'Kararlı' },
  { id: 'korku_fisilti', label: 'Fısıltı' },
  { id: 'uzgunluk', label: 'Hüzün' },
];

const MASTER_PRESETS: Array<{ id: 'broadcast_doc' | 'intimate_story' | 'raw'; label: string }> = [
  { id: 'broadcast_doc', label: 'Yayın / Belgesel' },
  { id: 'intimate_story', label: 'Hikâye / Samimi' },
  { id: 'raw', label: 'Ham / Limiter' },
];

const DESIGN_TEMPLATES = [
  {
    btn: 'Derin Erkek Belgesel',
    name: 'Kaan Belgesel',
    prompt: 'Derin, tok, sıcak erkek belgesel anlatıcısı, net stüdyo mikrofonu',
    emotion: 'dogal_anlatici',
  },
  {
    btn: 'Sinematik Gerilim',
    name: 'Sinematik Gerilim',
    prompt: 'Kalın, sakin ve gerilimli erkek anlatıcı, gizemli sinematik fısıltı tonu',
    emotion: 'gerilim',
  },
  {
    btn: 'Duygulu Kadın Hikâye',
    name: 'Selin Hikâye',
    prompt: 'Sıcak, duygulu, karizmatik genç kadın hikâye anlatıcısı, berrak stüdyo sesi',
    emotion: 'merak',
  },
  {
    btn: 'Enerjik Shorts',
    name: 'Dinamik Shorts',
    prompt: 'Hızlı, enerjik, heyecanlı genç anlatıcı, yüksek tempolu kısa video tonu',
    emotion: 'heyecanli',
  },
  {
    btn: 'Sıcak Podcast',
    name: 'Ece Podcast',
    prompt: 'Samimi, doğal, yumuşak genç kadın podcast sunucusu',
    emotion: 'sicak_samimi',
  },
];

export const VoxCPM2VoiceStudio: React.FC<{ notify: NotifyFn }> = ({ notify }) => {
  const [voxHealth, setVoxHealth] = useState<any>(null);
  const [designedProfiles, setDesignedProfiles] = useState<any[]>([]);
  const [unloading, setUnloading] = useState(false);

  // --- Mix & Master state ---
  const [selectedVoiceRef, setSelectedVoiceRef] = useState<string>('tr_voxcpm2_belgesel_erkek');
  const [mixEmotion, setMixEmotion] = useState<string>('dogal_anlatici');
  const [masterPreset, setMasterPreset] = useState<'broadcast_doc' | 'intimate_story' | 'raw'>('broadcast_doc');
  const [targetLufs, setTargetLufs] = useState<number>(-14.0);
  const [truePeakDbtp, setTruePeakDbtp] = useState<number>(-1.5);
  const [autoDucking, setAutoDucking] = useState<boolean>(true);
  const [speechGain, setSpeechGain] = useState<number>(1.0);
  const [musicGain, setMusicGain] = useState<number>(0.18);
  const [sfxGain, setSfxGain] = useState<number>(0.42);
  const [mixText, setMixText] = useState<string>(
    'Derin okyanusun 4000 metre altında bilim insanları ilk kez kendi ışığını üreten bir canlı görüntüledi.',
  );
  const [mixBusy, setMixBusy] = useState<boolean>(false);
  const [mixResult, setMixResult] = useState<any>(null);

  // --- VoxCPM2 Voice Design state ---
  const [designName, setDesignName] = useState<string>('Yeni Anlatıcı Sesi');
  const [designPrompt, setDesignPrompt] = useState<string>(
    'Derin, sıcak, net erkek belgesel anlatıcısı, sinematik stüdyo mikrofonu',
  );
  const [designEmotion, setDesignEmotion] = useState<string>('dogal_anlatici');
  const [designSeed, setDesignSeed] = useState<number>(42);
  const [designSample, setDesignSample] = useState<string>(
    'Gece yarısı stüdyoda mikrofon açıldı ve anlatım tek seferde kristal netliğine kavuştu.',
  );
  const [previewBusy, setPreviewBusy] = useState<boolean>(false);
  const [saveBusy, setSaveBusy] = useState<boolean>(false);
  const [designPreviewRes, setDesignPreviewRes] = useState<any>(null);

  const loadAll = useCallback(async () => {
    try {
      const [hRes, pRes] = await Promise.allSettled([
        api.getVoiceHealth(),
        api.listVoiceClones(),
      ]);
      if (hRes.status === 'fulfilled') {
        setVoxHealth(hRes.value?.engines?.voxcpm2 || null);
      }
      if (pRes.status === 'fulfilled') {
        const rows = pRes.value?.profiles || pRes.value?.clones || pRes.value?.data || [];
        const cleanRows = rows.filter(
          (p: any) => !p.revoked && (p.source_kind === 'voice_design' || p.engine_name === 'voxcpm2'),
        );
        setDesignedProfiles(cleanRows);
      }
    } catch (err: any) {
      notify(err?.message || 'Ses stüdyosu verileri yüklenemedi', 'error');
    }
  }, [notify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleUnload = async () => {
    setUnloading(true);
    try {
      await api.unloadVoice('voxcpm2');
      notify('VoxCPM2 GPU VRAM üzerinden boşaltıldı.', 'ok');
      void loadAll();
    } catch (err: any) {
      notify(err?.message || 'VRAM boşaltılamadı', 'error');
    } finally {
      setUnloading(false);
    }
  };

  const handleMixPreview = async () => {
    if (!mixText.trim()) {
      notify('Lütfen mikslenecek Türkçe metni girin.', 'error');
      return;
    }
    setMixBusy(true);
    try {
      const isDesigned = selectedVoiceRef.startsWith('design:');
      const voiceProfileId = isDesigned ? selectedVoiceRef.slice('design:'.length) : null;
      const res = await api.voiceMixPreview({
        text: mixText.trim(),
        engine: 'voxcpm2',
        voice_id: isDesigned ? 'tr_voxcpm2_belgesel_erkek' : selectedVoiceRef,
        voice_profile_id: voiceProfileId,
        emotion: mixEmotion,
        master_preset: masterPreset,
        target_lufs: targetLufs,
        true_peak_dbtp: truePeakDbtp,
        speech_gain: speechGain,
        music_gain: musicGain,
        sfx_gain: sfxGain,
        auto_ducking: autoDucking,
      });
      setMixResult({
        ...res,
        audio_url: `${res.audio_url}?t=${Date.now()}`,
      });
      notify(
        `Mix & Master önizleme hazır (Ölçülen: ${res.measured_lufs ?? targetLufs} LUFS · VoxCPM2 48 kHz).`,
        'ok',
      );
      void loadAll();
    } catch (err: any) {
      notify(err?.message || 'Mix & Master önizlemesi üretilemedi', 'error');
    } finally {
      setMixBusy(false);
    }
  };

  const handlePreviewDesign = async () => {
    if (designPrompt.trim().length < 6) {
      notify('Ses tarifi en az 6 karakter olmalıdır.', 'error');
      return;
    }
    if (designSample.trim().length < 4) {
      notify('Lütfen kısa bir deneme cümlesi yazın.', 'error');
      return;
    }
    setPreviewBusy(true);
    try {
      const res = await api.previewDesignedVoice({
        voice_prompt: designPrompt.trim(),
        sample_text: designSample.trim(),
        emotion: designEmotion,
        seed: designSeed,
        broadcast_master: true,
      });
      setDesignPreviewRes({
        ...res,
        audio_url: `${res.audio_url}?t=${Date.now()}`,
      });
      notify(`VoxCPM2 ses tasarımı önizlemesi hazır (${res.duration_sec}s · 48 kHz).`, 'ok');
      void loadAll();
    } catch (err: any) {
      notify(err?.message || 'Ses tasarımı önizlemesi üretilemedi', 'error');
    } finally {
      setPreviewBusy(false);
    }
  };

  const handleSaveDesign = async () => {
    if (designName.trim().length < 2) {
      notify('Lütfen en az 2 karakterli bir ses adı yazın.', 'error');
      return;
    }
    if (designPrompt.trim().length < 6) {
      notify('Ses tarifi en az 6 karakter olmalıdır.', 'error');
      return;
    }
    setSaveBusy(true);
    try {
      await api.createDesignedVoice({
        display_name: designName.trim(),
        voice_prompt: designPrompt.trim(),
        sample_text: designSample.trim(),
        emotion: designEmotion,
        seed: designSeed,
      });
      notify(`"${designName.trim()}" VoxCPM2 48 kHz ses profili kaydedildi.`, 'ok');
      await loadAll();
    } catch (err: any) {
      notify(err?.message || 'Ses profili kaydedilemedi', 'error');
    } finally {
      setSaveBusy(false);
    }
  };

  const voxReady = Boolean(voxHealth?.installed);
  const voxLoaded = Boolean(voxHealth?.loaded_in_memory);

  return (
    <div
      className="ap5-page-pad"
      style={{ display: 'flex', flexDirection: 'column', gap: 16 }}
      data-testid="voice-studio-voxcpm2"
    >
      <VoiceCapture saved={id=>{setSelectedVoiceRef('design:'+id);void loadAll()}} />
      <div
        className="ap5-card"
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 12,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <strong style={{ fontSize: 15 }}>VoxCPM2 48 kHz</strong>
          <span
            style={{
              fontSize: 11.5,
              padding: '3px 9px',
              borderRadius: 99,
              fontWeight: 600,
              background: voxReady ? 'rgba(48, 209, 88, 0.14)' : 'rgba(255, 69, 58, 0.14)',
              color: voxReady ? '#30d158' : '#ff453a',
            }}
          >
            {voxReady ? (voxLoaded ? 'HAZIR · GPU SICAK' : 'HAZIR · YEREL GPU') : 'EKSİK'}
          </span>
          <span style={{ fontSize: 12.5, color: 'var(--ap5-label-2)' }}>
            Tek Motor · Yerel GPU · Apache-2.0
          </span>
        </div>

        <div style={{ display: 'flex', gap: 8 }}>
          <button
            type="button"
            className="ap5-btn plain"
            disabled={unloading}
            onClick={handleUnload}
          >
            <Trash2 size={13} /> {unloading ? 'Boşaltılıyor...' : 'VRAM Boşalt'}
          </button>
          <button
            type="button"
            className="ap5-btn plain"
            onClick={() => void loadAll()}
            aria-label="Yenile"
          >
            <RefreshCw size={13} /> Yenile
          </button>
        </div>
      </div>

      {/* Main 2-Section Grid */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(420px, 1fr))',
          gap: 16,
          alignItems: 'start',
        }}
      >
        {/* BÖLÜM 1: MIX & MASTER */}
        <section
          className="ap5-card"
          style={{ display: 'flex', flexDirection: 'column', gap: 12 }}
          data-testid="voice-section-mix-master"
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                <Sliders size={16} color="var(--ap5-blue)" />
                <strong style={{ fontSize: 15 }}>Mix &amp; Master</strong>
              </div>
              <div style={{ fontSize: 12, color: 'var(--ap5-label-2)', marginTop: 2 }}>
                VoxCPM2 48 kHz konuşma, fon müziği, geçiş SFX ve −14 LUFS yayın mastering
              </div>
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 170px', gap: 10 }}>
            <div>
              <label htmlFor="mm-voice" style={{ display: 'block', fontSize: 12, color: 'var(--ap5-label-2)', marginBottom: 4 }}>
                VoxCPM2 Anlatıcı / Tasarlanmış Ses
              </label>
              <select
                id="mm-voice"
                className="vf4-select"
                value={selectedVoiceRef}
                onChange={(e) => setSelectedVoiceRef(e.target.value)}
              >
                {BUILTIN_VOXCPM2_VOICES.map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.label}
                  </option>
                ))}
                {designedProfiles.map((p) => (
                  <option key={p.id} value={`design:${p.id}`}>
                    {p.source_kind === 'voice_design' ? 'Tasarım' : 'Klon'} · {p.display_name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="mm-emotion" style={{ display: 'block', fontSize: 12, color: 'var(--ap5-label-2)', marginBottom: 4 }}>
                Duygu Tonu
              </label>
              <select
                id="mm-emotion"
                className="vf4-select"
                value={mixEmotion}
                onChange={(e) => setMixEmotion(e.target.value)}
              >
                {DESIGN_EMOTIONS.map((em) => (
                  <option key={em.id} value={em.id}>
                    {em.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <div style={{ fontSize: 12, color: 'var(--ap5-label-2)', marginBottom: 5 }}>
              Mastering Ön Ayarı
            </div>
            <div className="ap5-seg" style={{ display: 'inline-flex' }}>
              {MASTER_PRESETS.map((mp) => (
                <button
                  key={mp.id}
                  type="button"
                  className={`ap5-seg-btn ${masterPreset === mp.id ? 'on' : ''}`}
                  onClick={() => setMasterPreset(mp.id)}
                >
                  {mp.label}
                </button>
              ))}
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, alignItems: 'center' }}>
            <div>
              <label htmlFor="mm-lufs" style={{ display: 'block', fontSize: 12, color: 'var(--ap5-label-2)', marginBottom: 4 }}>
                Hedef Ses Yüksekliği ({targetLufs.toFixed(1)} LUFS)
              </label>
              <input
                id="mm-lufs"
                type="number"
                step={0.5}
                min={-16}
                max={-12}
                className="vf4-input"
                value={targetLufs}
                onChange={(e) => setTargetLufs(Number(e.target.value))}
              />
            </div>
            <div>
              <label htmlFor="mm-tp" style={{ display: 'block', fontSize: 12, color: 'var(--ap5-label-2)', marginBottom: 4 }}>
                True Peak Limiter ({truePeakDbtp.toFixed(1)} dBTP)
              </label>
              <input
                id="mm-tp"
                type="number"
                step={0.1}
                min={-2.0}
                max={-1.0}
                className="vf4-input"
                value={truePeakDbtp}
                onChange={(e) => setTruePeakDbtp(Number(e.target.value))}
              />
            </div>
          </div>

          <label style={{ fontSize: 12.5, display: 'inline-flex', alignItems: 'center', gap: 7, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={autoDucking}
              onChange={(e) => setAutoDucking(e.target.checked)}
            />
            <span>Oto müzik kısma (Sidechain Ducking)</span>
          </label>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <label style={{ fontSize: 12 }}>
              Konuşma Seviyesi: %{Math.round(speechGain * 100)}
              <input
                type="range"
                min={0.4}
                max={1.3}
                step={0.05}
                value={speechGain}
                onChange={(e) => setSpeechGain(Number(e.target.value))}
                style={{ width: '100%' }}
              />
            </label>
            <label style={{ fontSize: 12 }}>
              Fon Müziği: %{Math.round(musicGain * 100)}
              <input
                type="range"
                min={0}
                max={0.6}
                step={0.02}
                value={musicGain}
                onChange={(e) => setMusicGain(Number(e.target.value))}
                style={{ width: '100%' }}
              />
            </label>
            <label style={{ fontSize: 12 }}>
              Geçiş SFX: %{Math.round(sfxGain * 100)}
              <input
                type="range"
                min={0}
                max={0.8}
                step={0.02}
                value={sfxGain}
                onChange={(e) => setSfxGain(Number(e.target.value))}
                style={{ width: '100%' }}
              />
            </label>
          </div>

          <div>
            <label htmlFor="mm-text" style={{ display: 'block', fontSize: 12, color: 'var(--ap5-label-2)', marginBottom: 4 }}>
              Deneme Metni
            </label>
            <textarea
              id="mm-text"
              className="vf4-input"
              rows={2}
              value={mixText}
              onChange={(e) => setMixText(e.target.value)}
            />
          </div>

          <button
            type="button"
            className="ap5-btn primary"
            data-testid="btn-mix-master-preview"
            disabled={mixBusy}
            onClick={handleMixPreview}
          >
            <Volume2 size={14} />{' '}
            {mixBusy ? 'VoxCPM2 Miks & Master Üretiliyor...' : 'Mix & Master Önizle (VoxCPM2)'}
          </button>

          {mixResult && (
            <div
              style={{
                padding: 10,
                borderRadius: 10,
                background: 'var(--ap5-content)',
                border: '0.5px solid var(--ap5-sep)',
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
              }}
            >
              <div style={{ fontSize: 12, color: 'var(--ap5-label-2)', fontVariantNumeric: 'tabular-nums' }}>
                <strong>Ölçülen:</strong>{' '}
                {mixResult.measured_lufs != null ? `${mixResult.measured_lufs} LUFS` : `${targetLufs} LUFS (hedef)`}
                {' · '}
                {mixResult.measured_true_peak_dbtp != null ? `${mixResult.measured_true_peak_dbtp} dBTP` : `${truePeakDbtp} dBTP`}
                {mixResult.duration_sec ? ` · ${mixResult.duration_sec} sn` : ''}
                {' · '}VoxCPM2 48 kHz
              </div>
              <audio controls src={mixResult.audio_url} style={{ width: '100%' }} />
            </div>
          )}
        </section>

        {/* BÖLÜM 2: VOXCPM2 SES TASARLAMA */}
        <section
          className="ap5-card"
          style={{ display: 'flex', flexDirection: 'column', gap: 12 }}
          data-testid="voice-section-voice-design"
        >
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
              <Sparkles size={16} color="var(--ap5-blue)" />
              <strong style={{ fontSize: 15 }}>VoxCPM2 Ses Tasarlama</strong>
            </div>
            <div style={{ fontSize: 12, color: 'var(--ap5-label-2)', marginTop: 2 }}>
              Metin tarifiyle sıfırdan 48 kHz karakter sesi tasarla, önizle ve kaydet
            </div>
          </div>

          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {DESIGN_TEMPLATES.map((tpl) => (
              <button
                key={tpl.btn}
                type="button"
                className="ap5-btn plain"
                style={{ fontSize: 11.5, padding: '4px 10px' }}
                onClick={() => {
                  setDesignName(tpl.name);
                  setDesignPrompt(tpl.prompt);
                  setDesignEmotion(tpl.emotion);
                }}
              >
                {tpl.btn}
              </button>
            ))}
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 140px', gap: 10 }}>
            <div>
              <label htmlFor="vd-name" style={{ display: 'block', fontSize: 12, color: 'var(--ap5-label-2)', marginBottom: 4 }}>
                Karakter / Ses Adı
              </label>
              <input
                id="vd-name"
                type="text"
                className="vf4-input"
                value={designName}
                onChange={(e) => setDesignName(e.target.value)}
              />
            </div>
            <div>
              <label htmlFor="vd-seed" style={{ display: 'block', fontSize: 12, color: 'var(--ap5-label-2)', marginBottom: 4 }}>
                Seed
              </label>
              <div style={{ display: 'flex', gap: 4 }}>
                <input
                  id="vd-seed"
                  type="number"
                  min={0}
                  className="vf4-input"
                  value={designSeed}
                  onChange={(e) => setDesignSeed(Number(e.target.value))}
                />
                <button
                  type="button"
                  className="ap5-btn plain"
                  title="Rastgele seed"
                  aria-label="Rastgele seed"
                  onClick={() => setDesignSeed(Math.floor(Math.random() * 9000) + 1)}
                >
                  <Shuffle size={13} />
                </button>
              </div>
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 170px', gap: 10 }}>
            <div>
              <label htmlFor="vd-prompt" style={{ display: 'block', fontSize: 12, color: 'var(--ap5-label-2)', marginBottom: 4 }}>
                Ses Tarifi (Türkçe veya İngilizce — cinsiyet, yaş, tını, ritim)
              </label>
              <input
                id="vd-prompt"
                type="text"
                className="vf4-input"
                value={designPrompt}
                onChange={(e) => setDesignPrompt(e.target.value)}
                placeholder="Örn: Derin, tok erkek belgesel anlatıcısı"
              />
            </div>
            <div>
              <label htmlFor="vd-emotion" style={{ display: 'block', fontSize: 12, color: 'var(--ap5-label-2)', marginBottom: 4 }}>
                Duygu
              </label>
              <select
                id="vd-emotion"
                className="vf4-select"
                value={designEmotion}
                onChange={(e) => setDesignEmotion(e.target.value)}
              >
                {DESIGN_EMOTIONS.map((em) => (
                  <option key={em.id} value={em.id}>
                    {em.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label htmlFor="vd-sample" style={{ display: 'block', fontSize: 12, color: 'var(--ap5-label-2)', marginBottom: 4 }}>
              Deneme Cümlesi
            </label>
            <textarea
              id="vd-sample"
              className="vf4-input"
              rows={2}
              value={designSample}
              onChange={(e) => setDesignSample(e.target.value)}
            />
          </div>

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button
              type="button"
              className="ap5-btn plain"
              data-testid="btn-design-preview"
              disabled={previewBusy || saveBusy}
              onClick={handlePreviewDesign}
            >
              <Play size={14} />{' '}
              {previewBusy ? 'Önizleniyor...' : 'Önizle (Kaydetmeden Dinle)'}
            </button>
            <button
              type="button"
              className="ap5-btn primary"
              data-testid="btn-design-save"
              disabled={previewBusy || saveBusy}
              onClick={handleSaveDesign}
            >
              <Check size={14} />{' '}
              {saveBusy ? 'Kaydediliyor...' : 'Tasarımı Kaydet'}
            </button>
          </div>

          {designPreviewRes && (
            <div
              style={{
                padding: 10,
                borderRadius: 10,
                background: 'var(--ap5-content)',
                border: '0.5px solid var(--ap5-sep)',
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
              }}
            >
              <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)' }}>
                Canlı Önizleme · {designPreviewRes.duration_sec}s · 48 kHz
                {designPreviewRes.applied_params?.voice_design
                  ? ` · ${designPreviewRes.applied_params.voice_design}`
                  : ''}
              </div>
              <audio controls src={designPreviewRes.audio_url} style={{ width: '100%' }} />
            </div>
          )}

          {/* Kayıtlı VoxCPM2 Sesleri */}
          <div
            style={{
              paddingTop: 10,
              borderTop: '0.5px solid var(--ap5-sep)',
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
            }}
          >
            <strong style={{ fontSize: 13 }}>
              Kayıtlı VoxCPM2 Sesleri ({designedProfiles.length})
            </strong>
            {designedProfiles.length === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>
                Henüz kayıtlı özel VoxCPM2 tasarımı yok; yukarıdan tasarlayıp kaydedebilirsiniz.
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 280, overflowY: 'auto' }}>
                {designedProfiles.map((p) => {
                  const previewUrls = Object.values(p.previews || {}) as string[];
                  return (
                    <div
                      key={p.id}
                      style={{
                        padding: 10,
                        borderRadius: 10,
                        background: 'var(--ap5-content)',
                        border: '0.5px solid var(--ap5-sep)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 6,
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                          <strong style={{ fontSize: 13 }}>{p.display_name}</strong>
                          <span
                            style={{
                              fontSize: 11,
                              padding: '2px 7px',
                              borderRadius: 99,
                              background: 'rgba(10, 132, 255, 0.14)',
                              color: 'var(--ap5-blue)',
                            }}
                          >
                            VoxCPM2 48 kHz
                          </span>
                          {p.is_default && (
                            <span
                              style={{
                                fontSize: 11,
                                padding: '2px 7px',
                                borderRadius: 99,
                                background: 'rgba(48, 209, 88, 0.14)',
                                color: '#30d158',
                              }}
                            >
                              VARSAYILAN
                            </span>
                          )}
                        </div>
                        <div style={{ display: 'flex', gap: 6 }}>
                          <button
                            type="button"
                            className="ap5-btn plain"
                            style={{ fontSize: 11.5, padding: '3px 8px' }}
                            onClick={() => {
                              setSelectedVoiceRef(`design:${p.id}`);
                              notify(`"${p.display_name}" Mix & Master ses seçimine aktarıldı.`, 'info');
                            }}
                          >
                            Mikserde Dene
                          </button>
                          {!p.is_default && (
                            <button
                              type="button"
                              className="ap5-btn plain"
                              style={{ fontSize: 11.5, padding: '3px 8px' }}
                              onClick={async () => {
                                try { await api.setDefaultVoiceClone(p.id); }
                                catch (err) { notify(err instanceof Error ? err.message : "Varsayılan ses değiştirilemedi.", "error"); return; }
                                notify('Varsayılan VoxCPM2 sesi güncellendi.', 'ok');
                                void loadAll();
                              }}
                            >
                              Varsayılan Yap
                            </button>
                          )}
                          <button
                            type="button"
                            className="ap5-btn danger"
                            style={{ fontSize: 11.5, padding: '3px 8px' }}
                            onClick={async () => {
                              if (!window.confirm(p.display_name + " adlı ses profili silinsin mi?")) return;
                              try { await api.deleteVoiceClone(p.id); }
                              catch (err) { notify(err instanceof Error ? err.message : "Profil silinemedi.", "error"); return; }
                              if (selectedVoiceRef === `design:${p.id}`) {
                                setSelectedVoiceRef('tr_voxcpm2_belgesel_erkek');
                              }
                              notify('Kayıtlı VoxCPM2 ses profili silindi.', 'ok');
                              void loadAll();
                            }}
                          >
                            <Trash2 size={12} /> Sil
                          </button>
                        </div>
                      </div>
                      {p.voice_prompt && (
                        <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)' }}>
                          Tarif: {p.voice_prompt}
                        </div>
                      )}
                      {previewUrls.length > 0 && (
                        <audio controls src={previewUrls[0]} style={{ width: '100%', height: 32 }} />
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
};
