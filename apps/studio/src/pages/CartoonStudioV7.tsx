import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  ArrowRight,
  ArrowUp,
  Clapperboard,
  FilePlus2,
  MessageSquare,
  Play,
  Plus,
  Save,
  Sparkles,
  Square,
  Trash2,
  UserPlus,
  Users,
  Volume2,
} from 'lucide-react';
import { api, ensureSession } from '../lib/api';

interface Props {
  onTransferToProduction: (draft: any) => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}

const CHAR_COLORS = ['#0A84FF', '#FF9F0A', '#30D158', '#BF5AF2', '#FF453A', '#64D2FF'];

const FALLBACK_PRESETS = [
  { id: 'cartoon', label_tr: 'Klasik 2D Çizgi Film', studio: '2d_animation', style: 'cartoon', desc_tr: 'Canlı renkli klasik 2D animasyon' },
  { id: 'anime', label_tr: 'Anime', studio: '2d_animation', style: 'anime', desc_tr: 'Dinamik Japon anime tarzı' },
  { id: 'kids_story', label_tr: 'Çocuk Masalı', studio: '2d_animation', style: 'kids_story', desc_tr: 'Sıcak masalsı renkler ve eğitici diyaloglar' },
  { id: 'hand_drawn', label_tr: 'El Çizimi', studio: '2d_animation', style: 'hand_drawn', desc_tr: 'Kâğıt dokulu kalem/guaj estetiği' },
  { id: 'comic', label_tr: 'Çizgi Roman', studio: '2d_animation', style: 'comic', desc_tr: 'Keskin mürekkep hatları ve aksiyon kadrajı' },
  { id: 'watercolor', label_tr: 'Suluboya', studio: '2d_animation', style: 'watercolor', desc_tr: 'Suluboya pigment dokulu anlatım' },
  { id: 'stylized_3d', label_tr: 'Stilize 3D Çizgi Film', studio: '3d_animation', style: 'stylized_3d', desc_tr: 'Stilize 3D görünümlü animasyon' },
  { id: 'claymation', label_tr: 'Claymation (Kil)', studio: '3d_animation', style: 'claymation', desc_tr: 'El yapımı kil karakter animasyonu' },
  { id: 'stop_motion', label_tr: 'Stop Motion', studio: '3d_animation', style: 'stop_motion', desc_tr: 'Minyatür set atmosferinde stop-motion' },
];

const AGE_TONES = [
  { id: 'macera_komedi', label: 'Macera & Komedi' },
  { id: 'cocuk_egitici', label: 'Çocuk & Eğitici' },
  { id: 'fantastik_destan', label: 'Fantastik Destan' },
  { id: 'bilim_kurgu', label: 'Bilim Kurgu' },
  { id: 'mizah_skec', label: 'Hızlı Mizah / Skeç' },
];

const EMOTIONS = [
  { id: 'dogal_anlatici', label: 'Doğal' },
  { id: 'heyecan', label: 'Heyecanlı' },
  { id: 'merak', label: 'Meraklı' },
  { id: 'mizah', label: 'Esprili' },
  { id: 'nese', label: 'Neşeli' },
  { id: 'uzgunluk', label: 'Üzgün' },
  { id: 'kizgin', label: 'Kızgın / Sert' },
  { id: 'gerilim', label: 'Gerilim' },
  { id: 'sicak_samimi', label: 'Sıcak & Samimi' },
];

const SFX_CUES = ['pop', 'whoosh', 'impact', 'riser', 'sub_drop'];

export const CartoonStudioV7: React.FC<Props> = ({ onTransferToProduction, notify }) => {
  const [presets, setPresets] = useState<any[]>(FALLBACK_PRESETS);
  const [voices, setVoices] = useState<any[]>([]);
  const [drafts, setDrafts] = useState<any[]>([]);

  // Generator Form
  const [premise, setPremise] = useState('');
  const [cartoonStyle, setCartoonStyle] = useState('cartoon');
  const [ageTone, setAgeTone] = useState('macera_komedi');
  const [durationSec, setDurationSec] = useState(45);
  const [aspectRatio, setAspectRatio] = useState<'9:16' | '16:9' | '1:1'>('9:16');
  const [language, setLanguage] = useState<'tr' | 'en'>('tr');
  const [useAi, setUseAi] = useState(true);

  // Editable Draft State (ALWAYS VISIBLE & INLINE EDITABLE)
  const [activeDraftId, setActiveDraftId] = useState<string | null>(null);
  const [title, setTitle] = useState('');
  const [hook3s, setHook3s] = useState('');
  const [characters, setCharacters] = useState<any[]>([]);
  const [scenes, setScenes] = useState<any[]>([]);
  const [aiError, setAiError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Voice Preview Audio
  const [playingVoiceKey, setPlayingVoiceKey] = useState<string | null>(null);
  const [previewLoadingKey, setPreviewLoadingKey] = useState<string | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const blobUrlRef = useRef<string | null>(null);

  useEffect(() => {
    return () => {
      if (blobUrlRef.current) URL.revokeObjectURL(blobUrlRef.current);
    };
  }, []);

  const loadDraftIntoEditor = useCallback((d: any) => {
    if (!d) return;
    setActiveDraftId(d.id || null);
    setTitle(d.title || '');
    setHook3s(d.hook_3s || '');
    if (d.cartoon_meta?.cartoon_style) setCartoonStyle(d.cartoon_meta.cartoon_style);
    if (d.cartoon_meta?.age_tone) setAgeTone(d.cartoon_meta.age_tone);
    if (d.target_duration_sec) setDurationSec(Number(d.target_duration_sec) || 45);
    if (d.aspect_ratio === '16:9' || d.aspect_ratio === '1:1' || d.aspect_ratio === '9:16') {
      setAspectRatio(d.aspect_ratio);
    }
    if (d.language === 'en' || d.language === 'tr') setLanguage(d.language);

    const nextChars = (d.characters || []).map((c: any, idx: number) => ({
      name: c.name || `Karakter ${idx + 1}`,
      role: c.role || 'Karakter',
      appearance_en: c.appearance_en || 'expressive animated cartoon character',
      personality_tr: c.personality_tr || '',
      default_emotion: c.default_emotion || 'dogal_anlatici',
      voice_key: c.voice_key || 'local:tr_voxcpm2_belgesel_erkek',
      color: c.color || CHAR_COLORS[idx % CHAR_COLORS.length],
    }));
    setCharacters(nextChars);

    const nextScenes = (d.scenes || []).map((sc: any, si: number) => {
      const dlgList = Array.isArray(sc.dialogues) && sc.dialogues.length > 0
        ? sc.dialogues.map((dl: any) => ({
            speaker: dl.speaker || nextChars[0]?.name || 'Anlatıcı',
            text: dl.text || '',
            emotion: dl.emotion || 'dogal_anlatici',
            voice_key: dl.voice_key || '',
            pause_after_ms: Number(dl.pause_after_ms ?? 180),
          }))
        : sc.narration_segment
        ? [
            {
              speaker: sc.speaker || nextChars[0]?.name || 'Anlatıcı',
              text: String(sc.narration_segment),
              emotion: sc.emotion || 'dogal_anlatici',
              voice_key: '',
              pause_after_ms: 180,
            },
          ]
        : [];
      return {
        scene_index: si,
        duration_sec: Number(sc.duration_sec || 5),
        visual_action: sc.visual_action || '',
        setting_en: sc.setting_en || 'colorful animated scene',
        camera_motion: sc.camera_motion || 'smooth tracking shot',
        sfx_cue: sc.sfx_cue || 'whoosh',
        dialogues: dlgList,
      };
    });
    setScenes(nextScenes);
  }, []);

  const refreshData = useCallback(
    async (preferredDraftId?: string) => {
      const [prR, voR, drR] = await Promise.allSettled([
        api.getV7CartoonPresets(),
        api.getV7VoiceCatalog(true),
        api.listV7Drafts('cartoon_studio'),
      ]);
      if (prR.status === 'fulfilled' && Array.isArray(prR.value?.presets) && prR.value.presets.length > 0) {
        setPresets(prR.value.presets);
      }
      if (voR.status === 'fulfilled') {
        setVoices(voR.value?.voices || []);
      }
      if (drR.status === 'fulfilled') {
        const list = drR.value?.drafts || [];
        setDrafts(list);
        if (preferredDraftId) {
          const hit = list.find((x: any) => x.id === preferredDraftId);
          if (hit) loadDraftIntoEditor(hit);
        } else if (list.length > 0 && !activeDraftId && scenes.length === 0) {
          loadDraftIntoEditor(list[0]);
        }
      }
    },
    [activeDraftId, scenes.length, loadDraftIntoEditor],
  );

  useEffect(() => {
    void refreshData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const voicePool = useMemo(() => {
    if (voices.length > 0) return voices.map((v) => v.voice_key).filter(Boolean);
    return [
      'local:tr_voxcpm2_hikaye_kadin',
      'local:tr_voxcpm2_belgesel_erkek',
      'local:tr_voxcpm2_enerjik_viral',
      'local:tr_voxcpm2_sinema_gerilim',
    ];
  }, [voices]);

  const charColorMap = useMemo(() => {
    const map: Record<string, string> = {};
    characters.forEach((c, i) => {
      if (c.name) map[c.name.toLowerCase()] = c.color || CHAR_COLORS[i % CHAR_COLORS.length];
    });
    return map;
  }, [characters]);

  const handlePlayPreview = async (voiceKey: string) => {
    if (!voiceKey) return;
    if (playingVoiceKey === voiceKey) {
      if (audioRef.current) {
        audioRef.current.pause();
        audioRef.current.currentTime = 0;
      }
      setPlayingVoiceKey(null);
      return;
    }
    setPreviewLoadingKey(voiceKey);
    try {
      await ensureSession();
      const resp = await fetch(`${api.getV7VoicePreviewUrl(voiceKey)}?t=${Date.now()}`, { credentials: 'include' });
      if (!resp.ok) {
        notify(`Ses önizlemesi alınamadı (HTTP ${resp.status}).`, 'error');
        setPlayingVoiceKey(null);
        return;
      }
      const blob = await resp.blob();
      if (blobUrlRef.current) URL.revokeObjectURL(blobUrlRef.current);
      const url = URL.createObjectURL(blob);
      blobUrlRef.current = url;
      setPlayingVoiceKey(voiceKey);
      if (audioRef.current) {
        audioRef.current.src = url;
        await audioRef.current.play();
      }
    } catch {
      setPlayingVoiceKey(null);
      notify('Ses önizlemesi oynatılamadı.', 'info');
    } finally {
      setPreviewLoadingKey(null);
    }
  };

  const handleStartBlankStarter = () => {
    setAiError(null);
    const v0 = voicePool[0] || 'local:tr_voxcpm2_hikaye_kadin';
    const v1 = voicePool[1] || voicePool[0] || 'local:tr_voxcpm2_belgesel_erkek';
    const starterTitle = premise.trim() || 'Yeni Çizgi Film Bölümü';
    loadDraftIntoEditor({
      id: null,
      room_type: 'cartoon_studio',
      title: starterTitle,
      hook_3s: 'Bak, gökyüzünde ışıldayan şu geçit de neyin nesi?',
      target_duration_sec: durationSec,
      aspect_ratio: aspectRatio,
      language,
      cartoon_meta: { cartoon_style: cartoonStyle, age_tone: ageTone },
      characters: [
        {
          name: 'Elif',
          role: 'Meraklı Kâşif',
          appearance_en: 'cheerful girl cartoon character in bright yellow raincoat, round glasses, brown twin buns',
          personality_tr: 'Enerjik ve cesur',
          default_emotion: 'heyecan',
          voice_key: v0,
          color: CHAR_COLORS[0],
        },
        {
          name: 'Arda',
          role: 'Esprili Dost',
          appearance_en: 'funny boy cartoon character in teal hoodie, oversized backpack, spiky hair',
          personality_tr: 'Temkinli ama komik',
          default_emotion: 'mizah',
          voice_key: v1,
          color: CHAR_COLORS[1],
        },
      ],
      scenes: [
        {
          scene_index: 0,
          duration_sec: 6,
          visual_action: 'wide animated cartoon park at sunset, glowing floating portal opens beside old oak tree, Elif points excitedly while Arda steps back surprised',
          setting_en: 'colorful sunset neighborhood park',
          camera_motion: 'smooth dolly push-in',
          sfx_cue: 'pop',
          dialogues: [
            { speaker: 'Elif', text: 'Arda! Ağacın yanındaki parlayan kapıyı görüyor musun?', emotion: 'heyecan', voice_key: '', pause_after_ms: 180 },
            { speaker: 'Arda', text: 'Görüyorum da... Eve dönüp çay içsek daha güvenli değil mi?', emotion: 'mizah', voice_key: '', pause_after_ms: 200 },
          ],
        },
        {
          scene_index: 1,
          duration_sec: 6,
          visual_action: 'dynamic medium shot inside shimmering crystal tunnel, characters floating with floating backpacks laughing',
          setting_en: 'glowing animated portal tunnel',
          camera_motion: 'playful curved tracking',
          sfx_cue: 'whoosh',
          dialogues: [
            { speaker: 'Elif', text: 'Merak etme, bu sadece büyük maceramızın başlangıcı!', emotion: 'nese', voice_key: '', pause_after_ms: 180 },
            { speaker: 'Arda', text: 'Tamam, düşmezsek fena manzara sayılmaz!', emotion: 'heyecan', voice_key: '', pause_after_ms: 180 },
          ],
        },
      ],
    });
    notify('Düzenlenebilir çizgi film başlangıç taslağı açıldı.', 'info');
  };

  const handleGenerateCartoon = async () => {
    if (premise.trim().length < 2) {
      notify('Lütfen çizgi film konusunu veya kısa fikrini yazın.', 'error');
      return;
    }
    setBusy(true);
    setAiError(null);
    try {
      const res = await api.generateV7CartoonScript({
        premise: premise.trim(),
        cartoon_style: cartoonStyle,
        age_tone: ageTone,
        duration_sec: durationSec,
        language,
        aspect_ratio: aspectRatio,
        characters_override: characters.length > 0 && activeDraftId === null ? characters : undefined,
        use_ai: useAi,
      });
      if (res.warning) {
        setAiError(res.warning);
      }
      loadDraftIntoEditor(res.draft);
      notify(`Çizgi film senaryosu & diyalogları hazırlandı (${res.ai_provider_used}).`, 'ok');
      await refreshData(res.draft?.id);
    } catch (err: any) {
      const msg = err?.message || 'Çizgi film senaryosu üretilemedi.';
      setAiError(msg);
      notify(msg, 'error');
    } finally {
      setBusy(false);
    }
  };

  const buildPayloadFromEditor = () => {
    const presetObj = presets.find((p) => p.id === cartoonStyle) || FALLBACK_PRESETS[0];
    const voiceByChar: Record<string, string> = {};
    characters.forEach((c) => {
      if (c.name && c.voice_key) voiceByChar[c.name.trim().toLowerCase()] = c.voice_key;
    });

    const preparedScenes = scenes.map((sc, si) => {
      const dlgs = (sc.dialogues || []).map((dl: any) => ({
        speaker: dl.speaker || characters[0]?.name || 'Anlatıcı',
        text: String(dl.text || '').trim(),
        emotion: dl.emotion || 'dogal_anlatici',
        voice_key: dl.voice_key || voiceByChar[String(dl.speaker || '').trim().toLowerCase()] || voicePool[0] || '',
        pause_after_ms: Number(dl.pause_after_ms ?? 180),
      }));
      return {
        scene_index: si,
        duration_sec: Math.max(2, Number(sc.duration_sec || 5)),
        visual_action: sc.visual_action || 'expressive animated cartoon scene',
        setting_en: sc.setting_en || 'colorful animated scene',
        camera_motion: sc.camera_motion || 'smooth tracking shot',
        sfx_cue: sc.sfx_cue || 'whoosh',
        characters_in_scene: Array.from(new Set(dlgs.map((d: any) => d.speaker).filter(Boolean))),
        dialogues: dlgs,
        narration_segment: dlgs.map((d: any) => d.text).filter(Boolean).join(' '),
      };
    });

    const totalDialogueCount = preparedScenes.reduce((acc, s) => acc + (s.dialogues?.length || 0), 0);
    return {
      room_type: 'cartoon_studio',
      sub_genre: cartoonStyle,
      title: title.trim() || premise.trim() || 'Çizgi Film Bölümü',
      hook_3s: hook3s.trim() || preparedScenes[0]?.dialogues?.[0]?.text || '',
      language,
      target_duration_sec: Math.max(15, preparedScenes.reduce((acc, s) => acc + Number(s.duration_sec || 5), 0) || durationSec),
      aspect_ratio: aspectRatio,
      recommended_studio: presetObj.studio || '2d_animation',
      recommended_style: presetObj.style || 'cartoon',
      characters,
      scenes: preparedScenes,
      narration_full: preparedScenes.map((s) => s.narration_segment).filter(Boolean).join(' '),
      cartoon_meta: {
        cartoon_style: cartoonStyle,
        style_label_tr: presetObj.label_tr,
        age_tone: ageTone,
        dialogue_count: totalDialogueCount,
      },
      status: 'ready_for_production',
    };
  };

  const handleSaveDraft = async (): Promise<any | null> => {
    if (scenes.length === 0) {
      notify('Önce bir çizgi film taslağı oluşturun veya Başlangıç Taslağı açın.', 'error');
      return null;
    }
    setBusy(true);
    try {
      const payload = buildPayloadFromEditor();
      const res = activeDraftId
        ? await api.updateV7Draft(activeDraftId, payload)
        : await api.saveV7Draft(payload);
      const saved = res.draft;
      loadDraftIntoEditor(saved);
      notify('Çizgi film karakterleri ve tüm diyaloglar kaydedildi.', 'ok');
      await refreshData(saved?.id);
      return saved;
    } catch (err: any) {
      notify(err?.message || 'Taslak kaydedilemedi.', 'error');
      return null;
    } finally {
      setBusy(false);
    }
  };

  const handleTransfer = async () => {
    const saved = await handleSaveDraft();
    if (saved) onTransferToProduction(saved);
  };

  const handleUpdateCharacter = (idx: number, patch: Record<string, any>) => {
    setCharacters((prev) => {
      const oldName = prev[idx]?.name;
      const next = prev.map((c, i) => (i === idx ? { ...c, ...patch } : c));
      if (patch.name && oldName && patch.name !== oldName) {
        setScenes((scPrev) =>
          scPrev.map((sc) => ({
            ...sc,
            dialogues: (sc.dialogues || []).map((dl: any) =>
              dl.speaker === oldName ? { ...dl, speaker: patch.name } : dl,
            ),
          })),
        );
      }
      return next;
    });
  };

  const handleAddCharacter = () => {
    const idx = characters.length;
    setCharacters((prev) => [
      ...prev,
      {
        name: `Karakter ${idx + 1}`,
        role: 'Yardımcı Karakter',
        appearance_en: 'distinct expressive cartoon character with vibrant outfit',
        personality_tr: '',
        default_emotion: 'heyecan',
        voice_key: voicePool[idx % voicePool.length] || 'local:tr_voxcpm2_belgesel_erkek',
        color: CHAR_COLORS[idx % CHAR_COLORS.length],
      },
    ]);
  };

  const handleRemoveCharacter = (idx: number) => {
    if (characters.length <= 1) {
      notify('En az bir karakter kalmalıdır.', 'info');
      return;
    }
    setCharacters((prev) => prev.filter((_, i) => i !== idx));
  };

  const handleUpdateDialogue = (si: number, di: number, patch: Record<string, any>) => {
    setScenes((prev) =>
      prev.map((sc, sIdx) =>
        sIdx === si
          ? {
              ...sc,
              dialogues: (sc.dialogues || []).map((dl: any, dIdx: number) => (dIdx === di ? { ...dl, ...patch } : dl)),
            }
          : sc,
      ),
    );
  };

  const handleAddDialogue = (si: number) => {
    setScenes((prev) =>
      prev.map((sc, sIdx) => {
        if (sIdx !== si) return sc;
        const dlgs = sc.dialogues || [];
        const nextSpeaker = characters.length > 0 ? characters[dlgs.length % characters.length].name : 'Anlatıcı';
        const nextEmo = characters.find((c) => c.name === nextSpeaker)?.default_emotion || 'dogal_anlatici';
        return {
          ...sc,
          dialogues: [
            ...dlgs,
            { speaker: nextSpeaker, text: '', emotion: nextEmo, voice_key: '', pause_after_ms: 180 },
          ],
        };
      }),
    );
  };

  const handleMoveDialogue = (si: number, di: number, dir: -1 | 1) => {
    setScenes((prev) =>
      prev.map((sc, sIdx) => {
        if (sIdx !== si) return sc;
        const dlgs = [...(sc.dialogues || [])];
        const target = di + dir;
        if (target < 0 || target >= dlgs.length) return sc;
        const tmp = dlgs[di];
        dlgs[di] = dlgs[target];
        dlgs[target] = tmp;
        return { ...sc, dialogues: dlgs };
      }),
    );
  };

  const handleRemoveDialogue = (si: number, di: number) => {
    setScenes((prev) =>
      prev.map((sc, sIdx) =>
        sIdx === si
          ? { ...sc, dialogues: (sc.dialogues || []).filter((_: any, dIdx: number) => dIdx !== di) }
          : sc,
      ),
    );
  };

  const handleAddScene = () => {
    const s0 = characters[0]?.name || 'Anlatıcı';
    const s1 = characters[1]?.name || s0;
    setScenes((prev) => [
      ...prev,
      {
        scene_index: prev.length,
        duration_sec: 5,
        visual_action: 'animated cartoon characters continuing their adventure in dynamic expressive shot',
        setting_en: 'colorful cartoon scene',
        camera_motion: 'smooth tracking shot',
        sfx_cue: 'whoosh',
        dialogues: [
          { speaker: s0, text: '', emotion: 'heyecan', voice_key: '', pause_after_ms: 180 },
          { speaker: s1, text: '', emotion: 'merak', voice_key: '', pause_after_ms: 180 },
        ],
      },
    ]);
  };

  const handleRemoveScene = (si: number) => {
    if (scenes.length <= 1) {
      notify('En az bir sahne kalmalıdır.', 'info');
      return;
    }
    setScenes((prev) => prev.filter((_, i) => i !== si).map((s, idx) => ({ ...s, scene_index: idx })));
  };

  const totalDialogues = scenes.reduce((acc, s) => acc + (s.dialogues?.length || 0), 0);

  return (
    <div className="ap5-page-pad" data-testid="room-cartoon_studio" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <audio ref={audioRef} onEnded={() => setPlayingVoiceKey(null)} onError={() => setPlayingVoiceKey(null)} style={{ display: 'none' }} />

      {/* Header Card */}
      <div className="ap5-card" style={{ padding: 14, display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <div>
          <div style={{ fontWeight: 700, fontSize: 15, display: 'flex', alignItems: 'center', gap: 8 }}>
            <Clapperboard size={16} color="var(--ap5-blue)" /> Çizgi Film &amp; Çoklu Diyalog Stüdyosu
          </div>
          <div style={{ fontSize: 12.2, color: 'var(--ap5-label-2)', marginTop: 2 }}>
            2D/3D çizgi film stilleri, karakter kadrosu, her karaktere özel seslendirme ve tamamen açık, satır içi düzenlenebilir diyaloglar.
          </div>
        </div>
        <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12.5, cursor: 'pointer' }}>
          <input type="checkbox" checked={useAi} onChange={(e) => setUseAi(e.target.checked)} />
          <Sparkles size={13} /> Aktif Yönetmen AI Desteği
        </label>
      </div>

      {/* Main Workspace */}
      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(290px, 0.88fr) minmax(0, 1.55fr)', gap: 16, alignItems: 'start' }}>
        {/* LEFT COLUMN: GENERATOR & VAULT */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14, position: 'sticky', top: 14 }}>
          <div className="ap5-card" style={{ padding: 15, display: 'flex', flexDirection: 'column', gap: 11 }}>
            <strong style={{ fontSize: 13 }}>1. Çizgi Film Fikri &amp; Görsel Stil</strong>
            <div>
              <label className="vf4-label">Konu / Bölüm Hikâyesi</label>
              <textarea
                data-testid="cartoon-premise-input"
                className="vf4-input"
                rows={3}
                placeholder="Örn: Uzaylı bir kedi yanlışlıkla okul bahçesine iner ve iki öğrenci onu gizlice eve ulaştırmaya çalışır..."
                value={premise}
                onChange={(e) => setPremise(e.target.value)}
              />
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
              <div>
                <label className="vf4-label">Çizgi Film Stili</label>
                <select className="vf4-input" value={cartoonStyle} onChange={(e) => setCartoonStyle(e.target.value)}>
                  {presets.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.label_tr} ({p.studio === '3d_animation' ? '3D' : '2D'})
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="vf4-label">Ton / Hedef Kitle</label>
                <select className="vf4-input" value={ageTone} onChange={(e) => setAgeTone(e.target.value)}>
                  {AGE_TONES.map((t) => (
                    <option key={t.id} value={t.id}>{t.label}</option>
                  ))}
                </select>
              </div>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 8 }}>
              <div>
                <label className="vf4-label">Süre</label>
                <select className="vf4-input" value={durationSec} onChange={(e) => setDurationSec(Number(e.target.value) || 45)}>
                  {[15, 30, 45, 60, 90, 180].map((s) => (
                    <option key={s} value={s}>{s >= 60 ? `${s / 60} dk` : `${s} sn`}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="vf4-label">Format</label>
                <select className="vf4-input" value={aspectRatio} onChange={(e) => setAspectRatio(e.target.value as any)}>
                  <option value="9:16">9:16 Dikey</option>
                  <option value="16:9">16:9 Yatay</option>
                  <option value="1:1">1:1 Kare</option>
                </select>
              </div>
              <div>
                <label className="vf4-label">Dil</label>
                <select className="vf4-input" value={language} onChange={(e) => setLanguage(e.target.value as any)}>
                  <option value="tr">Türkçe</option>
                  <option value="en">English</option>
                </select>
              </div>
            </div>

            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 2 }}>
              <button
                type="button"
                data-testid="btn-generate-cartoon"
                className="ap5-btn primary"
                style={{ flex: 1, justifyContent: 'center' }}
                disabled={busy}
                onClick={() => void handleGenerateCartoon()}
              >
                <Sparkles size={13} /> {busy ? 'Diyaloglar Yazılıyor...' : 'AI ile Çizgi Film & Diyalog Yaz'}
              </button>
              <button
                type="button"
                data-testid="btn-blank-cartoon"
                className="ap5-btn"
                disabled={busy}
                onClick={handleStartBlankStarter}
              >
                <FilePlus2 size={13} /> Boş Taslak Başlat
              </button>
            </div>

            {aiError && (
              <div
                data-testid="cartoon-ai-error"
                style={{
                  padding: '9px 11px',
                  borderRadius: 9,
                  background: 'rgba(255,69,58,0.12)',
                  border: '0.5px solid var(--ap5-red)',
                  fontSize: 12,
                  color: 'var(--ap5-red)',
                  display: 'flex',
                  gap: 8,
                  alignItems: 'flex-start',
                }}
              >
                <AlertTriangle size={14} style={{ flex: 'none', marginTop: 2 }} />
                <span>{aiError}</span>
              </div>
            )}
          </div>

          {/* Saved Cartoon Drafts */}
          <div className="ap5-card" style={{ padding: 14 }}>
            <div style={{ fontWeight: 650, fontSize: 13, marginBottom: 8 }}>Çizgi Film Kasası ({drafts.length} bölüm)</div>
            {drafts.length === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>Henüz kayıtlı çizgi film bölümü yok.</div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 260, overflowY: 'auto' }}>
                {drafts.map((d) => (
                  <div
                    key={d.id}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 8,
                      padding: '7px 10px',
                      borderRadius: 8,
                      background: activeDraftId === d.id ? 'var(--ap5-fill)' : 'transparent',
                      border: '0.5px solid var(--ap5-sep)',
                    }}
                  >
                    <button
                      type="button"
                      style={{ border: 0, background: 'transparent', color: 'inherit', textAlign: 'left', flex: 1, cursor: 'pointer', padding: 0 }}
                      onClick={() => loadDraftIntoEditor(d)}
                    >
                      <div style={{ fontWeight: 600, fontSize: 12.2 }}>{d.title}</div>
                      <div style={{ fontSize: 11, color: 'var(--ap5-label-2)' }}>
                        {d.cartoon_meta?.style_label_tr || d.sub_genre} · {(d.characters || []).length} karakter · {d.target_duration_sec}s
                      </div>
                    </button>
                    <button
                      type="button"
                      className="ap5-icon-btn"
                      aria-label="Sil"
                      onClick={async () => {
                        await api.deleteV7Draft(d.id);
                        if (activeDraftId === d.id) setActiveDraftId(null);
                        notify('Taslak silindi.', 'info');
                        await refreshData();
                      }}
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* RIGHT COLUMN: ALWAYS-OPEN CHARACTER CAST & VISIBLE INLINE DIALOGUE EDITOR */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          {scenes.length === 0 ? (
            <div className="ap5-card" style={{ padding: 24, textAlign: 'center', color: 'var(--ap5-label-2)', fontSize: 13 }}>
              Soldan bir çizgi film konusu yazıp <strong>&ldquo;AI ile Çizgi Film &amp; Diyalog Yaz&rdquo;</strong> düğmesine basın veya <strong>&ldquo;Boş Taslak Başlat&rdquo;</strong> ile karakterleri ve diyalogları doğrudan yazın.
            </div>
          ) : (
            <>
              {/* Title, Hook & Save/Transfer Toolbar */}
              <div className="ap5-card" style={{ padding: 14, display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                  <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>
                    <strong>{characters.length} Karakter</strong> · <strong>{scenes.length} Sahne</strong> · <strong>{totalDialogues} Diyalog Repliği</strong>
                  </div>
                  <div style={{ display: 'flex', gap: 8 }}>
                    <button
                      type="button"
                      data-testid="btn-save-cartoon"
                      className="ap5-btn"
                      disabled={busy}
                      onClick={() => void handleSaveDraft()}
                    >
                      <Save size={13} /> Taslağı Kaydet
                    </button>
                    <button
                      type="button"
                      data-testid="btn-transfer-cartoon"
                      className="ap5-btn primary"
                      disabled={busy}
                      onClick={() => void handleTransfer()}
                    >
                      Üretime Aktar <ArrowRight size={13} />
                    </button>
                  </div>
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1.2fr', gap: 8 }}>
                  <div>
                    <label className="vf4-label">Bölüm Başlığı</label>
                    <input className="vf4-input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Bölüm adı..." />
                  </div>
                  <div>
                    <label className="vf4-label">İlk 3 sn Kanca Repliği</label>
                    <input className="vf4-input" value={hook3s} onChange={(e) => setHook3s(e.target.value)} placeholder="Açılış dikkat kancası..." />
                  </div>
                </div>
              </div>

              {/* Character Cast & Per-Character Voice Assignment */}
              <div className="ap5-card" style={{ padding: 14, display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <strong style={{ fontSize: 13.5, display: 'flex', alignItems: 'center', gap: 7 }}>
                    <Users size={15} color="var(--ap5-blue)" /> Karakter Kadrosu &amp; Ses Atamaları
                  </strong>
                  <button type="button" data-testid="btn-add-cartoon-char" className="ap5-btn" style={{ height: 27, fontSize: 11.5 }} onClick={handleAddCharacter}>
                    <UserPlus size={12} /> + Karakter Ekle
                  </button>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {characters.map((ch, ci) => (
                    <div
                      key={ci}
                      style={{
                        padding: 10,
                        borderRadius: 10,
                        border: '0.5px solid var(--ap5-sep)',
                        borderLeft: `4px solid ${ch.color || CHAR_COLORS[ci % CHAR_COLORS.length]}`,
                        background: 'var(--ap5-fill-2)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 7,
                      }}
                    >
                      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(110px, 0.9fr) minmax(110px, 0.9fr) minmax(170px, 1.3fr) auto minmax(110px, 0.8fr) auto', gap: 6, alignItems: 'center' }}>
                        <input
                          className="vf4-input"
                          style={{ fontWeight: 650, height: 32, padding: '4px 9px', lineHeight: 1.2 }}
                          placeholder="Karakter Adı"
                          value={ch.name}
                          onChange={(e) => handleUpdateCharacter(ci, { name: e.target.value })}
                        />
                        <input
                          className="vf4-input"
                          style={{ height: 32, padding: '4px 9px', lineHeight: 1.2 }}
                          placeholder="Rolü"
                          value={ch.role}
                          onChange={(e) => handleUpdateCharacter(ci, { role: e.target.value })}
                        />
                        <select
                          className="vf4-input"
                          style={{ height: 32, padding: '4px 8px', lineHeight: 1.2 }}
                          value={ch.voice_key || ''}
                          onChange={(e) => handleUpdateCharacter(ci, { voice_key: e.target.value })}
                        >
                          {voices.length > 0 ? (
                            voices.map((v) => (
                              <option key={v.voice_key} value={v.voice_key}>
                                {v.name} ({v.provider === 'voxcpm2_local' ? 'Yerel 48kHz' : v.provider})
                              </option>
                            ))
                          ) : (
                            <option value={ch.voice_key || 'local:tr_voxcpm2_belgesel_erkek'}>{ch.voice_key || 'VoxCPM2 Varsayılan'}</option>
                          )}
                        </select>
                        <button
                          type="button"
                          className="ap5-icon-btn"
                          title="Karakter sesini dinle"
                          disabled={previewLoadingKey === ch.voice_key}
                          onClick={() => void handlePlayPreview(ch.voice_key)}
                        >
                          {playingVoiceKey === ch.voice_key ? (
                            <Square size={12} color="var(--ap5-blue)" />
                          ) : previewLoadingKey === ch.voice_key ? (
                            <Volume2 size={13} color="var(--ap5-blue)" />
                          ) : (
                            <Play size={12} />
                          )}
                        </button>
                        <select
                          className="vf4-input"
                          style={{ height: 32, padding: '4px 8px', lineHeight: 1.2 }}
                          value={ch.default_emotion || 'dogal_anlatici'}
                          onChange={(e) => handleUpdateCharacter(ci, { default_emotion: e.target.value })}
                        >
                          {EMOTIONS.map((em) => (
                            <option key={em.id} value={em.id}>{em.label}</option>
                          ))}
                        </select>
                        <button type="button" className="ap5-icon-btn" aria-label="Karakteri kaldır" onClick={() => handleRemoveCharacter(ci)}>
                          <Trash2 size={13} />
                        </button>
                      </div>
                      <input
                        className="vf4-input"
                        style={{ fontSize: 11.5 }}
                        placeholder="Görsel görünüm (EN — sahneler arası tutarlılık için): yellow raincoat, round glasses..."
                        value={ch.appearance_en || ''}
                        onChange={(e) => handleUpdateCharacter(ci, { appearance_en: e.target.value })}
                      />
                    </div>
                  ))}
                </div>
              </div>

              {/* ALWAYS-VISIBLE INLINE INTER-CHARACTER DIALOGUE EDITOR */}
              <div
                className="ap5-card"
                data-testid="cartoon-dialogue-editor"
                style={{ padding: 14, display: 'flex', flexDirection: 'column', gap: 12 }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                  <strong style={{ fontSize: 13.5, display: 'flex', alignItems: 'center', gap: 7 }}>
                    <MessageSquare size={15} color="var(--ap5-green)" /> Sahneler &amp; Karakterler Arası Diyaloglar (Tam Görünür &amp; Düzenlenebilir)
                  </strong>
                  <button type="button" data-testid="btn-add-cartoon-scene" className="ap5-btn" style={{ height: 27, fontSize: 11.5 }} onClick={handleAddScene}>
                    <Plus size={12} /> + Yeni Sahne Ekle
                  </button>
                </div>

                {scenes.map((sc, si) => (
                  <div
                    key={si}
                    style={{
                      padding: 12,
                      borderRadius: 11,
                      border: '0.5px solid var(--ap5-sep)',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 10,
                    }}
                  >
                    {/* Scene Header */}
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <strong style={{ fontSize: 13 }}>Sahne {si + 1}</strong>
                      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                        <label style={{ fontSize: 11.5, color: 'var(--ap5-label-2)' }}>Süre (sn):</label>
                        <input
                          type="number"
                          min={2}
                          max={30}
                          className="vf4-input"
                          style={{ width: 64, height: 30, padding: '2px 8px', lineHeight: 1.2, fontSize: 12 }}
                          value={sc.duration_sec}
                          onChange={(e) =>
                            setScenes((prev) =>
                              prev.map((x, idx) => (idx === si ? { ...x, duration_sec: Number(e.target.value) || 4 } : x)),
                            )
                          }
                        />
                        <select
                          className="vf4-input"
                          style={{ width: 125, height: 30, padding: '2px 8px', lineHeight: 1.2, fontSize: 12 }}
                          value={sc.sfx_cue || 'whoosh'}
                          onChange={(e) =>
                            setScenes((prev) =>
                              prev.map((x, idx) => (idx === si ? { ...x, sfx_cue: e.target.value } : x)),
                            )
                          }
                        >
                          {SFX_CUES.map((sfx) => (
                            <option key={sfx} value={sfx}>SFX: {sfx}</option>
                          ))}
                        </select>
                        <button
                          type="button"
                          data-testid={`btn-add-dialogue-${si}`}
                          className="ap5-btn"
                          style={{ height: 26, fontSize: 11.5 }}
                          onClick={() => handleAddDialogue(si)}
                        >
                          <Plus size={12} /> + Diyalog Ekle
                        </button>
                        <button type="button" className="ap5-icon-btn" aria-label="Sahneyi sil" onClick={() => handleRemoveScene(si)}>
                          <Trash2 size={13} />
                        </button>
                      </div>
                    </div>

                    {/* Visual Action */}
                    <div>
                      <label className="vf4-label">Görsel Aksiyon / Animasyon Sahnesi (EN)</label>
                      <input
                        className="vf4-input"
                        style={{ fontSize: 12 }}
                        value={sc.visual_action || ''}
                        onChange={(e) =>
                          setScenes((prev) =>
                            prev.map((x, idx) => (idx === si ? { ...x, visual_action: e.target.value } : x)),
                          )
                        }
                      />
                    </div>

                    {/* Dialogue Lines — ALWAYS VISIBLE */}
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
                      {(sc.dialogues || []).map((dl: any, di: number) => {
                        const clr = charColorMap[String(dl.speaker || '').trim().toLowerCase()] || CHAR_COLORS[di % CHAR_COLORS.length];
                        return (
                          <div
                            key={di}
                            style={{
                              padding: '8px 10px',
                              borderRadius: 9,
                              background: 'var(--ap5-fill-2)',
                              borderLeft: `4px solid ${clr}`,
                              display: 'flex',
                              flexDirection: 'column',
                              gap: 6,
                            }}
                          >
                            <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                              <select
                                data-testid={`dialogue-speaker-${si}-${di}`}
                                className="vf4-input"
                                style={{ width: 150, height: 30, padding: '2px 8px', lineHeight: 1.2, fontSize: 12, fontWeight: 650 }}
                                value={dl.speaker || ''}
                                onChange={(e) => handleUpdateDialogue(si, di, { speaker: e.target.value })}
                              >
                                {characters.map((c, cIdx) => (
                                  <option key={cIdx} value={c.name}>{c.name}</option>
                                ))}
                                <option value="Anlatıcı">Anlatıcı</option>
                              </select>
                              <select
                                className="vf4-input"
                                style={{ width: 145, height: 30, padding: '2px 8px', lineHeight: 1.2, fontSize: 11.8 }}
                                value={dl.emotion || 'dogal_anlatici'}
                                onChange={(e) => handleUpdateDialogue(si, di, { emotion: e.target.value })}
                              >
                                {EMOTIONS.map((em) => (
                                  <option key={em.id} value={em.id}>Duygu: {em.label}</option>
                                ))}
                              </select>
                              <select
                                className="vf4-input"
                                style={{ flex: 1, minWidth: 165, height: 30, padding: '2px 8px', lineHeight: 1.2, fontSize: 11.8 }}
                                value={dl.voice_key || ''}
                                onChange={(e) => handleUpdateDialogue(si, di, { voice_key: e.target.value })}
                                title="Satıra özel seslendirme seçimi"
                              >
                                <option value="">Ses: Karakterin varsayılan sesi</option>
                                {voices.map((v) => (
                                  <option key={v.voice_key} value={v.voice_key}>
                                    Ses: {v.name}
                                  </option>
                                ))}
                              </select>
                              <div style={{ display: 'flex', gap: 3 }}>
                                <button type="button" className="ap5-icon-btn" title="Yukarı taşı" onClick={() => handleMoveDialogue(si, di, -1)} disabled={di === 0}>
                                  <ArrowUp size={12} />
                                </button>
                                <button type="button" className="ap5-icon-btn" title="Aşağı taşı" onClick={() => handleMoveDialogue(si, di, 1)} disabled={di >= (sc.dialogues?.length || 1) - 1}>
                                  <ArrowDown size={12} />
                                </button>
                                <button type="button" className="ap5-icon-btn" title="Diyalogu sil" onClick={() => handleRemoveDialogue(si, di)}>
                                  <Trash2 size={12} />
                                </button>
                              </div>
                            </div>
                            <textarea
                              data-testid={`dialogue-text-${si}-${di}`}
                              className="vf4-input"
                              rows={2}
                              placeholder="Karakterin söyleyeceği replik..."
                              value={dl.text || ''}
                              onChange={(e) => handleUpdateDialogue(si, di, { text: e.target.value })}
                            />
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
