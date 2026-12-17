import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  BookmarkPlus,
  CalendarClock,
  FileText,
  Image as ImageIcon,
  Lock,
  Play,
  Plus,
  Save,
  Sparkles,
  Trash2,
  Unlock,
  Volume2,
  Wand2,
} from 'lucide-react';
import { api } from '../lib/api';

export type ControlMode = 'manual' | 'assisted' | 'auto';
export type VideoKind = 'single_video' | 'hybrid_video' | 'story_episode';
export type VisualEngineChoice = 'auto' | 'ai_image_sdxl' | '2d_motion' | '3d_blender' | 'broll';

export interface SceneItem {
  id: string;
  narration: string;
  visual_prompt: string;
  visual_engine?: VisualEngineChoice;
  preview_image_url?: string | null;
  duration_sec: number;
  locked: boolean;
}

export interface NewVideoPrefill {
  title?: string;
  subtitle?: string;
  selectedHook?: string;
  summary?: string;
  category?: string;
  trendId?: string;
  targetDurationSec?: number;
}

interface WizardConfig {
  video_kind: VideoKind;
  format_key: string;
  channel_id: string;
  aspect_ratio: '9:16' | '16:9';
  target_duration_sec: number;
  topic_title: string;
  subtitle: string;
  category: string;
  source_summary: string;
  trend_id?: string;
  selected_hook: string;
  script_body: string;
  scenes: SceneItem[];
  voice_engine: string;
  voice_variant: string;
  voice_profile_id: string;
  music_mood: string;
  subtitle_style: string;
  director_style: string;
  profile: 'final' | 'animatic';
  priority: number;
  cover_headline: string;
  ai_disclosure: boolean;
}

// Streamlined 3-Step Studio (eliminates 7-step click friction)
const STEPS = [
  { id: 0, label: '1. Fikir & Format' },
  { id: 1, label: '2. Canlı Storyboard & Ses' },
  { id: 2, label: '3. İncele & Üret' },
];

const CATEGORIES = [
  ['bilim', 'Bilim & Teknoloji'],
  ['uzay', 'Uzay & Kozmos'],
  ['tarih', 'Tarih & Gizem'],
  ['sinema', 'Sinema & Kültür'],
  ['finans', 'Finans & Ekonomi'],
  ['psikoloji', 'Psikoloji'],
  ['spor', 'Spor'],
  ['genel', 'Genel'],
];

// Clean single-stack voice engine (Pure VoxCPM2 48 kHz)
const VOICE_ENGINES = [
  ['voxcpm2', 'VoxCPM2 48 kHz (Yerel GPU · Tek Ses Motoru)'],
];

const VISUAL_ENGINE_LABELS: Array<[VisualEngineChoice, string]> = [
  ['auto', 'Otomatik Hibrit (Önerilen)'],
  ['ai_image_sdxl', 'AI Kare (SDXL-Turbo + 2.5D)'],
  ['2d_motion', '2D Yayın Grafiği'],
  ['3d_blender', '3D Blender Sinema'],
  ['broll', 'Stok / Yerel B-Roll'],
];

function defaultConfig(prefill?: NewVideoPrefill): WizardConfig {
  return {
    video_kind: 'single_video',
    format_key: 'belgesel_sinema',
    channel_id: '',
    aspect_ratio: '9:16',
    target_duration_sec: prefill?.targetDurationSec || 35,
    topic_title: prefill?.title || '',
    subtitle: prefill?.subtitle || '',
    category: prefill?.category || 'bilim',
    source_summary: prefill?.summary || '',
    trend_id: prefill?.trendId,
    selected_hook: prefill?.selectedHook || '',
    script_body: '',
    scenes: [
      {
        id: 'sc-1',
        narration: prefill?.selectedHook || '',
        visual_prompt: 'Sinematik açılış planı, yüksek kontrastlı dramatik ışık',
        visual_engine: 'auto',
        preview_image_url: null,
        duration_sec: 7,
        locked: false,
      },
      {
        id: 'sc-2',
        narration: '',
        visual_prompt: 'Konuya özel ana görsel anlatım ve detay çekimi',
        visual_engine: 'auto',
        preview_image_url: null,
        duration_sec: 12,
        locked: false,
      },
      {
        id: 'sc-3',
        narration: '',
        visual_prompt: 'Çarpıcı kapanış sahnesi ve görsel özet',
        visual_engine: 'auto',
        preview_image_url: null,
        duration_sec: 10,
        locked: false,
      },
    ],
    voice_engine: 'voxcpm2',
    voice_variant: 'dramatik',
    voice_profile_id: '',
    music_mood: 'auto',
    subtitle_style: 'cinema_warm_highlight',
    director_style: 'belgesel_sinema',
    profile: 'final',
    priority: 50,
    cover_headline: prefill?.title || '',
    ai_disclosure: true,
  };
}

export const NewVideoWizardPage: React.FC<{
  prefill?: NewVideoPrefill | null;
  onJobQueued: (jobId: string) => void;
  onOpenPublish: () => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ prefill, onJobQueued, onOpenPublish, notify }) => {
  const [step, setStep] = useState(0);
  const [mode, setMode] = useState<ControlMode>('manual');
  const [cfg, setCfg] = useState<WizardConfig>(() => defaultConfig(prefill || undefined));
  const [lockedFields, setLockedFields] = useState<Record<string, boolean>>({});
  const [userEdited, setUserEdited] = useState<Record<string, boolean>>({});

  const [channels, setChannels] = useState<any[]>([]);
  const [voiceClones, setVoiceClones] = useState<any[]>([]);
  const [drafts, setDrafts] = useState<any[]>([]);
  const [activeDraftId, setActiveDraftId] = useState<string | null>(null);
  const [hookSuggestions, setHookSuggestions] = useState<string[]>([]);

  const [audioPreviewUrl, setAudioPreviewUrl] = useState<string | null>(null);
  const [audioBusy, setAudioBusy] = useState(false);
  const [suggestBusy, setSuggestBusy] = useState(false);
  const [suggestLabel, setSuggestLabel] = useState('');
  const [rewritingSceneIdx, setRewritingSceneIdx] = useState<number | null>(null);
  const [imageGenIdx, setImageGenIdx] = useState<number | null>(null);
  const pendingRequest = useRef<{ config: string; key: string } | null>(null);
  const [submitBusy, setSubmitBusy] = useState(false);
  const [saveBusy, setSaveBusy] = useState(false);
  const [draftPanelOpen, setDraftPanelOpen] = useState(false);

  const loadBootstrap = useCallback(async () => {
    const [chRes, vcRes, drRes, defRes] = await Promise.allSettled([
      api.getChannels(),
      api.listVoiceClones(),
      api.listDrafts(),
      api.getProductionDefaults(),
    ]);
    if (chRes.status === 'fulfilled') setChannels(chRes.value.data || chRes.value.channels || []);
    if (vcRes.status === 'fulfilled') setVoiceClones(vcRes.value.profiles || vcRes.value.clones || vcRes.value.data || []);
    if (drRes.status === 'fulfilled') setDrafts(drRes.value.drafts || []);
    if (defRes.status === 'fulfilled' && defRes.value?.defaults && !prefill?.title) {
      const d = defRes.value.defaults;
      setCfg((prev) => ({
        ...prev,
        voice_engine: 'voxcpm2',
        voice_variant: d.voice_variant || prev.voice_variant,
        director_style: d.director_style || prev.director_style,
        subtitle_style: d.subtitle_style || prev.subtitle_style,
        music_mood: d.music_mood || prev.music_mood,
      }));
    }
  }, [prefill]);

  useEffect(() => {
    loadBootstrap();
  }, [loadBootstrap]);

  useEffect(() => {
    if (prefill?.title) {
      setCfg((prev) => ({
        ...prev,
        topic_title: prefill.title || prev.topic_title,
        subtitle: prefill.subtitle || prev.subtitle,
        selected_hook: prefill.selectedHook || prev.selected_hook,
        source_summary: prefill.summary || prev.source_summary,
        category: prefill.category || prev.category,
        trend_id: prefill.trendId,
        cover_headline: prefill.title || prev.cover_headline,
      }));
      setStep(0);
    }
  }, [prefill]);

  const handleChannelChange = (channelId: string) => {
    setCfg((p) => ({ ...p, channel_id: channelId }));
    try {
      const saved = window.localStorage.getItem(`vf_channel_mode:${channelId || 'default'}`);
      if (saved === 'manual' || saved === 'assisted' || saved === 'auto') {
        setMode(saved);
      }
    } catch {
      // ignore
    }
  };

  const handleModeChange = (nextMode: ControlMode) => {
    setMode(nextMode);
    try {
      window.localStorage.setItem(`vf_channel_mode:${cfg.channel_id || 'default'}`, nextMode);
    } catch {
      // ignore
    }
    notify(
      nextMode === 'manual'
        ? 'Manuel mod aktif: Hiçbir alan otomatik değiştirilmez.'
        : nextMode === 'assisted'
          ? 'Yardımlı mod aktif: Yalnız siz istediğinizde gerçek AI (Gemma-4-12B) önerir.'
          : 'Otomatik mod aktif: Boş ve kilitsiz alanlar gerçek AI ile doldurulur; kilitliler korunur.',
      'info',
    );
  };

  const toggleLock = (field: string) => {
    setLockedFields((prev) => ({ ...prev, [field]: !prev[field] }));
  };

  const updateUserField = <K extends keyof WizardConfig>(key: K, value: WizardConfig[K]) => {
    if (lockedFields[String(key)]) {
      notify('Bu alan kilitli. Düzenlemek için kilidi açın.', 'info');
      return;
    }
    setUserEdited((prev) => ({ ...prev, [String(key)]: true }));
    setCfg((prev) => ({ ...prev, [key]: value }));
  };

  const canAutoFillField = (field: string, currentVal: string) => {
    if (lockedFields[field]) return false;
    if (userEdited[field] && currentVal.trim().length > 0) return false;
    return true;
  };

  const mapLlmScenes = (rawScenes: any[], existingScenes: SceneItem[]): SceneItem[] =>
    rawScenes.map((s: any, idx: number) => {
      const old = existingScenes[idx];
      if (old?.locked) return old;
      return {
        id: old?.id || s.id || `sc-${idx + 1}`,
        narration: String(s.narration || s.dialogue_text || ''),
        visual_prompt: String(s.visual_prompt || 'Sinematik sahne'),
        visual_engine: (s.visual_engine || old?.visual_engine || 'auto') as VisualEngineChoice,
        preview_image_url: old?.preview_image_url || null,
        duration_sec: Number(s.duration_sec || 6),
        locked: false,
      };
    });

  // Real LLM AI Öner — zero fake JS strings
  const suggestField = async (
    field: 'full_draft' | 'subtitle' | 'selected_hook' | 'script_body' | 'scenes' | 'cover_headline',
    autoApply = false,
  ) => {
    if (field !== 'full_draft' && lockedFields[field]) {
      notify('Kilitli alan öneriyle değiştirilemez.', 'info');
      return;
    }
    const topic = cfg.topic_title.trim();
    if (!topic) {
      notify('Yapay zekâ önerisi için önce bir konu başlığı girin.', 'error');
      return;
    }

    const actionMap: Record<typeof field, 'full_draft' | 'subtitle' | 'hooks' | 'script' | 'scenes' | 'cover_headline'> = {
      full_draft: 'full_draft',
      subtitle: 'subtitle',
      selected_hook: 'hooks',
      script_body: 'script',
      scenes: 'scenes',
      cover_headline: 'cover_headline',
    };
    const labelMap: Record<typeof field, string> = {
      full_draft: 'Gemma-4-12B tam taslağı ve sahneleri kuruyor...',
      subtitle: 'Gemma-4-12B alt başlık yazıyor...',
      selected_hook: 'Gemma-4-12B 5 çarpıcı kanca hazırlıyor...',
      script_body: 'Gemma-4-12B Türkçe senaryo ve sahneleri yazıyor...',
      scenes: 'Gemma-4-12B senaryoyu sahnelere bölüyor...',
      cover_headline: 'Gemma-4-12B kapak başlığı öneriyor...',
    };

    setSuggestBusy(true);
    setSuggestLabel(labelMap[field]);
    try {
      const res = await api.aiSuggest({
        action: actionMap[field],
        topic_title: topic,
        subtitle: cfg.subtitle || undefined,
        source_summary: cfg.source_summary || undefined,
        selected_hook: cfg.selected_hook || undefined,
        script_body: cfg.script_body || undefined,
        category: cfg.category,
        format_key: cfg.format_key,
        target_duration_sec: cfg.target_duration_sec,
        aspect_ratio: cfg.aspect_ratio,
        scene_count: Math.max(4, Math.min(6, Math.round(cfg.target_duration_sec / 7))),
      });

      if (field === 'full_draft') {
        const hooks: string[] = res.hooks || [];
        if (hooks.length > 0) setHookSuggestions(hooks);
        setCfg((prev) => ({
          ...prev,
          subtitle: !lockedFields.subtitle && (res.subtitle || prev.subtitle) ? (res.subtitle || prev.subtitle) : prev.subtitle,
          selected_hook:
            !lockedFields.selected_hook && canAutoFillField('selected_hook', prev.selected_hook)
              ? (res.selected_hook || hooks[0] || prev.selected_hook)
              : prev.selected_hook,
          cover_headline:
            !lockedFields.cover_headline && canAutoFillField('cover_headline', prev.cover_headline)
              ? (res.cover_headline || prev.cover_headline)
              : prev.cover_headline,
          script_body: !lockedFields.script_body ? (res.script_body || prev.script_body) : prev.script_body,
          scenes: Array.isArray(res.scenes) && res.scenes.length > 0 ? mapLlmScenes(res.scenes, prev.scenes) : prev.scenes,
        }));
        setStep(1);
        notify(`Gemma-4-12B tüm taslağı hazırladı (${((res.latency_ms || 0) / 1000).toFixed(1)} sn).`, 'ok');
      } else if (field === 'selected_hook') {
        const hooks: string[] = res.hooks || [];
        setHookSuggestions(hooks);
        if ((autoApply || !cfg.selected_hook.trim()) && hooks[0]) {
          setCfg((p) => ({ ...p, selected_hook: hooks[0] }));
        }
        notify(`Gemma-4-12B ${hooks.length} Türkçe kanca üretti.`, 'ok');
      } else if (field === 'subtitle') {
        setCfg((p) => ({ ...p, subtitle: res.subtitle || p.subtitle }));
        notify('Alt başlık Gemma-4-12B ile güncellendi.', 'ok');
      } else if (field === 'cover_headline') {
        setCfg((p) => ({ ...p, cover_headline: res.cover_headline || p.cover_headline }));
        notify('Kapak başlığı Gemma-4-12B ile güncellendi.', 'ok');
      } else if (field === 'script_body' || field === 'scenes') {
        const nextScenes = Array.isArray(res.scenes) ? mapLlmScenes(res.scenes, cfg.scenes) : cfg.scenes;
        setCfg((prev) => ({
          ...prev,
          script_body:
            field === 'script_body' && !lockedFields.script_body
              ? (res.script_body || prev.script_body)
              : prev.script_body,
          scenes: nextScenes,
        }));
        notify('Senaryo ve sahne kartları Gemma-4-12B ile senkronize edildi.', 'ok');
      }
    } catch (err: any) {
      notify(err?.message || 'Yerel AI (Lemonade) yanıt vermedi; sunucu açık mı kontrol edin.', 'error');
    } finally {
      setSuggestBusy(false);
      setSuggestLabel('');
    }
  };

  const handleRewriteScene = async (
    idx: number,
    rewriteMode: 'yeniden_yaz' | 'daha_kisa' | 'daha_carpici' | 'daha_dramatik',
  ) => {
    const sc = cfg.scenes[idx];
    if (!sc || sc.locked) return;
    setRewritingSceneIdx(idx);
    try {
      const res = await api.aiSuggest({
        action: 'scene_rewrite',
        topic_title: cfg.topic_title.trim() || 'Video',
        scene_narration: sc.narration,
        scene_visual_prompt: sc.visual_prompt,
        rewrite_mode: rewriteMode,
      });
      setCfg((p) => ({
        ...p,
        scenes: p.scenes.map((it, j) =>
          j === idx
            ? {
                ...it,
                narration: res.narration || it.narration,
                visual_prompt: res.visual_prompt || it.visual_prompt,
              }
            : it,
        ),
      }));
      notify(`Sahne ${idx + 1} AI ile yenilendi.`, 'ok');
    } catch (err: any) {
      notify(err?.message || 'Sahne yeniden yazılamadı', 'error');
    } finally {
      setRewritingSceneIdx(null);
    }
  };

  const handlePreviewSceneImage = async (idx: number) => {
    const sc = cfg.scenes[idx];
    if (!sc) return;
    const prompt = (sc.visual_prompt || sc.narration || cfg.topic_title).trim();
    if (!prompt) {
      notify('Görsel üretmek için önce sahne açıklaması veya konu yazın.', 'error');
      return;
    }
    setImageGenIdx(idx);
    try {
      const res = await api.generateAiSceneImage({
        prompt,
        aspect_ratio: cfg.aspect_ratio,
        steps: 4,
      });
      setCfg((p) => ({
        ...p,
        scenes: p.scenes.map((it, j) =>
          j === idx ? { ...it, preview_image_url: `${res.preview_image_url || res.image_url}?t=${Date.now()}`, visual_engine: 'ai_image_sdxl' } : it,
        ),
      }));
      notify(`Sahne ${idx + 1} AI görseli SDXL-Turbo ile üretildi (${((res.latency_ms || 0) / 1000).toFixed(1)} sn).`, 'ok');
    } catch (err: any) {
      notify(err?.message || 'SDXL-Turbo görsel önizlemesi üretilemedi', 'error');
    } finally {
      setImageGenIdx(null);
    }
  };

  const handleVoicePreview = async () => {
    const sample =
      cfg.selected_hook.trim() ||
      cfg.scenes[0]?.narration?.trim() ||
      cfg.topic_title.trim() ||
      'Merhaba, bu yerel Türkçe ses önizleme kaydıdır.';
    setAudioBusy(true);
    try {
      const res = await api.synthesizeVoice({
        text: sample.slice(0, 260),
        engine: 'voxcpm2',
        variant: cfg.voice_variant,
        voice_profile_id: cfg.voice_profile_id || null,
      });
      if (res?.audio_url) {
        setAudioPreviewUrl(`${res.audio_url}?t=${Date.now()}`);
        notify('İlk cümle ses önizlemesi hazır.', 'ok');
      } else {
        notify('Ses sentezi tamamlandı ancak önizleme URL dönmedi.', 'info');
      }
    } catch (err: any) {
      notify(err?.message || 'Ses önizleme başarısız', 'error');
    } finally {
      setAudioBusy(false);
    }
  };

  const handleSaveDraft = async (isPreset = false, silent = false): Promise<string | null> => {
    setSaveBusy(true);
    try {
      const title = cfg.topic_title.trim() || (isPreset ? 'Yeni Önayar' : 'Adsız Video Taslağı');
      const lockedList = Object.entries(lockedFields)
        .filter(([, v]) => v)
        .map(([k]) => k);
      const payload = {
        title,
        control_mode: mode,
        channel_id: cfg.channel_id || null,
        step_index: step,
        is_preset: isPreset,
        config: cfg,
        locked_fields: lockedList,
      };
      let res: any;
      if (activeDraftId && !isPreset) {
        res = await api.updateDraft(activeDraftId, payload);
      } else {
        res = await api.createDraft(payload);
        if (!isPreset && res?.id) setActiveDraftId(res.id);
      }
      const listRes = await api.listDrafts();
      setDrafts(listRes.drafts || []);
      if (!silent) {
        notify(
          isPreset ? 'Önayar kaydedildi · Üretim başlatılmadı.' : 'Taslak kaydedildi · Üretim başlatılmadı.',
          'ok',
        );
      }
      return res?.id || activeDraftId;
    } catch (err: any) {
      notify(err?.message || 'Taslak kaydedilemedi', 'error');
      return null;
    } finally {
      setSaveBusy(false);
    }
  };

  const handleLoadDraft = (d: any) => {
    const loaded = d.config || {};
    setCfg({ ...defaultConfig(), ...loaded });
    setMode((d.control_mode as ControlMode) || 'manual');
    const lockMap: Record<string, boolean> = {};
    for (const k of d.locked_fields || []) lockMap[String(k)] = true;
    setLockedFields(lockMap);
    setActiveDraftId(d.is_preset ? null : d.id);
    setStep(Math.min(2, Number(d.step_index || 0)));
    setDraftPanelOpen(false);
    notify(`"${d.title}" yüklendi.`, 'info');
  };

  const handleDuplicateDraft = async (id: string) => {
    try {
      await api.duplicateDraft(id);
      const listRes = await api.listDrafts();
      setDrafts(listRes.drafts || []);
      notify('Taslak kopyalandı.', 'ok');
    } catch (err: any) {
      notify(err?.message || 'Kopyalama başarısız', 'error');
    }
  };

  const handleDeleteDraft = async (id: string) => {
    try {
      await api.deleteDraft(id);
      if (activeDraftId === id) setActiveDraftId(null);
      const listRes = await api.listDrafts();
      setDrafts(listRes.drafts || []);
      notify('Taslak silindi.', 'info');
    } catch (err: any) {
      notify(err?.message || 'Silinemedi', 'error');
    }
  };

  const handleEnqueueProduction = async () => {
    if (!cfg.topic_title.trim() || submitBusy) {
      notify('Sıraya eklemek için geçerli bir konu başlığı girin.', 'error');
      setStep(0);
      return;
    }
    setSubmitBusy(true);
    try {

      let res: any;
      if (cfg.video_kind === 'hybrid_video') {
        res = await api.proRenderHybridVideo({
          topic_title: cfg.topic_title.trim(),
          format_key: cfg.format_key,
          category: cfg.category,
          source_summary: cfg.source_summary.trim() || undefined,
          selected_hook: cfg.selected_hook.trim() || undefined,
          voice_engine: cfg.voice_engine,
          subtitle_style: cfg.subtitle_style,
          channel_id: cfg.channel_id || undefined,
          target_duration_sec: cfg.target_duration_sec,
          use_llm: true,
        });
      } else {
        const scenesOverride = cfg.scenes
          .filter((s) => s.narration.trim() || s.visual_prompt.trim())
          .map((s, idx) => ({
            scene_index: idx + 1,
            narration: s.narration.trim(),
            visual_prompt: s.visual_prompt.trim(),
            visual_engine: s.visual_engine || 'auto',
            duration_sec: s.duration_sec,
          }));
        const config = JSON.stringify(cfg);
        if (pendingRequest.current?.config !== config) {
          pendingRequest.current = { config, key: crypto.randomUUID() };
        }
        res = await api.produceSingleVideo(
          {
            topic_title: cfg.topic_title.trim(),
            subtitle: cfg.subtitle.trim() || 'Konuya özgü yerel sinematik video',
            selected_hook: cfg.selected_hook.trim() || undefined,
            source_summary: cfg.source_summary.trim() || undefined,
            trend_id: cfg.trend_id,
            category: cfg.category,
            director_style: cfg.director_style,
            voice_engine: cfg.voice_engine,
            voice_variant: cfg.voice_variant,
            voice_profile_id: cfg.voice_profile_id || null,
            profile: cfg.profile,
            target_duration_sec: cfg.target_duration_sec,
            music_mood: cfg.music_mood,
            subtitle_style: cfg.subtitle_style,
            aspect_ratio: cfg.aspect_ratio,
            channel_id: cfg.channel_id || undefined,
            priority: cfg.priority,
            scenes_override: scenesOverride.length > 0 ? scenesOverride : undefined,
          },
          pendingRequest.current.key,
        );
      }
      pendingRequest.current = null;
      notify('Video tek-slot üretim kuyruğuna eklendi (HTTP 202). Kuyruk açılıyor.', 'ok');
      onJobQueued(res.job_id);
    } catch (err: any) {
      notify(err?.message || 'Kuyruğa ekleme başarısız', 'error');
    } finally {
      setSubmitBusy(false);
    }
  };

  const handlePlanPublish = async () => {
    await handleSaveDraft(false, true);
    notify('Taslak kaydedildi · Yayın planlama ekranına yönlendiriliyor.', 'info');
    onOpenPublish();
  };

  const moveScene = (idx: number, dir: -1 | 1) => {
    const next = idx + dir;
    if (next < 0 || next >= cfg.scenes.length) return;
    setCfg((prev) => {
      const arr = [...prev.scenes];
      const [item] = arr.splice(idx, 1);
      arr.splice(next, 0, item);
      return { ...prev, scenes: arr };
    });
  };

  const FieldHeader: React.FC<{
    field: string;
    label: string;
    suggestTitle?: string;
    onSuggest?: () => void;
    onAuto?: () => void;
  }> = ({ field, label, suggestTitle = 'AI Öner', onSuggest, onAuto }) => (
    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 6, flexWrap: 'wrap' }}>
      <label className="vf4-label" style={{ margin: 0 }}>{label}</label>
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
        {onSuggest && (
          <button
            type="button"
            className="vf4-chip-mini"
            disabled={lockedFields[field] || suggestBusy}
            onClick={onSuggest}
          >
            <Sparkles size={12} /> {suggestTitle}
          </button>
        )}
        {onAuto && (
          <button
            type="button"
            className="vf4-chip-mini"
            disabled={lockedFields[field] || suggestBusy}
            onClick={onAuto}
          >
            <Wand2 size={12} /> Otomatik seç
          </button>
        )}
        <button
          type="button"
          className={`vf4-chip-mini ${lockedFields[field] ? 'locked' : ''}`}
          data-testid={`lock-${field}`}
          onClick={() => toggleLock(field)}
          aria-pressed={Boolean(lockedFields[field])}
        >
          {lockedFields[field] ? <Lock size={12} /> : <Unlock size={12} />}
          {lockedFields[field] ? 'Kilitli' : 'Kilitle'}
        </button>
      </div>
    </div>
  );

  const totalSceneDuration = cfg.scenes.reduce((acc, s) => acc + (Number(s.duration_sec) || 0), 0);

  return (
    <section className="vf4-page" data-testid="page-new-video">
      <div className="vf4-page-header">
        <div>
          <div className="vf4-eyebrow">TEK MODEL MİMARİSİ · GEMMA-4-12B · VOXCPM2 · WHISPER V3 · SDXL-TURBO</div>
          <h1 className="vf4-page-title">Yeni Video Stüdyosu (3 Adım)</h1>
          <p className="vf4-page-sub">
            Tüm <strong>AI Öner</strong> butonları gerçek yerel <strong>Gemma-4-12B</strong> modelini kullanır; kilitlediğiniz veya kendiniz yazdığınız alanlar korunur.
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <button
            type="button"
            className="vf4-btn-ghost"
            data-testid="toggle-drafts-panel"
            onClick={() => setDraftPanelOpen((v) => !v)}
          >
            <FileText size={15} /> Taslaklar ({drafts.length})
          </button>
          <button
            type="button"
            className="vf4-btn-ghost"
            data-testid="btn-save-draft-top"
            disabled={saveBusy}
            onClick={() => handleSaveDraft(false)}
          >
            <Save size={15} /> Yalnız taslak kaydet
          </button>
        </div>
      </div>

      {/* CONTROL MODES BAR */}
      <div className="vf4-surface-card" style={{ marginBottom: 14, display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 14, flexWrap: 'wrap' }}>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }} role="radiogroup" aria-label="Kontrol Modu">
          {(
            [
              ['manual', 'Manuel (Varsayılan)', 'Her karar sizde — yalnız istediğiniz butonda AI çalışır'],
              ['assisted', 'Yardımlı AI', 'İstediğiniz alanda gerçek AI önerisi üretir'],
              ['auto', 'Otomatik AI', 'Tüm boş & kilitsiz alanları tek tıkla doldurur'],
            ] as Array<[ControlMode, string, string]>
          ).map(([m, label, hint]) => (
            <button
              key={m}
              type="button"
              role="radio"
              aria-checked={mode === m}
              data-testid={`mode-${m}`}
              className={`vf4-mode-pill ${mode === m ? 'active' : ''}`}
              onClick={() => handleModeChange(m)}
              title={hint}
            >
              <span>{label}</span>
            </button>
          ))}
        </div>

        <button
          type="button"
          className="vf4-btn-secondary"
          data-testid="btn-ai-full-draft"
          disabled={suggestBusy}
          onClick={() => suggestField('full_draft', true)}
        >
          <Sparkles size={14} /> {suggestBusy ? (suggestLabel || 'AI Yazıyor...') : 'AI ile Tüm Taslağı Kur'}
        </button>
      </div>

      {/* SAVED DRAFTS DRAWER */}
      {draftPanelOpen && (
        <div className="vf4-surface-card" style={{ marginBottom: 14 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
            <strong>Kayıtlı Taslaklar ve Önayarlar</strong>
            <button type="button" className="vf4-chip-mini" onClick={() => handleSaveDraft(true)}>
              <BookmarkPlus size={13} /> Mevcut Ayarları Önayar Kaydet
            </button>
          </div>
          {drafts.length === 0 ? (
            <div className="vf4-muted">Henüz kaydedilmiş taslak veya önayar yok.</div>
          ) : (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: 10 }}>
              {drafts.map((d) => (
                <div key={d.id} className="vf4-mini-card">
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                    <strong style={{ fontSize: '0.9rem' }}>{d.title}</strong>
                    <span className="vf4-badge">{d.is_preset ? 'Önayar' : 'Taslak'}</span>
                  </div>
                  <div style={{ display: 'flex', gap: 6, marginTop: 8 }}>
                    <button type="button" className="vf4-chip-mini" onClick={() => handleLoadDraft(d)}>Aç</button>
                    <button type="button" className="vf4-chip-mini" onClick={() => handleDuplicateDraft(d.id)}>Çoğalt</button>
                    <button type="button" className="vf4-chip-mini danger" onClick={() => handleDeleteDraft(d.id)}>Sil</button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* 3-STEP HEADER */}
      <div className="vf4-stepper" style={{ marginBottom: 14 }}>
        {STEPS.map((st) => (
          <button
            key={st.id}
            type="button"
            data-testid={`wizard-step-${st.id}`}
            className={`vf4-step-pill ${step === st.id ? 'active' : step > st.id ? 'done' : ''}`}
            onClick={() => setStep(st.id)}
          >
            {st.label}
          </button>
        ))}
      </div>

      {/* MAIN STUDIO CARD */}
      <div className="vf4-surface-card">
        {/* STEP 1: FİKİR & FORMAT */}
        {step === 0 && (
          <div className="vf4-form-grid">
            <div>
              <FieldHeader field="topic_title" label="Video Konusu / Başlık Fikri (Zorunlu)" />
              <input
                type="text"
                data-testid="wiz-topic-title"
                className="vf4-input"
                placeholder="Örn: İstanbul Boğazı Altındaki Avrasya Tüneli Mühendisliği"
                value={cfg.topic_title}
                disabled={Boolean(lockedFields.topic_title)}
                onChange={(e) => updateUserField('topic_title', e.target.value)}
              />
            </div>

            <div>
              <FieldHeader
                field="subtitle"
                label="Alt Başlık / Odak Açısı"
                onSuggest={() => suggestField('subtitle', true)}
              />
              <input
                type="text"
                className="vf4-input"
                placeholder="Videonun temel vaadini 1 cümlede yazın veya 'AI Öner'e basın"
                value={cfg.subtitle}
                disabled={Boolean(lockedFields.subtitle)}
                onChange={(e) => updateUserField('subtitle', e.target.value)}
              />
            </div>

            <div className="vf4-two-col">
              <div>
                <label className="vf4-label" htmlFor="wiz-kind">Üretim Türü</label>
                <select
                  id="wiz-kind"
                  className="vf4-input"
                  value={cfg.video_kind}
                  onChange={(e) => updateUserField('video_kind', e.target.value as VideoKind)}
                >
                  <option value="single_video">Standart Video (Otomatik 2D/3D/AI Görsel)</option>
                  <option value="hybrid_video">Hibrit Belgesel (2.5D + 2D Grafik + 3D Blender)</option>
                </select>
              </div>
              <div>
                <label className="vf4-label" htmlFor="wiz-format">Anlatım Şablonu</label>
                <select
                  id="wiz-format"
                  className="vf4-input"
                  value={cfg.format_key}
                  onChange={(e) => updateUserField('format_key', e.target.value)}
                >
                  <option value="belgesel_sinema">Belgesel Sinema (Önerilen)</option>
                  <option value="myth_vs_fact">Efsane vs Gerçek</option>
                  <option value="comparison_ab">A vs B Bölünmüş Düello</option>
                  <option value="countdown_top5">Geri Sayım / Sıralama</option>
                  <option value="biography_60s">60 sn Biyografi & Zaman Çizelgesi</option>
                  <option value="news_brief">Hızlı Haber & Veri Özeti</option>
                </select>
              </div>
            </div>

            <div className="vf4-two-col">
              <div>
                <label className="vf4-label" htmlFor="wiz-cat">Kategori & Kanal</label>
                <div style={{ display: 'flex', gap: 8 }}>
                  <select
                    id="wiz-cat"
                    className="vf4-input"
                    value={cfg.category}
                    onChange={(e) => updateUserField('category', e.target.value)}
                  >
                    {CATEGORIES.map(([k, lbl]) => (
                      <option key={k} value={k}>{lbl}</option>
                    ))}
                  </select>
                  <select
                    aria-label="Kanal"
                    className="vf4-input"
                    value={cfg.channel_id}
                    onChange={(e) => handleChannelChange(e.target.value)}
                  >
                    <option value="">Varsayılan Kanal</option>
                    {channels.map((ch: any) => (
                      <option key={ch.id} value={ch.id}>{ch.brand_name || ch.name}</option>
                    ))}
                  </select>
                </div>
              </div>
              <div>
                <label className="vf4-label" htmlFor="wiz-aspect">Oran & Hedef Süre</label>
                <div style={{ display: 'flex', gap: 8 }}>
                  <select
                    id="wiz-aspect"
                    className="vf4-input"
                    value={cfg.aspect_ratio}
                    onChange={(e) => updateUserField('aspect_ratio', e.target.value as '9:16' | '16:9')}
                  >
                    <option value="9:16">9:16 Dikey (Shorts / Reels)</option>
                    <option value="16:9">16:9 Yatay (YouTube)</option>
                  </select>
                  <input
                    type="number"
                    min={15}
                    max={180}
                    className="vf4-input"
                    style={{ width: 96 }}
                    value={cfg.target_duration_sec}
                    onChange={(e) => updateUserField('target_duration_sec', Math.max(15, Math.min(180, Number(e.target.value) || 35)))}
                    aria-label="Hedef süre saniye"
                  />
                </div>
              </div>
            </div>

            <div>
              <FieldHeader field="source_summary" label="Kaynak Notları / Gerçek Veriler (İsteğe Bağlı)" />
              <textarea
                rows={3}
                className="vf4-input"
                placeholder="AI'nın senaryoda mutlaka kullanmasını istediğiniz kesin sayılar, tarihler veya notlar..."
                value={cfg.source_summary}
                disabled={Boolean(lockedFields.source_summary)}
                onChange={(e) => updateUserField('source_summary', e.target.value)}
              />
            </div>

            <div style={{ display: 'flex', gap: 10, justifyContent: 'flex-end', flexWrap: 'wrap', paddingTop: 4 }}>
              <button
                type="button"
                className="vf4-btn-ghost"
                onClick={() => setStep(1)}
              >
                Kendim Yazacağım →
              </button>
              <button
                type="button"
                className="vf4-btn-primary"
                disabled={suggestBusy || !cfg.topic_title.trim()}
                onClick={() => suggestField('full_draft', true)}
              >
                <Sparkles size={14} /> {suggestBusy ? (suggestLabel || 'Hazırlanıyor...') : 'AI ile Tüm Taslağı Kur ve Devam Et'}
              </button>
            </div>
          </div>
        )}

        {/* STEP 2: CANLI STORYBOARD, KANCA & SES */}
        {step === 1 && (
          <div className="vf4-form-grid">
            <div>
              <FieldHeader
                field="selected_hook"
                label="Açılış Kancası (İlk 3 Saniye)"
                suggestTitle="5 Kanca Öner"
                onSuggest={() => suggestField('selected_hook', true)}
              />
              <input
                type="text"
                data-testid="wiz-hook-input"
                className="vf4-input"
                placeholder="İlk 3 saniyede izleyiciyi durduracak cümle..."
                value={cfg.selected_hook}
                disabled={Boolean(lockedFields.selected_hook)}
                onChange={(e) => updateUserField('selected_hook', e.target.value)}
              />
              {hookSuggestions.length > 0 && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 5, marginTop: 8 }}>
                  <div className="vf4-muted" style={{ fontSize: '0.78rem' }}>Gemma-4-12B Kanca Önerileri (tıklayıp seçin):</div>
                  {hookSuggestions.map((hk, i) => (
                    <button
                      key={i}
                      type="button"
                      className="vf4-selectable-row"
                      style={{ textAlign: 'left', padding: '7px 11px', fontSize: '0.83rem' }}
                      onClick={() => updateUserField('selected_hook', hk)}
                    >
                      {i + 1}. {hk}
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div>
              <FieldHeader
                field="script_body"
                label="Senaryo Metni (Yazınca otomatik sahnelere bölebilirsiniz)"
                suggestTitle="Senaryo Öner"
                onSuggest={() => suggestField('script_body', true)}
              />
              <textarea
                rows={4}
                className="vf4-input"
                placeholder="Senaryonuzu yazın veya 'Senaryo Öner' ile Gemma-4-12B'ye yazdırın..."
                value={cfg.script_body}
                disabled={Boolean(lockedFields.script_body)}
                onChange={(e) => updateUserField('script_body', e.target.value)}
              />
            </div>

            {/* SYNCHRONIZED STORYBOARD CARDS */}
            <div>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
                <strong>Sahne Storyboard ({cfg.scenes.length} sahne · {totalSceneDuration.toFixed(1)} sn)</strong>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  <button
                    type="button"
                    className="vf4-chip-mini"
                    disabled={suggestBusy}
                    onClick={() => suggestField('scenes', true)}
                  >
                    <Sparkles size={12} /> Senaryodan Sahnelere Böl
                  </button>
                  <button
                    type="button"
                    className="vf4-chip-mini"
                    onClick={() =>
                      setCfg((p) => ({
                        ...p,
                        scenes: [
                          ...p.scenes,
                          {
                            id: `sc-${Date.now()}`,
                            narration: '',
                            visual_prompt: '',
                            visual_engine: 'auto',
                            preview_image_url: null,
                            duration_sec: 6,
                            locked: false,
                          },
                        ],
                      }))
                    }
                  >
                    <Plus size={12} /> Sahne Ekle
                  </button>
                </div>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {cfg.scenes.map((sc, idx) => (
                  <div key={sc.id} className="vf4-mini-card" data-testid={`scene-card-${idx}`}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8, gap: 8, flexWrap: 'wrap' }}>
                      <strong>Sahne {idx + 1}</strong>
                      <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
                        <button
                          type="button"
                          className="vf4-chip-mini"
                          disabled={sc.locked || rewritingSceneIdx === idx}
                          onClick={() => handleRewriteScene(idx, 'daha_carpici')}
                        >
                          <Sparkles size={11} /> {rewritingSceneIdx === idx ? 'Yazıyor...' : 'Daha Çarpıcı'}
                        </button>
                        <button
                          type="button"
                          className="vf4-chip-mini"
                          disabled={sc.locked || rewritingSceneIdx === idx}
                          onClick={() => handleRewriteScene(idx, 'daha_kisa')}
                        >
                          Daha Kısa
                        </button>
                        <button
                          type="button"
                          className="vf4-chip-mini"
                          disabled={imageGenIdx === idx}
                          onClick={() => handlePreviewSceneImage(idx)}
                          data-testid={`btn-scene-ai-image-${idx}`}
                        >
                          <ImageIcon size={11} /> {imageGenIdx === idx ? 'SDXL Üretiyor...' : 'AI Görsel Önizle'}
                        </button>
                        <button type="button" className="vf4-chip-mini" disabled={idx === 0} onClick={() => moveScene(idx, -1)} aria-label="Yukarı taşı">
                          <ArrowUp size={12} />
                        </button>
                        <button type="button" className="vf4-chip-mini" disabled={idx === cfg.scenes.length - 1} onClick={() => moveScene(idx, 1)} aria-label="Aşağı taşı">
                          <ArrowDown size={12} />
                        </button>
                        <button
                          type="button"
                          className={`vf4-chip-mini ${sc.locked ? 'locked' : ''}`}
                          onClick={() =>
                            setCfg((p) => ({
                              ...p,
                              scenes: p.scenes.map((it, j) => (j === idx ? { ...it, locked: !it.locked } : it)),
                            }))
                          }
                        >
                          {sc.locked ? <Lock size={11} /> : <Unlock size={11} />}
                        </button>
                        <button
                          type="button"
                          className="vf4-chip-mini danger"
                          disabled={cfg.scenes.length <= 1 || sc.locked}
                          onClick={() => setCfg((p) => ({ ...p, scenes: p.scenes.filter((_, j) => j !== idx) }))}
                          aria-label="Sahneyi sil"
                        >
                          <Trash2 size={12} />
                        </button>
                      </div>
                    </div>

                    <div className="vf4-two-col">
                      <textarea
                        rows={2}
                        className="vf4-input"
                        placeholder="Türkçe dış ses cümlesi..."
                        value={sc.narration}
                        disabled={sc.locked}
                        onChange={(e) =>
                          setCfg((p) => ({
                            ...p,
                            scenes: p.scenes.map((it, j) => (j === idx ? { ...it, narration: e.target.value } : it)),
                          }))
                        }
                      />
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                        <input
                          type="text"
                          className="vf4-input"
                          placeholder="Görsel sahne yönü (SDXL-Turbo / 2D / 3D)..."
                          value={sc.visual_prompt}
                          disabled={sc.locked}
                          onChange={(e) =>
                            setCfg((p) => ({
                              ...p,
                              scenes: p.scenes.map((it, j) => (j === idx ? { ...it, visual_prompt: e.target.value } : it)),
                            }))
                          }
                        />
                        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                          <select
                            className="vf4-input"
                            value={sc.visual_engine || 'auto'}
                            disabled={sc.locked}
                            onChange={(e) =>
                              setCfg((p) => ({
                                ...p,
                                scenes: p.scenes.map((it, j) =>
                                  j === idx ? { ...it, visual_engine: e.target.value as VisualEngineChoice } : it,
                                ),
                              }))
                            }
                          >
                            {VISUAL_ENGINE_LABELS.map(([k, lbl]) => (
                              <option key={k} value={k}>{lbl}</option>
                            ))}
                          </select>
                          <input
                            type="number"
                            min={2}
                            max={30}
                            className="vf4-input"
                            style={{ width: 78 }}
                            value={sc.duration_sec}
                            disabled={sc.locked}
                            onChange={(e) =>
                              setCfg((p) => ({
                                ...p,
                                scenes: p.scenes.map((it, j) => (j === idx ? { ...it, duration_sec: Number(e.target.value) || 5 } : it)),
                              }))
                            }
                            aria-label="Sahne süresi"
                          />
                        </div>
                      </div>
                    </div>

                    {sc.preview_image_url && (
                      <div style={{ marginTop: 8, display: 'flex', alignItems: 'center', gap: 10 }}>
                        <img
                          src={sc.preview_image_url}
                          alt={`Sahne ${idx + 1} AI Önizleme`}
                          style={{ width: 88, height: 88, objectFit: 'cover', borderRadius: 8, border: '1px solid var(--ap5-sep)' }}
                        />
                        <span className="vf4-muted" style={{ fontSize: '0.78rem' }}>
                          SDXL-Turbo yerel önizleme karesi hazır (2.5D paralaks ile hareketlendirilir).
                        </span>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>

            {/* SES, MÜZİK & KAPAK — AYNI ADIMDA */}
            <div className="vf4-mini-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <strong>Ses, Altyazı &amp; Kapak</strong>
              <div className="vf4-two-col">
                <div>
                  <label className="vf4-label" htmlFor="wiz-voice-eng">Ses Motoru</label>
                  <select
                    id="wiz-voice-eng"
                    className="vf4-input"
                    value={cfg.voice_engine}
                    onChange={(e) => updateUserField('voice_engine', e.target.value)}
                  >
                    {VOICE_ENGINES.map(([k, lbl]) => (
                      <option key={k} value={k}>{lbl}</option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="vf4-label" htmlFor="wiz-voice-var">Anlatım Tonu &amp; Müzik</label>
                  <div style={{ display: 'flex', gap: 8 }}>
                    <select
                      id="wiz-voice-var"
                      className="vf4-input"
                      value={cfg.voice_variant}
                      onChange={(e) => updateUserField('voice_variant', e.target.value)}
                    >
                      <option value="dramatik">Dramatik / Sinematik</option>
                      <option value="yuksek_enerji">Yüksek Enerji</option>
                      <option value="normal">Doğal / Belgesel</option>
                    </select>
                    <select
                      aria-label="Müzik atmosferi"
                      className="vf4-input"
                      value={cfg.music_mood}
                      onChange={(e) => updateUserField('music_mood', e.target.value)}
                    >
                      <option value="auto">Otomatik Müzik</option>
                      <option value="cinematic_tension">Sinematik Gerilim</option>
                      <option value="ambient_space">Uzay Ambiyans</option>
                      <option value="none">Müziksiz</option>
                    </select>
                  </div>
                </div>
              </div>

              {voiceClones.filter((vc: any) => !vc.revoked && (vc.engine_name === 'voxcpm2' || vc.source_kind === 'voice_design')).length > 0 && (
                <div>
                  <label className="vf4-label" htmlFor="wiz-voice-clone">Bu videonun anlatıcısı (VoxCPM2)</label>
                  <select
                    id="wiz-voice-clone"
                    className="vf4-input"
                    value={cfg.voice_profile_id}
                    onChange={(e) => updateUserField('voice_profile_id', e.target.value)}
                  >
                    <option value="">Varsayılan anlatıcıyı kullan</option>
                    {voiceClones
                      .filter((vc: any) => !vc.revoked && (vc.engine_name === 'voxcpm2' || vc.source_kind === 'voice_design'))
                      .map((vc: any) => (
                        <option key={vc.id} value={vc.id}>{vc.display_name || vc.name || vc.id}{vc.is_default ? " (varsayılan)" : ""}</option>
                      ))}
                  </select>
                  {Object.values(voiceClones.find(v=>v.id===cfg.voice_profile_id && !v.revoked)?.previews || {}).slice(0,1).map(src=><audio key={String(src)} controls preload="none" aria-label="Seçilen anlatıcıyı dinle" src={String(src)} />)}
                </div>
              )}

              <div>
                <FieldHeader
                  field="cover_headline"
                  label="Kapak Başlığı"
                  onSuggest={() => suggestField('cover_headline', true)}
                />
                <input
                  type="text"
                  className="vf4-input"
                  value={cfg.cover_headline}
                  disabled={Boolean(lockedFields.cover_headline)}
                  onChange={(e) => updateUserField('cover_headline', e.target.value)}
                />
              </div>

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <button type="button" className="vf4-btn-secondary" disabled={audioBusy} onClick={handleVoicePreview}>
                  <Volume2 size={14} /> {audioBusy ? 'Sentezleniyor...' : 'İlk Cümleyi Dinle'}
                </button>
                <span className="vf4-muted" style={{ fontSize: '0.78rem' }}>
                  Altyazılar Whisper-Large-v3-Turbo ile otomatik senkronize edilir.
                </span>
              </div>
              {audioPreviewUrl && <audio controls src={audioPreviewUrl} style={{ width: '100%' }} />}
            </div>
          </div>
        )}

        {/* STEP 3: İNCELE & ÜRET */}
        {step === 2 && (
          <div className="vf4-form-grid">
            <div className="vf4-mini-card">
              <strong style={{ display: 'block', marginBottom: 10 }}>Tek-Model Üretim Özeti (Sıraya Eklenecek)</strong>
              <div className="vf4-summary-grid">
                <div><span className="vf4-muted">Başlık:</span> <strong>{cfg.topic_title || '—'}</strong></div>
                <div><span className="vf4-muted">Tür / Oran:</span> <strong>{cfg.video_kind === 'hybrid_video' ? 'Hibrit 2D/3D' : 'Standart'} · {cfg.aspect_ratio}</strong></div>
                <div><span className="vf4-muted">Ana Beyin:</span> <strong>Gemma-4-12B-it (ctx 8192)</strong></div>
                <div><span className="vf4-muted">Ses / Altyazı:</span> <strong>{cfg.voice_engine} · Whisper V3 Turbo</strong></div>
                <div><span className="vf4-muted">Sahne Sayısı:</span> <strong>{cfg.scenes.length} sahne ({totalSceneDuration.toFixed(1)} sn)</strong></div>
                <div><span className="vf4-muted">Kapak Metni:</span> <strong>{cfg.cover_headline || cfg.topic_title || '—'}</strong></div>
              </div>
            </div>

            <div className="vf4-two-col">
              <div>
                <label className="vf4-label" htmlFor="wiz-dir">Yönetmen Stili</label>
                <select
                  id="wiz-dir"
                  className="vf4-input"
                  value={cfg.director_style}
                  onChange={(e) => updateUserField('director_style', e.target.value)}
                >
                  <option value="belgesel_sinema">Belgesel Sinema (Koyu Grafik)</option>
                  <option value="biyografi_portre">Biyografi & Portre</option>
                  <option value="bilim_laboratuvar">Bilim & Uzay 3B</option>
                  <option value="hizli_shorts">Hızlı Kısa Video</option>
                </select>
              </div>
              <div>
                <label className="vf4-label" htmlFor="wiz-prof">Çıktı Kalitesi</label>
                <select
                  id="wiz-prof"
                  className="vf4-input"
                  value={cfg.profile}
                  onChange={(e) => updateUserField('profile', e.target.value as 'final' | 'animatic')}
                >
                  <option value="final">Final 1080p Kalite</option>
                  <option value="animatic">Hızlı Taslak (Animatic)</option>
                </select>
              </div>
            </div>

            <label style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: '0.88rem', cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={cfg.ai_disclosure}
                onChange={(e) => setCfg((p) => ({ ...p, ai_disclosure: e.target.checked }))}
              />
              Yapay zekâ / sentetik medya şeffaflık beyanını yayın meta verisine ekle (önerilir)
            </label>

            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', paddingTop: 6 }}>
              <button
                type="button"
                className="vf4-btn-primary"
                data-testid="btn-final-enqueue"
                disabled={submitBusy || !cfg.topic_title.trim()}
                onClick={handleEnqueueProduction}
              >
                <Play size={15} /> {submitBusy ? 'Sıraya alınıyor...' : 'Üretimi Başlat (Sıraya Ekle)'}
              </button>
              <button
                type="button"
                className="vf4-btn-secondary"
                data-testid="btn-final-save-draft"
                disabled={saveBusy}
                onClick={() => handleSaveDraft(false)}
              >
                <Save size={15} /> Yalnız taslak kaydet
              </button>
              <button
                type="button"
                className="vf4-btn-ghost"
                data-testid="btn-final-plan-publish"
                disabled={saveBusy}
                onClick={handlePlanPublish}
              >
                <CalendarClock size={15} /> Yayın planla
              </button>
            </div>
          </div>
        )}

        {/* FOOTER NAVIGATION */}
        <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 18, paddingTop: 14, borderTop: '1px solid var(--vf4-border)' }}>
          <button
            type="button"
            className="vf4-btn-ghost"
            disabled={step === 0}
            onClick={() => setStep((s) => Math.max(0, s - 1))}
          >
            ← Önceki Adım
          </button>
          {step < STEPS.length - 1 ? (
            <button
              type="button"
              className="vf4-btn-primary"
              data-testid="wizard-next-btn"
              onClick={() => setStep((s) => Math.min(STEPS.length - 1, s + 1))}
            >
              Sonraki Adım →
            </button>
          ) : (
            <span className="vf4-muted" style={{ fontSize: '0.82rem' }}>Hazırsanız üretimi başlatın veya taslak olarak saklayın.</span>
          )}
        </div>
      </div>
    </section>
  );
};
