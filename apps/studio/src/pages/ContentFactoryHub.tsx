import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  Award,
  Brain,
  CheckCircle2,
  Cpu,
  Download,
  Film,
  Flame,
  FolderUp,
  Gauge,
  KeyRound,
  Layers,
  MessageSquareText,
  Moon,
  Palette,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Swords,
  Trash2,
  TrendingUp,
  Upload,
  Volume2,
  Wand2,
  Zap,
} from 'lucide-react';
import { api } from '../lib/api';

type FactorySubTab = 'hybrid' | 'ai_engines' | 'brand_dna' | 'growth' | 'night_factory';

const FORMAT_OPTIONS = [
  { key: 'belgesel_sinema', label: 'Sinematik Belgesel (Harita + 2.5D/3D)' },
  { key: 'myth_vs_fact', label: 'Mit vs Gerçek (Yüksek Yorum)' },
  { key: 'comparison_ab', label: 'A vs B Bölünmüş Karşılaştırma' },
  { key: 'countdown_top5', label: 'Top 5 → 1 Geri Sayım' },
  { key: 'biography_60s', label: '60 Saniyede Biyografi & Dönüm Noktası' },
  { key: 'news_brief', label: 'Son Dakika Bilgi & Analiz Kartı' },
];

const TEMPLATE_2D_OPTIONS = [
  { key: 'map_zoom', label: 'Harita & Rota Zoom' },
  { key: 'myth_vs_fact', label: 'Mit vs Gerçek Kartı' },
  { key: 'comparison_ab', label: 'A vs B Karşılaştırma' },
  { key: 'doc_highlight', label: 'Belge / Gazete Fosforlu Kalem' },
  { key: 'countdown_top5', label: 'Top 5 → 1 Sıralama' },
  { key: 'biography_card', label: 'Biyografi & Zaman Çizelgesi' },
  { key: 'news_brief', label: 'Haber & Metrik Kartı' },
];

const CATEGORY_OPTIONS = [
  { key: 'bilim', label: 'Bilim & Uzay' },
  { key: 'ekonomi', label: 'Ekonomi & Finans' },
  { key: 'teknoloji', label: 'Yapay Zekâ & Teknoloji' },
  { key: 'tarih', label: 'Tarih & Gizem' },
  { key: 'spor', label: 'Spor & Analiz' },
  { key: 'oyun', label: 'Oyun & E-Spor' },
];

const SUBTITLE_STYLE_OPTIONS = [
  { key: 'viral_pop_amber', label: 'Viral Pop Kehribar (Kelime Kelime)' },
  { key: 'cinema_warm_highlight', label: 'Sinema Sıcak Vurgu' },
  { key: 'modern_bold', label: 'Modern Kalın Sayı Vurgulu' },
  { key: 'minimal_clean', label: 'Minimal Temiz Belgesel' },
];

const ASSET_CATEGORIES = [
  { key: 'ALL', label: 'Tümü' },
  { key: 'music', label: 'Müzik' },
  { key: 'broll', label: 'B-Roll Video' },
  { key: 'logo', label: 'Logo / Filigran' },
  { key: 'font', label: 'Font (.ttf/.otf)' },
  { key: 'intro_outro', label: 'Intro / Outro' },
];

const ROLE_LABELS: Record<string, { title: string; desc: string }> = {
  creative_script: { title: 'Yaratıcı Türkçe Senarist', desc: 'Akıcı belgesel / viral metin, ton ve hikâye kurgusu' },
  director_json: { title: 'JSON Sahne Yönetmeni', desc: '2D/2.5D/3D sahne planı, zamanlama ve görsel yönetmenlik' },
  fact_check: { title: 'Fact-Check & Kaynak Denetçisi', desc: 'İddia doğrulama, riskli abartı temizliği ve kaynak rozeti' },
  fast_hooks: { title: 'Hızlı Kanca & Trend Yazarı', desc: 'İlk 3 saniye kancaları ve Trend Radar başlıkları' },
  vlm_qc: { title: 'Görsel / Kapak Denetçisi (VLM)', desc: 'Kare kalite kontrolü ve %25 mobil kapak puanlama' },
  comment_miner: { title: 'Yorum Madencisi & Devam Yazarı', desc: 'İzleyici sorularından Bölüm 2-3-4 üretimi' },
};

const SAMPLE_ANALYTICS_CSV = `title,platform,views,avg_view_duration_sec,retention_3s_pct,ctr_pct,likes,comments,format_key,hook_style
İstanbul Boğazı Altındaki Gizli Tünel,youtube_shorts,142000,34.2,84,9.1,11400,620,belgesel_sinema,merak_sorusu
Kahve Hakkında 3 Yanlış Bilgi,youtube_shorts,98500,29.5,79,8.4,7200,510,myth_vs_fact,yanilgi_kirici
2026 Yapay Zeka Çipleri A vs B,instagram_reels,64000,31.0,76,7.8,4800,340,comparison_ab,kiyaslama
`;

const SAMPLE_COMMENTS_TEXT = `Harika olmuş ama 2. bölümde Marmaray ile Avrasya tünelinin deprem testini de anlatır mısın?
Bence A seçeneği daha mantıklı, bunu biraz daha detaylı kıyaslasanız süper olur.
Devamı gelsin! Bölüm 2 ne zaman geliyor? Özellikle maliyet karşılaştırmasını merak ediyorum.
İnanılmaz bilgi, peki dünyanın en derin deniz altı tüneli hangisi? Onu da çek!
`;

export const ContentFactoryHub: React.FC<{
  onOpenProjects?: () => void;
  onOpenQueue?: (jobId?: string) => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ onOpenProjects, onOpenQueue, notify }) => {
  const [subTab, setSubTab] = useState<FactorySubTab>('hybrid');

  // --- Shared lookups ---
  const [aiRolesData, setAiRolesData] = useState<any | null>(null);
  const [roleDraft, setRoleDraft] = useState<Record<string, string>>({});
  const [visualStatus, setVisualStatus] = useState<any | null>(null);
  const [sfxItems, setSfxItems] = useState<any[]>([]);
  const [dnaProfiles, setDnaProfiles] = useState<any[]>([]);
  const [brandAssets, setBrandAssets] = useState<any[]>([]);
  const [assetStorage, setAssetStorage] = useState<any | null>(null);
  const [nightState, setNightState] = useState<any | null>(null);
  const [bundlesList, setBundlesList] = useState<any[]>([]);

  // --- Tab 1: Hybrid 2D/3D Studio state ---
  const [topicTitle, setTopicTitle] = useState('İstanbul Boğazı Altındaki Gizli Mühendislik Harikası');
  const [sourceSummary, setSourceSummary] = useState(
    'Avrasya ve Marmaray tünelleri deniz tabanının 106 metre altında iki kıtayı yüksek sismik dayanımla bağlıyor.',
  );
  const [selectedHook, setSelectedHook] = useState('');
  const [formatKey, setFormatKey] = useState('belgesel_sinema');
  const [category, setCategory] = useState('bilim');
  const [channelKey, setChannelKey] = useState('bilim_3d');
  const [voiceEngine, setVoiceEngine] = useState('voxcpm2');
  const [voiceId, setVoiceId] = useState('tr_voxcpm2_belgesel_erkek');
  const [subtitleStyle, setSubtitleStyle] = useState('viral_pop_amber');
  const [durationSec, setDurationSec] = useState(32);
  const [enableMascot, setEnableMascot] = useState(false);
  const [enableSfx, setEnableSfx] = useState(true);
  const [useLlm, setUseLlm] = useState(true);
  const [scriptBusy, setScriptBusy] = useState(false);
  const [scriptResult, setScriptResult] = useState<any | null>(null);
  const [renderBusy, setRenderBusy] = useState(false);
  const [hybridRenderResult, setHybridRenderResult] = useState<any | null>(null);

  // 2D Previewer
  const [previewTemplate, setPreviewTemplate] = useState('myth_vs_fact');
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewVideoUrl, setPreviewVideoUrl] = useState<string | null>(null);
  const [playingSfx, setPlayingSfx] = useState<string | null>(null);
  const sfxAudioRef = useRef<HTMLAudioElement | null>(null);

  // --- Tab 2: Multi-AI & Cloud Keys ---
  const [savingRoles, setSavingRoles] = useState(false);
  const [cloudProvider, setCloudProvider] = useState<'veo3' | 'kling' | 'runway' | 'sora'>('veo3');
  const [cloudKeyInput, setCloudKeyInput] = useState('');
  const [cloudOptIn, setCloudOptIn] = useState(false);
  const [savingCloud, setSavingCloud] = useState(false);

  // --- Tab 3: Channel DNA & Brand Asset Vault ---
  const [selectedDnaKey, setSelectedDnaKey] = useState('bilim_3d');
  const [dnaForm, setDnaForm] = useState<any>({
    name: 'Bilim & 3B Belgesel',
    description: 'Harita + 3D kesit ağırlıklı sinematik bilgi kanalı',
    accent_hex: '#38BDF8',
    secondary_hex: '#E5A94C',
    visual_mix: { pct_2d: 30, pct_2_5d: 20, pct_3d: 50 },
    voice_engine: 'voxcpm2',
    subtitle_style: 'viral_pop_amber',
    format_default: 'belgesel_sinema',
    mascot_enabled: false,
    source_badge_enabled: true,
  });
  const [savingDna, setSavingDna] = useState(false);
  const [assetFilter, setAssetFilter] = useState('ALL');
  const [uploadCategory, setUploadCategory] = useState('music');
  const [uploadName, setUploadName] = useState('');
  const [uploadTags, setUploadTags] = useState('');
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadingAsset, setUploadingAsset] = useState(false);
  const assetInputRef = useRef<HTMLInputElement | null>(null);

  // --- Tab 4: Growth & Weekly 5-Video Pack ---
  const [packNiche, setPackNiche] = useState('Yapay Zeka ve Finans');
  const [packFocus, setPackFocus] = useState('');
  const [packAutoNight, setPackAutoNight] = useState(false);
  const [packUseLlm, setPackUseLlm] = useState(true);
  const [packBusy, setPackBusy] = useState(false);
  const [weeklyPack, setWeeklyPack] = useState<any | null>(null);
  const [monetizationData, setMonetizationData] = useState<any | null>(null);

  const [abHooksText, setAbHooksText] = useState(
    'Herkes bunu yanlış biliyor: 2026 yılında 3 saniyede servet kuralı değişti!\nBugün biraz finans ve yapay zeka konuşacağız.\nNeden 10 kişiden 9\'u bu gizli hatayı fark etmeden her ay zaman kaybediyor?',
  );
  const [abBundleId, setAbBundleId] = useState('');
  const [abUseVlm, setAbUseVlm] = useState(false);
  const [abBusy, setAbBusy] = useState(false);
  const [abResult, setAbResult] = useState<any | null>(null);

  const [smartTrends, setSmartTrends] = useState<any | null>(null);
  const [memoryData, setMemoryData] = useState<any | null>(null);
  const [csvText, setCsvText] = useState('');
  const [importingCsv, setImportingCsv] = useState(false);
  const [commentsText, setCommentsText] = useState(SAMPLE_COMMENTS_TEXT);
  const [miningBusy, setMiningBusy] = useState(false);
  const [mineResult, setMineResult] = useState<any | null>(null);

  // --- Tab 5: Night Factory ---
  const [nightTopicsText, setNightTopicsText] = useState(
    'Ay\'ın Karanlık Yüzündeki Gizli Su Rezervleri\nTürkiye\'nin İlk Derin Deniz Araştırma Gemisi\nKahve Hakkında Herkesin Yanlış Bildiği 3 Gerçek',
  );
  const [nightBusy, setNightBusy] = useState(false);
  const [nightRunResult, setNightRunResult] = useState<any | null>(null);
  const [nightTempLimit, setNightTempLimit] = useState(80);
  const [nightEnabled, setNightEnabled] = useState(true);

  const loadCoreData = useCallback(async () => {
    const [rolesR, visR, sfxR, dnaR, assetsR, nightR, bunR] = await Promise.allSettled([
      api.getFactoryAIRoles(),
      api.getFactoryVisualStatus(),
      api.listFactorySFX(),
      api.listFactoryChannelDNA(),
      api.listFactoryBrandAssets(),
      api.getFactoryNightState(),
      api.listBundles('ALL', false),
    ]);
    if (rolesR.status === 'fulfilled') {
      setAiRolesData(rolesR.value);
      const map: Record<string, string> = {};
      const rolesObj = rolesR.value?.roles || {};
      Object.entries(rolesObj).forEach(([k, v]: [string, any]) => {
        map[k] = v?.resolved_model || v?.active_model || v?.model_id || '';
      });
      setRoleDraft(map);
    }
    if (visR.status === 'fulfilled') setVisualStatus(visR.value);
    if (sfxR.status === 'fulfilled') setSfxItems(sfxR.value?.items || []);
    if (dnaR.status === 'fulfilled') {
      const list = dnaR.value?.profiles || [];
      setDnaProfiles(list);
      if (list.length > 0) {
        const match = list.find((p: any) => p.channel_key === selectedDnaKey) || list[0];
        if (match) {
          setSelectedDnaKey(match.channel_key);
          setDnaForm(match);
        }
      }
    }
    if (assetsR.status === 'fulfilled') {
      setBrandAssets(assetsR.value?.items || []);
      setAssetStorage(assetsR.value?.storage || null);
    }
    if (nightR.status === 'fulfilled') {
      setNightState(nightR.value);
      setNightTempLimit(Number(nightR.value?.max_gpu_temp_c || 80));
      setNightEnabled(Boolean(nightR.value?.enabled ?? true));
    }
    if (bunR.status === 'fulfilled') {
      const list = bunR.value?.bundles || [];
      setBundlesList(list);
      if (list.length > 0 && !abBundleId) setAbBundleId(list[0].id);
    }
  }, [selectedDnaKey, abBundleId]);

  useEffect(() => {
    loadCoreData();
  }, []);

  const loadGrowthExtras = useCallback(async () => {
    const [stR, memR, monR] = await Promise.allSettled([
      api.getFactorySmartTrends(8, 0),
      api.getFactoryPerformanceMemory(),
      api.proMonetizationScore({ topic_title: packNiche, category: 'ekonomi', format_key: formatKey }),
    ]);
    if (stR.status === 'fulfilled') setSmartTrends(stR.value);
    if (memR.status === 'fulfilled') setMemoryData(memR.value);
    if (monR.status === 'fulfilled') setMonetizationData(monR.value);
  }, [packNiche, formatKey]);

  useEffect(() => {
    if (subTab === 'growth') {
      loadGrowthExtras();
    } else if (subTab === 'night_factory') {
      api.getFactoryNightState().then(setNightState).catch(() => {});
    }
  }, [subTab, loadGrowthExtras]);

  // --- Handlers ---
  const handleGenerateHybridScript = async () => {
    if (topicTitle.trim().length < 3) {
      notify('Lütfen en az 3 karakterlik bir konu başlığı girin.', 'error');
      return;
    }
    setScriptBusy(true);
    try {
      const res = await api.generateFactoryHybridScript({
        topic_title: topicTitle.trim(),
        source_summary: sourceSummary.trim(),
        selected_hook: selectedHook.trim(),
        category,
        format_key: formatKey,
        target_duration_sec: durationSec,
        channel_key: channelKey,
        use_llm: useLlm,
        run_fact_check: true,
        run_retention_check: true,
      });
      setScriptResult(res);
      notify(
        `Hibrit senaryo üretildi (${res.scenes?.length || 0} sahne · Model: ${res.model_used || 'yerel'} · Tutma Skoru: ${res.retention?.score ?? '-'}).`,
        'ok',
      );
    } catch (e: any) {
      notify(e?.message || 'Hibrit senaryo üretilemedi', 'error');
    } finally {
      setScriptBusy(false);
    }
  };

  const handleRenderHybridVideo = async () => {
    if (topicTitle.trim().length < 3) {
      notify('Video konusu en az 3 karakter olmalıdır.', 'error');
      return;
    }
    setRenderBusy(true);
    try {
      const res = await api.proRenderHybridVideo({
        topic_title: topicTitle.trim(),
        format_key: formatKey,
        category,
        source_summary: sourceSummary.trim(),
        selected_hook: selectedHook.trim(),
        voice_engine: voiceEngine,
        voice_id: voiceId,
        subtitle_style: subtitleStyle,
        channel_id: channelKey,
        enable_mascot: enableMascot,
        enable_sfx: enableSfx,
        use_llm: useLlm,
        target_duration_sec: durationSec,
      });
      setHybridRenderResult(res);
      if (res?.accepted || (res?.job_id && !res?.video_url)) {
        notify(
          `Hibrit 2D/3D video tek-slot üretim kuyruğuna alındı (İş #${String(res.job_id || '').slice(0, 8)} · Sıra #${res.queue_position ?? 1}).`,
          'ok',
        );
      } else {
        notify(
          `Hibrit 2D/3D video hazır! (${res.duration_sec}s · ${res.loudness?.integrated_lufs ?? -14} LUFS · Kütüphaneye eklendi).`,
          'ok',
        );
        api.listBundles('ALL', false).then((r) => setBundlesList(r.bundles || [])).catch(() => {});
      }
    } catch (e: any) {
      notify(e?.message || 'Hibrit video render başarısız', 'error');
    } finally {
      setRenderBusy(false);
    }
  };

  const handleRender2DPreview = async () => {
    setPreviewBusy(true);
    try {
      const res = await api.renderFactory2DPreview({
        template_key: previewTemplate,
        title: topicTitle.trim() || 'Viral Factory 4.1 · 2B Yayın Şablonu',
        subtitle: sourceSummary.trim().slice(0, 120) || 'Veriye dayalı görsel hikâye önizlemesi',
        accent_hex: dnaForm?.accent_hex || '#E5A94C',
        duration_sec: 3.5,
        aspect_ratio: '9:16',
      });
      setPreviewVideoUrl(`${res.preview_url}?t=${Date.now()}`);
      notify(`2B yayın önizlemesi hazır (${previewTemplate} · 0 MB VRAM).`, 'ok');
    } catch (e: any) {
      notify(e?.message || '2B önizleme oluşturulamadı', 'error');
    } finally {
      setPreviewBusy(false);
    }
  };

  const handlePlaySfx = (item: any) => {
    if (!item?.stream_url) return;
    setPlayingSfx(item.name);
    if (sfxAudioRef.current) {
      sfxAudioRef.current.src = item.stream_url;
      sfxAudioRef.current.play().catch(() => {});
    }
  };

  const handleSaveAIRoles = async () => {
    setSavingRoles(true);
    try {
      const res = await api.updateFactoryAIRoles(roleDraft);
      setAiRolesData(res);
      notify('Çoklu Yapay Zekâ görev dağılımı kaydedildi.', 'ok');
    } catch (e: any) {
      notify(e?.message || 'Roller kaydedilemedi', 'error');
    } finally {
      setSavingRoles(false);
    }
  };

  const handleSaveCloudKey = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingCloud(true);
    try {
      const res = await api.setFactoryCloudVideoKey({
        provider: cloudProvider,
        api_key: cloudKeyInput.trim(),
        opt_in: cloudOptIn,
      });
      setCloudKeyInput('');
      notify(
        res.configured
          ? `${cloudProvider.toUpperCase()} anahtarı Windows DPAPI kasasına şifrelendi (${res.key_masked}).`
          : `${cloudProvider.toUpperCase()} anahtarı kasadan temizlendi.`,
        'ok',
      );
      const vis = await api.getFactoryVisualStatus();
      setVisualStatus(vis);
    } catch (e: any) {
      notify(e?.message || 'Bulut video anahtarı kaydedilemedi', 'error');
    } finally {
      setSavingCloud(false);
    }
  };

  const handleSelectDnaProfile = (key: string) => {
    setSelectedDnaKey(key);
    const found = dnaProfiles.find((p) => p.channel_key === key);
    if (found) setDnaForm({ ...found });
  };

  const handleSaveDna = async () => {
    setSavingDna(true);
    try {
      const res = await api.saveFactoryChannelDNA(selectedDnaKey, {
        name: dnaForm.name,
        description: dnaForm.description,
        accent_hex: dnaForm.accent_hex,
        secondary_hex: dnaForm.secondary_hex,
        visual_mix: dnaForm.visual_mix,
        voice_engine: dnaForm.voice_engine,
        subtitle_style: dnaForm.subtitle_style,
        format_default: dnaForm.format_default,
        mascot_enabled: Boolean(dnaForm.mascot_enabled),
        source_badge_enabled: Boolean(dnaForm.source_badge_enabled),
      });
      notify(`Kanal Stil DNA profili kaydedildi (${res.profile?.name || selectedDnaKey}).`, 'ok');
      const list = await api.listFactoryChannelDNA();
      setDnaProfiles(list.profiles || []);
    } catch (e: any) {
      notify(e?.message || 'Kanal DNA kaydedilemedi', 'error');
    } finally {
      setSavingDna(false);
    }
  };

  const handleUploadBrandAsset = async () => {
    if (!uploadFile) {
      notify('Lütfen yüklemek için bir dosya seçin.', 'error');
      return;
    }
    setUploadingAsset(true);
    try {
      const fd = new FormData();
      fd.append('file', uploadFile);
      fd.append('category', uploadCategory);
      fd.append('channel_id', selectedDnaKey);
      if (uploadName.trim()) fd.append('display_name', uploadName.trim());
      if (uploadTags.trim()) fd.append('tags', uploadTags.trim());
      await api.uploadFactoryBrandAsset(fd);
      notify(`Marka varlığı kasaya eklendi (${uploadFile.name}).`, 'ok');
      setUploadFile(null);
      setUploadName('');
      setUploadTags('');
      const assets = await api.listFactoryBrandAssets(assetFilter === 'ALL' ? undefined : assetFilter);
      setBrandAssets(assets.items || []);
      setAssetStorage(assets.storage || null);
    } catch (e: any) {
      notify(e?.message || 'Marka varlığı yüklenemedi', 'error');
    } finally {
      setUploadingAsset(false);
    }
  };

  const handleDeleteBrandAsset = async (assetId: string) => {
    try {
      await api.deleteFactoryBrandAsset(assetId);
      notify('Marka varlığı silindi.', 'ok');
      const assets = await api.listFactoryBrandAssets(assetFilter === 'ALL' ? undefined : assetFilter);
      setBrandAssets(assets.items || []);
      setAssetStorage(assets.storage || null);
    } catch (e: any) {
      notify(e?.message || 'Varlık silinemedi', 'error');
    }
  };

  const handleGenerateWeeklyPack = async () => {
    if (packNiche.trim().length < 2) return;
    setPackBusy(true);
    try {
      const res = await api.proWeeklyPack({
        niche: packNiche.trim(),
        channel_id: channelKey,
        focus_theme: packFocus.trim(),
        use_llm: packUseLlm,
        auto_enqueue_night: packAutoNight,
      });
      setWeeklyPack(res);
      if (res.monetization_outlook) setMonetizationData(res.monetization_outlook);
      notify(
        packAutoNight
          ? `Haftalık 5'li paket üretildi ve Gece Fabrikasına sıraya alındı (${res.videos?.length || 5} video).`
          : `Haftalık 5'li viral içerik paketi hazır (${res.model_used}).`,
        'ok',
      );
      if (packAutoNight) api.getFactoryNightState().then(setNightState).catch(() => {});
    } catch (e: any) {
      notify(e?.message || 'Haftalık paket üretilemedi', 'error');
    } finally {
      setPackBusy(false);
    }
  };

  const handleRunABBattle = async () => {
    const hooks = abHooksText
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean);
    if (hooks.length === 0) {
      notify('En az 1 kanca cümlesi girin.', 'error');
      return;
    }
    setAbBusy(true);
    try {
      const res = await api.proABBattle({
        topic_title: topicTitle,
        hooks,
        bundle_id: abBundleId || undefined,
        use_vlm: abUseVlm,
      });
      setAbResult(res);
      notify(`A/B Kanca savaşı tamamlandı — Kazanan skor: ${res.winner_hook?.score ?? '-'}/100.`, 'ok');
    } catch (e: any) {
      notify(e?.message || 'A/B analizi başarısız', 'error');
    } finally {
      setAbBusy(false);
    }
  };

  const handleImportMemoryCSV = async () => {
    const payloadCsv = csvText.trim() || SAMPLE_ANALYTICS_CSV;
    setImportingCsv(true);
    try {
      const res = await api.importFactoryMemoryCSV({
        csv_text: payloadCsv,
        channel_id: channelKey,
        platform: 'youtube_shorts',
      });
      setMemoryData(res);
      notify(`${res.imported_count || 0} video metriği hafızaya işlendi — ${res.winning_rules?.length || 0} kazanan kural çıkarıldı.`, 'ok');
    } catch (e: any) {
      notify(e?.message || 'CSV içe aktarılamadı', 'error');
    } finally {
      setImportingCsv(false);
    }
  };

  const handleMineComments = async () => {
    if (commentsText.trim().length < 5) return;
    setMiningBusy(true);
    try {
      const res = await api.mineFactoryComments({
        comments_text: commentsText,
        parent_title: topicTitle,
        use_llm: false,
      });
      setMineResult(res);
      notify(`${res.comments_parsed || 0} yorum analiz edildi — ${res.sequels?.length || 0} devam bölümü önerildi.`, 'ok');
    } catch (e: any) {
      notify(e?.message || 'Yorum madenciliği başarısız', 'error');
    } finally {
      setMiningBusy(false);
    }
  };

  const handleEnqueueNight = async () => {
    const lines = nightTopicsText
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean);
    if (lines.length === 0) return;
    setNightBusy(true);
    try {
      const res = await api.enqueueFactoryNightBatch({
        topics: lines,
        channel_id: channelKey,
        format_key: formatKey,
        visual_mode: 'hybrid',
        voice_engine: voiceEngine,
        duration_sec: durationSec,
      });
      notify(`${res.added_count} konu Gece Fabrikası kuyruğuna eklendi (Toplam bekleyen: ${res.pending_count}).`, 'ok');
      const st = await api.getFactoryNightState();
      setNightState(st);
    } catch (e: any) {
      notify(e?.message || 'Kuyruğa eklenemedi', 'error');
    } finally {
      setNightBusy(false);
    }
  };

  const handleRunNightBatch = async (dryRun: boolean) => {
    setNightBusy(true);
    try {
      await api.updateFactoryNightConfig({
        enabled: nightEnabled,
        max_gpu_temp_c: nightTempLimit,
      });
      const res = await api.runFactoryNightBatch({ dry_run: dryRun, max_items: 5 });
      setNightRunResult(res);
      notify(
        dryRun
          ? `Gece Fabrikası simülasyonu tamamlandı (${res.status || 'hazır'}).`
          : `Gece Fabrikası partisi tetiklendi (${res.dispatched_jobs?.length || 0} iş).`,
        'ok',
      );
      const st = await api.getFactoryNightState();
      setNightState(st);
    } catch (e: any) {
      notify(e?.message || 'Gece Fabrikası çalıştırılamadı', 'error');
    } finally {
      setNightBusy(false);
    }
  };

  const downloadedModels: string[] = (
    aiRolesData?.downloaded_models || aiRolesData?.available_models || []
  ).map((m: any) => (typeof m === 'string' ? m : m?.id || '')).filter(Boolean);

  const gpuGuard = nightState?.thermal_guard || nightState?.gpu_guard || {};
  const gpuInfo = gpuGuard?.gpu || {};
  const gpuTemp = gpuInfo?.temp_c ?? gpuGuard?.gpu_temp_c;
  const vramFreeMb = gpuInfo?.free_mb ?? gpuGuard?.vram_free_mb;
  const vramUsedMb = gpuInfo?.used_mb ?? gpuGuard?.vram_used_mb;
  const nightQueueItems: any[] = nightState?.queued_topics || nightState?.queue || [];

  return (
    <div className="vf4-page" data-testid="content-factory-hub" style={{ paddingBottom: 112 }}>
      <audio ref={sfxAudioRef} onEnded={() => setPlayingSfx(null)} style={{ display: 'none' }} />

      {/* HEADER */}
      <div className="vf4-page-header">
        <div>
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, color: 'var(--vf4-amber)', fontSize: '0.82rem', fontWeight: 650, letterSpacing: '0.06em', textTransform: 'uppercase' }}>
            <Sparkles size={14} aria-hidden="true" /> Content Factory 4.1 · Creator Station Pro
          </div>
          <h1 className="vf4-page-title">İçerik Fabrikası &amp; Çoklu-AI Üretim Merkezi</h1>
          <p className="vf4-page-sub">
            2B Yayın Hareketi · 2.5B Derinlik · 3B Modüler Sahne · Gemma-4 &amp; Qwen3.6 Uzman Kadrosu · Gece Fabrikası
          </p>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <span className="vf4-pill" style={{ cursor: 'default' }}>
            <span className={`vf4-dot ${downloadedModels.length > 0 ? 'ok' : 'warn'}`} />
            {downloadedModels.length} Yerel AI Modeli Hazır
          </span>
          <button type="button" className="vf4-btn-glass sm" onClick={loadCoreData}>
            <RefreshCw size={14} aria-hidden="true" /> Durumu Yenile
          </button>
        </div>
      </div>

      {/* SUB-TABS */}
      <div className="vf4-pill-bar" role="tablist" aria-label="İçerik Fabrikası Sekmeleri">
        {(
          [
            ['hybrid', 'Hibrit 2D/3D Stüdyo', <Layers size={14} key="i1" />],
            ['ai_engines', 'Çoklu-AI & Motorlar', <Brain size={14} key="i2" />],
            ['brand_dna', 'Kanal DNA & Marka Kasası', <Palette size={14} key="i3" />],
            ['growth', "Büyüme & Haftalık 5'li Paket", <TrendingUp size={14} key="i4" />],
            ['night_factory', 'Gece Fabrikası (RTX 3060 Ti)', <Moon size={14} key="i5" />],
          ] as Array<[FactorySubTab, string, React.ReactNode]>
        ).map(([id, label, icon]) => (
          <button
            key={id}
            type="button"
            role="tab"
            data-testid={`factory-tab-${id}`}
            aria-selected={subTab === id}
            className={`vf4-pill ${subTab === id ? 'active' : ''}`}
            onClick={() => setSubTab(id)}
          >
            {icon}
            <span>{label}</span>
          </button>
        ))}
      </div>

      {/* ===================================================================
          TAB 1: HİBRİT 2D/3D STÜDYO + 2B ÖNİZLEYİCİ + SFX
         =================================================================== */}
      {subTab === 'hybrid' && (
        <div className="vf4-split-radar">
          {/* LEFT: HYBRID PRODUCTION COMPOSER */}
          <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
              <div>
                <h2 style={{ margin: 0, fontSize: '1.15rem', fontWeight: 650 }}>Hibrit 2D / 2.5D / 3D Video Üreticisi</h2>
                <div style={{ fontSize: '0.84rem', color: 'var(--vf4-ink-2)', marginTop: 3 }}>
                  Tek tıkla senaryo, kaynak doğrulama, -14 LUFS ses, SFX ve kelime-kelime animasyonlu altyazı üretin.
                </div>
              </div>
              <span className="vf4-dot-badge" style={{ color: 'var(--vf4-ice)' }}>
                <span className="vf4-dot ok" /> 1080×1920 · 30fps · H.264
              </span>
            </div>

            <div>
              <label style={{ display: 'block', fontSize: '0.82rem', color: 'var(--vf4-ink-2)', marginBottom: 6 }}>Video Konusu / Başlık</label>
              <input
                className="vf4-input"
                value={topicTitle}
                onChange={(e) => setTopicTitle(e.target.value)}
                placeholder="Örn: İstanbul Boğazı Altındaki Gizli Mühendislik Harikası"
              />
            </div>

            <div>
              <label style={{ display: 'block', fontSize: '0.82rem', color: 'var(--vf4-ink-2)', marginBottom: 6 }}>Kaynak Özeti / Doğrulanabilir Bilgi (Fact-Check Kalkanı için)</label>
              <textarea
                className="vf4-textarea"
                rows={2}
                value={sourceSummary}
                onChange={(e) => setSourceSummary(e.target.value)}
                placeholder="Resmî rapor, istatistik veya haber özeti..."
              />
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))', gap: 12 }}>
              <div>
                <label style={{ display: 'block', fontSize: '0.8rem', color: 'var(--vf4-ink-2)', marginBottom: 5 }}>Viral Format Şablonu</label>
                <select className="vf4-select" value={formatKey} onChange={(e) => setFormatKey(e.target.value)}>
                  {FORMAT_OPTIONS.map((f) => (
                    <option key={f.key} value={f.key}>{f.label}</option>
                  ))}
                </select>
              </div>
              <div>
                <label style={{ display: 'block', fontSize: '0.8rem', color: 'var(--vf4-ink-2)', marginBottom: 5 }}>Kategori / Niş</label>
                <select className="vf4-select" value={category} onChange={(e) => setCategory(e.target.value)}>
                  {CATEGORY_OPTIONS.map((c) => (
                    <option key={c.key} value={c.key}>{c.label}</option>
                  ))}
                </select>
              </div>
              <div>
                <label style={{ display: 'block', fontSize: '0.8rem', color: 'var(--vf4-ink-2)', marginBottom: 5 }}>Seslendirme Motoru</label>
                <select
                  className="vf4-select"
                  value={voiceEngine}
                  onChange={(e) => {
                    setVoiceEngine(e.target.value);
                    setVoiceId('tr_voxcpm2_belgesel_erkek');
                  }}
                >
                  <option value="voxcpm2">VoxCPM2 48 kHz (Yerel GPU · Tek Ses Motoru)</option>
                </select>
              </div>
              <div>
                <label style={{ display: 'block', fontSize: '0.8rem', color: 'var(--vf4-ink-2)', marginBottom: 5 }}>Altyazı Stili (.ASS)</label>
                <select className="vf4-select" value={subtitleStyle} onChange={(e) => setSubtitleStyle(e.target.value)}>
                  {SUBTITLE_STYLE_OPTIONS.map((s) => (
                    <option key={s.key} value={s.key}>{s.label}</option>
                  ))}
                </select>
              </div>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 12, alignItems: 'center' }}>
              <div>
                <label style={{ display: 'block', fontSize: '0.8rem', color: 'var(--vf4-ink-2)', marginBottom: 5 }}>
                  Hedef Süre: <strong style={{ color: 'var(--vf4-ink)' }}>{durationSec} sn</strong>
                </label>
                <input
                  type="range"
                  min={18}
                  max={60}
                  step={2}
                  value={durationSec}
                  onChange={(e) => setDurationSec(Number(e.target.value))}
                  style={{ width: '100%' }}
                />
              </div>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: '0.84rem', cursor: 'pointer' }}>
                <input type="checkbox" checked={enableSfx} onChange={(e) => setEnableSfx(e.target.checked)} />
                <span>Otomatik Yayın SFX</span>
              </label>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: '0.84rem', cursor: 'pointer' }}>
                <input type="checkbox" checked={enableMascot} onChange={(e) => setEnableMascot(e.target.checked)} />
                <span>2B Konuşan Maskot</span>
              </label>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: '0.84rem', cursor: 'pointer' }}>
                <input type="checkbox" checked={useLlm} onChange={(e) => setUseLlm(e.target.checked)} />
                <span>Yerel Çoklu-AI Yazsın</span>
              </label>
            </div>

            <div>
              <label style={{ display: 'block', fontSize: '0.8rem', color: 'var(--vf4-ink-2)', marginBottom: 5 }}>Özel İlk 3 Saniye Kancası (Opsiyonel)</label>
              <input
                className="vf4-input"
                value={selectedHook}
                onChange={(e) => setSelectedHook(e.target.value)}
                placeholder="Boş bırakırsanız uzman yapay zekâ en güçlü kancayı otomatik yazar..."
              />
            </div>

            <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', paddingTop: 4 }}>
              <button
                type="button"
                className="vf4-btn-glass"
                data-testid="factory-generate-script-btn"
                disabled={scriptBusy}
                onClick={handleGenerateHybridScript}
              >
                <Wand2 size={16} aria-hidden="true" />
                {scriptBusy ? 'Çoklu-AI Senaryo Yazıyor...' : 'Hibrit Senaryo + Doğrulama Üret'}
              </button>
              <button
                type="button"
                className="vf4-btn-primary"
                data-testid="factory-render-hybrid-btn"
                disabled={renderBusy}
                onClick={handleRenderHybridVideo}
              >
                <Film size={16} aria-hidden="true" />
                {renderBusy ? '2D/2.5D Video + Ses + Altyazı İşleniyor...' : 'Tek Tıkla Hibrit 2D/3D Video Üret (MP4)'}
              </button>
            </div>

            {/* RENDERED / QUEUED HYBRID VIDEO RESULT */}
            {hybridRenderResult && (hybridRenderResult.accepted || (hybridRenderResult.job_id && !hybridRenderResult.video_url)) ? (
              <div
                style={{
                  borderRadius: 16,
                  border: '1px solid rgba(142, 216, 248, 0.38)',
                  background: 'rgba(142, 216, 248, 0.07)',
                  padding: 16,
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  gap: 14,
                  flexWrap: 'wrap',
                }}
              >
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, color: 'var(--vf4-ice)', fontWeight: 650 }}>
                    <CheckCircle2 size={16} /> Tek-Slot Üretim Kuyruğuna Alındı (HTTP 202)
                  </div>
                  <div style={{ fontSize: '0.84rem', color: 'var(--vf4-ink-2)' }}>
                    İş ID: <strong>{hybridRenderResult.job_id}</strong> · Durum: <strong>{hybridRenderResult.status || 'QUEUED'}</strong>
                    {hybridRenderResult.queue_position ? ` · Sıra #${hybridRenderResult.queue_position}` : ''}
                  </div>
                </div>
                {onOpenQueue && (
                  <button
                    type="button"
                    className="vf4-btn-primary sm"
                    onClick={() => onOpenQueue(hybridRenderResult.job_id)}
                  >
                    Üretim Kuyruğunda Takip Et
                  </button>
                )}
              </div>
            ) : hybridRenderResult && (
              <div
                style={{
                  borderRadius: 16,
                  border: '1px solid rgba(74, 222, 128, 0.35)',
                  background: 'rgba(74, 222, 128, 0.06)',
                  padding: 16,
                  display: 'grid',
                  gridTemplateColumns: 'minmax(160px, 210px) minmax(0, 1fr)',
                  gap: 16,
                  alignItems: 'center',
                }}
              >
                <video
                  src={hybridRenderResult.video_url}
                  poster={hybridRenderResult.cover_url || undefined}
                  controls
                  playsInline
                  style={{ width: '100%', aspectRatio: '9 / 16', borderRadius: 12, background: '#05060a', objectFit: 'cover' }}
                />
                <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, color: 'var(--vf4-ok)', fontWeight: 650 }}>
                    <CheckCircle2 size={16} /> Hibrit Master Video Hazır &amp; Projeler Arşivine Kaydedildi
                  </div>
                  <div style={{ fontSize: '1rem', fontWeight: 650 }}>{hybridRenderResult.title}</div>
                  <div style={{ fontSize: '0.82rem', color: 'var(--vf4-ink-2)', display: 'flex', gap: 12, flexWrap: 'wrap' }}>
                    <span>Süre: <strong>{hybridRenderResult.duration_sec} sn</strong></span>
                    <span>Sahne: <strong>{hybridRenderResult.scene_count}</strong></span>
                    <span>Ses: <strong>{hybridRenderResult.loudness?.integrated_lufs ?? -14} LUFS</strong></span>
                    <span>Tutma Koçu: <strong>{hybridRenderResult.retention?.score ?? '-'}/100</strong></span>
                  </div>
                  {hybridRenderResult.source_badge && (
                    <div style={{ fontSize: '0.8rem', color: 'var(--vf4-ice)' }}>
                      Kaynak Rozeti: {hybridRenderResult.source_badge}
                    </div>
                  )}
                  <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 4 }}>
                    <a className="vf4-btn-primary sm" href={hybridRenderResult.export_zip_url} download style={{ textDecoration: 'none' }}>
                      <Download size={14} /> Yayın ZIP İndir
                    </a>
                    {onOpenProjects && (
                      <button type="button" className="vf4-btn-glass sm" onClick={onOpenProjects}>
                        Projelerde Aç (Multi-Cut &amp; FCPXML)
                      </button>
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* GENERATED HYBRID SCRIPT BREAKDOWN + FACT CHECK + RETENTION */}
            {scriptResult && (
              <div style={{ borderTop: '1px solid var(--vf4-border)', paddingTop: 14, display: 'flex', flexDirection: 'column', gap: 12 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                  <strong style={{ fontSize: '0.96rem' }}>Hibrit Sahne Planı ({scriptResult.scenes?.length || 0} Sahne)</strong>
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                    {scriptResult.retention && (
                      <span className="vf4-pill" style={{ padding: '4px 11px', fontSize: '0.78rem', cursor: 'default' }}>
                        <Gauge size={13} /> İlk 3sn Tutma: <strong>{scriptResult.retention.score}/100</strong>
                      </span>
                    )}
                    {scriptResult.fact_check && (
                      <span className="vf4-pill" style={{ padding: '4px 11px', fontSize: '0.78rem', cursor: 'default', color: 'var(--vf4-ok)' }}>
                        <ShieldCheck size={13} /> {scriptResult.fact_check.recommended_source_badge || 'Kaynak Doğrulandı'}
                      </span>
                    )}
                  </div>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {(scriptResult.scenes || []).map((sc: any, idx: number) => (
                    <div key={idx} className="vf4-selectable-row" style={{ cursor: 'default', padding: '11px 14px' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, fontSize: '0.78rem', marginBottom: 4 }}>
                        <span style={{ color: 'var(--vf4-amber)', fontWeight: 650 }}>
                          Sahne {sc.scene_index || idx + 1} · {sc.beat_role || sc.template_2d}
                        </span>
                        <span style={{ color: 'var(--vf4-ice)' }}>
                          Motor: {sc.render_engine} · Şablon: {sc.template_2d} · SFX: {sc.sfx_cue || 'whoosh'}
                        </span>
                      </div>
                      <div style={{ fontSize: '0.88rem', lineHeight: 1.45 }}>{sc.dialogue_text}</div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* RIGHT: 2D BROADCAST TEMPLATE PREVIEWER + STUDIO SFX LIBRARY */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
            <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <div>
                <h2 style={{ margin: 0, fontSize: '1.08rem', fontWeight: 650 }}>2B Yayın Şablonu Canlı Önizleyici</h2>
                <div style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)', marginTop: 3 }}>
                  7 viral şablonu GPU VRAM harcamadan anında MP4 olarak test edin.
                </div>
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                <select
                  className="vf4-select"
                  value={previewTemplate}
                  onChange={(e) => setPreviewTemplate(e.target.value)}
                >
                  {TEMPLATE_2D_OPTIONS.map((t) => (
                    <option key={t.key} value={t.key}>{t.label}</option>
                  ))}
                </select>
                <button
                  type="button"
                  className="vf4-btn-primary sm"
                  data-testid="factory-preview-2d-btn"
                  disabled={previewBusy}
                  onClick={handleRender2DPreview}
                  style={{ flexShrink: 0 }}
                >
                  <Play size={14} /> {previewBusy ? 'Üretiliyor...' : 'Önizle'}
                </button>
              </div>
              {previewVideoUrl ? (
                <video
                  src={previewVideoUrl}
                  controls
                  autoPlay
                  loop
                  muted
                  playsInline
                  style={{ width: '100%', maxHeight: 380, aspectRatio: '9 / 16', borderRadius: 14, background: '#05060a', objectFit: 'contain' }}
                />
              ) : (
                <div
                  style={{
                    height: 190,
                    borderRadius: 14,
                    border: '1px dashed var(--vf4-border-strong)',
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    justifyContent: 'center',
                    gap: 8,
                    color: 'var(--vf4-ink-muted)',
                    fontSize: '0.84rem',
                    textAlign: 'center',
                    padding: 16,
                  }}
                >
                  <Layers size={26} />
                  <span>Şablon seçip &ldquo;Önizle&rdquo; butonuna basarak gerçek 2B hareketli grafiği izleyin.</span>
                </div>
              )}
            </div>

            <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <strong style={{ fontSize: '0.96rem', display: 'inline-flex', alignItems: 'center', gap: 7 }}>
                  <Volume2 size={15} color="var(--vf4-ice)" /> Yayın SFX Kütüphanesi ({sfxItems.length})
                </strong>
                <span style={{ fontSize: '0.76rem', color: 'var(--vf4-ink-muted)' }}>48 kHz · Prosedürel</span>
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                {sfxItems.map((it) => (
                  <button
                    key={it.name}
                    type="button"
                    className={`vf4-pill ${playingSfx === it.name ? 'active' : ''}`}
                    style={{ padding: '6px 12px', fontSize: '0.8rem' }}
                    onClick={() => handlePlaySfx(it)}
                  >
                    <Play size={12} /> {it.label || it.name}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ===================================================================
          TAB 2: ÇOKLU-AI KADROSU + 2D/2.5D/3D MOTORLAR + BYO BULUT KASASI
         =================================================================== */}
      {subTab === 'ai_engines' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
              <div>
                <h2 style={{ margin: 0, fontSize: '1.15rem', fontWeight: 650 }}>Çoklu-AI Uzman Kadrosu (Yerel Lemonade · 127.0.0.1:13305)</h2>
                <div style={{ fontSize: '0.84rem', color: 'var(--vf4-ink-2)', marginTop: 3 }}>
                  Her görevde en güçlü yerel yapay zekâ modeli otomatik seçilir; istediğiniz görevi tek tıkla özelleştirebilirsiniz.
                </div>
              </div>
              <button type="button" className="vf4-btn-primary sm" disabled={savingRoles} onClick={handleSaveAIRoles}>
                {savingRoles ? 'Kaydediliyor...' : 'Kadro Atamalarını Kaydet'}
              </button>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(310px, 1fr))', gap: 12 }}>
              {Object.entries(ROLE_LABELS).map(([roleKey, meta]) => {
                const liveInfo = aiRolesData?.roles?.[roleKey] || {};
                const available = liveInfo?.available !== false;
                return (
                  <div key={roleKey} className="vf4-selectable-row" style={{ cursor: 'default', display: 'flex', flexDirection: 'column', gap: 8 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                      <strong style={{ fontSize: '0.92rem' }}>{meta.title}</strong>
                      <span className="vf4-dot-badge" style={{ fontSize: '0.74rem', color: available ? 'var(--vf4-ok)' : 'var(--vf4-amber)' }}>
                        <span className={`vf4-dot ${available ? 'ok' : 'warn'}`} />
                        {liveInfo?.supports_vision ? 'Vision/VLM' : 'Metin/JSON'}
                      </span>
                    </div>
                    <div style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>{meta.desc}</div>
                    <select
                      className="vf4-select"
                      value={roleDraft[roleKey] || liveInfo?.resolved_model || ''}
                      onChange={(e) => setRoleDraft((prev) => ({ ...prev, [roleKey]: e.target.value }))}
                    >
                      {downloadedModels.length === 0 && <option value={liveInfo?.resolved_model || ''}>{liveInfo?.resolved_model || 'Otomatik'}</option>}
                      {downloadedModels.map((m) => (
                        <option key={m} value={m}>{m}</option>
                      ))}
                    </select>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="vf4-split-queue">
            {/* VISUAL ENGINES STATUS */}
            <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <h2 style={{ margin: 0, fontSize: '1.08rem', fontWeight: 650 }}>2B / 2.5B / 3B Görsel Üretim Motorları</h2>
              <div className="vf4-selectable-row" style={{ cursor: 'default' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <strong>2B Yayın Hareket Motoru (Broadcast 2D)</strong>
                  <span style={{ color: 'var(--vf4-ok)', fontSize: '0.8rem', fontWeight: 650 }}>HAZIR · 0 MB VRAM</span>
                </div>
                <div style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)', marginTop: 4 }}>
                  7 şablon (Harita, Belge Fosforlu Kalem, A vs B, Mit vs Gerçek, Top 5, Biyografi, Haber) + 2B Konuşan Maskot
                </div>
              </div>
              <div className="vf4-selectable-row" style={{ cursor: 'default' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <strong>3B Modüler Blender Kütüphanesi (AgX / PBR)</strong>
                  <span style={{ color: 'var(--vf4-ok)', fontSize: '0.8rem', fontWeight: 650 }}>
                    {visualStatus?.assets_3d?.count ?? 12} Modüler 3B Varlık
                  </span>
                </div>
                <div style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)', marginTop: 4 }}>
                  Depo: {visualStatus?.assets_3d?.library_dir || 'E:\\ViralFactoryAI_Assets\\3d'} · Stüdyo 3-Nokta Işık + Kamera Hareketleri
                </div>
              </div>
              <div className="vf4-selectable-row" style={{ cursor: 'default' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <strong>2.5B Derinlik Parallax &amp; Yerel ComfyUI</strong>
                  <span style={{ color: visualStatus?.hybrid_2_5d_and_cloud?.comfyui?.installed ? 'var(--vf4-ok)' : 'var(--vf4-amber)', fontSize: '0.8rem', fontWeight: 650 }}>
                    {visualStatus?.hybrid_2_5d_and_cloud?.comfyui?.installed ? 'ComfyUI Kurulu (E:\\AI_Models\\ComfyUI)' : '2.5B FFmpeg Parallax Aktif'}
                  </span>
                </div>
                <div style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)', marginTop: 4 }}>
                  Ken Burns + Dolly Zoom + Işık Taraması + Film Greni her zaman çevrimdışı çalışır.
                </div>
              </div>
            </div>

            {/* OPTIONAL BYO-KEY CLOUD VIDEO VAULT */}
            <form className="vf4-glass-card" onSubmit={handleSaveCloudKey} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <KeyRound size={17} color="var(--vf4-amber)" />
                <h2 style={{ margin: 0, fontSize: '1.08rem', fontWeight: 650 }}>İsteğe Bağlı Bulut Video Anahtar Kasası (BYO-Key)</h2>
              </div>
              <div style={{ fontSize: '0.82rem', color: 'var(--vf4-ink-2)' }}>
                Sadece siz isterseniz kendi Veo / Kling / Runway / Sora API anahtarınızı Windows DPAPI kasasında saklayın. Varsayılan olarak %100 kapalı ve yereldir.
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '150px minmax(0, 1fr)', gap: 10 }}>
                <select className="vf4-select" value={cloudProvider} onChange={(e) => setCloudProvider(e.target.value as any)}>
                  <option value="veo3">Google Veo</option>
                  <option value="kling">Kling AI</option>
                  <option value="runway">Runway</option>
                  <option value="sora">OpenAI Sora</option>
                </select>
                <input
                  type="password"
                  className="vf4-input"
                  value={cloudKeyInput}
                  onChange={(e) => setCloudKeyInput(e.target.value)}
                  placeholder="API anahtarı (temizlemek için boş bırakıp kaydedin)"
                />
              </div>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: '0.83rem', cursor: 'pointer' }}>
                <input type="checkbox" checked={cloudOptIn} onChange={(e) => setCloudOptIn(e.target.checked)} />
                <span>Bu sağlayıcıyı sadece tekil sahneler için isteğe bağlı aktif et</span>
              </label>
              <div>
                <button type="submit" className="vf4-btn-glass sm" disabled={savingCloud}>
                  {savingCloud ? 'Şifreleniyor...' : 'DPAPI Kasasına Kaydet'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ===================================================================
          TAB 3: KANAL STİL DNA & KİŞİSEL MARKA VARLIK KASASI
         =================================================================== */}
      {subTab === 'brand_dna' && (
        <div className="vf4-split-queue">
          {/* CHANNEL STYLE DNA */}
          <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
              <h2 style={{ margin: 0, fontSize: '1.12rem', fontWeight: 650 }}>Kanal Stil DNA Profilleri</h2>
              <button type="button" className="vf4-btn-primary sm" disabled={savingDna} onClick={handleSaveDna}>
                {savingDna ? 'Kaydediliyor...' : 'DNA Profilini Kaydet'}
              </button>
            </div>

            <div className="vf4-pill-bar">
              {dnaProfiles.map((p) => (
                <button
                  key={p.channel_key}
                  type="button"
                  className={`vf4-pill ${selectedDnaKey === p.channel_key ? 'active' : ''}`}
                  onClick={() => handleSelectDnaProfile(p.channel_key)}
                >
                  <span style={{ width: 9, height: 9, borderRadius: '50%', background: p.accent_hex || '#E5A94C' }} />
                  {p.name || p.channel_key}
                </button>
              ))}
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
              <div>
                <label style={{ display: 'block', fontSize: '0.78rem', color: 'var(--vf4-ink-2)', marginBottom: 4 }}>Kanal Adı</label>
                <input
                  className="vf4-input"
                  value={dnaForm.name || ''}
                  onChange={(e) => setDnaForm((p: any) => ({ ...p, name: e.target.value }))}
                />
              </div>
              <div>
                <label style={{ display: 'block', fontSize: '0.78rem', color: 'var(--vf4-ink-2)', marginBottom: 4 }}>Varsayılan Format</label>
                <select
                  className="vf4-select"
                  value={dnaForm.format_default || 'belgesel_sinema'}
                  onChange={(e) => setDnaForm((p: any) => ({ ...p, format_default: e.target.value }))}
                >
                  {FORMAT_OPTIONS.map((f) => (
                    <option key={f.key} value={f.key}>{f.label}</option>
                  ))}
                </select>
              </div>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 10 }}>
              {(
                [
                  ['pct_2d', '2B Yayın Oranı'],
                  ['pct_2_5d', '2.5B Derinlik Oranı'],
                  ['pct_3d', '3B Blender Oranı'],
                ] as const
              ).map(([mk, lbl]) => (
                <div key={mk}>
                  <label style={{ display: 'block', fontSize: '0.78rem', color: 'var(--vf4-ink-2)', marginBottom: 4 }}>
                    {lbl}: <strong>{dnaForm.visual_mix?.[mk] ?? 0}%</strong>
                  </label>
                  <input
                    type="range"
                    min={0}
                    max={100}
                    value={dnaForm.visual_mix?.[mk] ?? 0}
                    onChange={(e) =>
                      setDnaForm((p: any) => ({
                        ...p,
                        visual_mix: { ...(p.visual_mix || {}), [mk]: Number(e.target.value) },
                      }))
                    }
                    style={{ width: '100%' }}
                  />
                </div>
              ))}
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
              <div>
                <label style={{ display: 'block', fontSize: '0.78rem', color: 'var(--vf4-ink-2)', marginBottom: 4 }}>Ana Marka Rengi</label>
                <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                  <input
                    type="color"
                    value={dnaForm.accent_hex || '#E5A94C'}
                    onChange={(e) => setDnaForm((p: any) => ({ ...p, accent_hex: e.target.value }))}
                    style={{ width: 42, height: 38, border: 0, background: 'transparent', cursor: 'pointer' }}
                  />
                  <input
                    className="vf4-input"
                    value={dnaForm.accent_hex || '#E5A94C'}
                    onChange={(e) => setDnaForm((p: any) => ({ ...p, accent_hex: e.target.value }))}
                  />
                </div>
              </div>
              <div>
                <label style={{ display: 'block', fontSize: '0.78rem', color: 'var(--vf4-ink-2)', marginBottom: 4 }}>İkincil Vurgu Rengi</label>
                <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                  <input
                    type="color"
                    value={dnaForm.secondary_hex || '#38BDF8'}
                    onChange={(e) => setDnaForm((p: any) => ({ ...p, secondary_hex: e.target.value }))}
                    style={{ width: 42, height: 38, border: 0, background: 'transparent', cursor: 'pointer' }}
                  />
                  <input
                    className="vf4-input"
                    value={dnaForm.secondary_hex || '#38BDF8'}
                    onChange={(e) => setDnaForm((p: any) => ({ ...p, secondary_hex: e.target.value }))}
                  />
                </div>
              </div>
            </div>

            <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' }}>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: '0.84rem', cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={Boolean(dnaForm.source_badge_enabled ?? true)}
                  onChange={(e) => setDnaForm((p: any) => ({ ...p, source_badge_enabled: e.target.checked }))}
                />
                <span>Ekranda Doğrulanmış Kaynak Rozeti Göster</span>
              </label>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: '0.84rem', cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={Boolean(dnaForm.mascot_enabled)}
                  onChange={(e) => setDnaForm((p: any) => ({ ...p, mascot_enabled: e.target.checked }))}
                />
                <span>2B Konuşan Maskot Varsayılan Açık</span>
              </label>
            </div>
          </div>

          {/* PERSONAL BRAND ASSET VAULT */}
          <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
              <div>
                <h2 style={{ margin: 0, fontSize: '1.12rem', fontWeight: 650 }}>Kişisel Marka Varlık Kasası</h2>
                <div style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-muted)', marginTop: 2 }}>
                  Depo: E:\ViralFactoryAI_Assets\brand_vault · {assetStorage?.total_assets ?? brandAssets.length} dosya
                </div>
              </div>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '140px minmax(0, 1fr) auto', gap: 8, alignItems: 'center' }}>
              <select className="vf4-select" value={uploadCategory} onChange={(e) => setUploadCategory(e.target.value)}>
                {ASSET_CATEGORIES.filter((c) => c.key !== 'ALL').map((c) => (
                  <option key={c.key} value={c.key}>{c.label}</option>
                ))}
              </select>
              <input
                className="vf4-input"
                value={uploadName}
                onChange={(e) => setUploadName(e.target.value)}
                placeholder="Görünen ad (opsiyonel)"
              />
              <button type="button" className="vf4-btn-glass sm" onClick={() => assetInputRef.current?.click()}>
                <FolderUp size={14} /> Dosya Seç
              </button>
              <input
                ref={assetInputRef}
                type="file"
                style={{ display: 'none' }}
                onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
              />
            </div>

            {uploadFile && (
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, padding: '8px 12px', borderRadius: 12, background: 'rgba(142,216,248,0.08)', border: '1px solid rgba(142,216,248,0.28)' }}>
                <span style={{ fontSize: '0.82rem' }}>{uploadFile.name} ({(uploadFile.size / 1048576).toFixed(2)} MB)</span>
                <button type="button" className="vf4-btn-primary sm" disabled={uploadingAsset} onClick={handleUploadBrandAsset}>
                  <Upload size={14} /> {uploadingAsset ? 'Yükleniyor...' : 'Kasaya Yükle'}
                </button>
              </div>
            )}

            <div className="vf4-pill-bar">
              {ASSET_CATEGORIES.map((c) => (
                <button
                  key={c.key}
                  type="button"
                  className={`vf4-pill ${assetFilter === c.key ? 'active' : ''}`}
                  style={{ padding: '5px 12px', fontSize: '0.78rem' }}
                  onClick={async () => {
                    setAssetFilter(c.key);
                    const r = await api.listFactoryBrandAssets(c.key === 'ALL' ? undefined : c.key);
                    setBrandAssets(r.items || []);
                  }}
                >
                  {c.label}
                </button>
              ))}
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 300, overflowY: 'auto' }}>
              {brandAssets.length === 0 ? (
                <div style={{ fontSize: '0.84rem', color: 'var(--vf4-ink-muted)', padding: 12 }}>
                  Bu kategoride henüz kişisel varlık yok. Kendi fon müziğinizi, logonuzu, fontunuzu veya B-roll klibinizi yükleyin.
                </div>
              ) : (
                brandAssets.map((a) => (
                  <div key={a.id} className="vf4-selectable-row" style={{ cursor: 'default', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, padding: '10px 12px' }}>
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontWeight: 600, fontSize: '0.86rem', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {a.display_name || a.original_filename}
                      </div>
                      <div style={{ fontSize: '0.75rem', color: 'var(--vf4-ink-muted)' }}>
                        {a.category} · {(Number(a.size_bytes || 0) / 1024).toFixed(0)} KB
                      </div>
                    </div>
                    <button
                      type="button"
                      className="vf4-btn-glass sm"
                      onClick={() => handleDeleteBrandAsset(a.id)}
                      aria-label={`${a.display_name || a.original_filename} varlığını sil`}
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {/* ===================================================================
          TAB 4: BÜYÜME, HAFTALIK 5'Lİ PAKET, RPM & A/B SAVAŞI, YORUM MADENCİSİ
         =================================================================== */}
      {subTab === 'growth' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          {/* 1-CLICK WEEKLY 5-VIDEO PACK + MONETIZATION / RPM OUTLOOK */}
          <div className="vf4-split-radar">
            <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                <div>
                  <h2 style={{ margin: 0, fontSize: '1.15rem', fontWeight: 650 }}>Tek Tıkla Haftalık 5 Videoluk Viral Paket</h2>
                  <div style={{ fontSize: '0.82rem', color: 'var(--vf4-ink-2)', marginTop: 2 }}>
                    Pazartesi&apos;den Cuma&apos;ya 5 farklı formatta (Mit vs Gerçek, Belgesel, A vs B, Top 5, Biyografi) özgün içerik takvimi.
                  </div>
                </div>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                <input
                  className="vf4-input"
                  value={packNiche}
                  onChange={(e) => setPackNiche(e.target.value)}
                  placeholder="Kanal Nişi (Örn: Yapay Zeka ve Finans)"
                />
                <input
                  className="vf4-input"
                  value={packFocus}
                  onChange={(e) => setPackFocus(e.target.value)}
                  placeholder="Haftanın Odak Teması (Opsiyonel)"
                />
              </div>

              <div style={{ display: 'flex', gap: 14, alignItems: 'center', flexWrap: 'wrap' }}>
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: '0.83rem', cursor: 'pointer' }}>
                  <input type="checkbox" checked={packUseLlm} onChange={(e) => setPackUseLlm(e.target.checked)} />
                  <span>Gemma-4 / Qwen3.6 ile yaz</span>
                </label>
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: '0.83rem', cursor: 'pointer' }}>
                  <input type="checkbox" checked={packAutoNight} onChange={(e) => setPackAutoNight(e.target.checked)} />
                  <span>Otomatik Gece Fabrikasına Sırala</span>
                </label>
                <button
                  type="button"
                  className="vf4-btn-primary sm"
                  data-testid="factory-weekly-pack-btn"
                  disabled={packBusy}
                  onClick={handleGenerateWeeklyPack}
                >
                  <Zap size={14} /> {packBusy ? '5 Video Planlanıyor...' : "Haftalık 5'li Paket Üret"}
                </button>
              </div>

              {weeklyPack?.videos && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {weeklyPack.videos.map((v: any) => (
                    <div key={v.day_index} className="vf4-selectable-row" style={{ cursor: 'default', padding: '10px 14px' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.78rem', marginBottom: 3 }}>
                        <span style={{ color: 'var(--vf4-amber)', fontWeight: 650 }}>
                          {v.day} · {v.recommended_time_tr} TRT · {v.format_key}
                        </span>
                        <button
                          type="button"
                          className="vf4-link-btn"
                          style={{ fontSize: '0.76rem', color: 'var(--vf4-ice)', padding: '1px 6px' }}
                          onClick={() => {
                            setTopicTitle(v.topic_title);
                            setSelectedHook(v.selected_hook || '');
                            setFormatKey(v.format_key || 'belgesel_sinema');
                            setSubTab('hybrid');
                            notify(`"${v.topic_title}" Hibrit Stüdyoya aktarıldı.`, 'info');
                          }}
                        >
                          Stüdyoya Aktar →
                        </button>
                      </div>
                      <div style={{ fontWeight: 650, fontSize: '0.9rem' }}>{v.topic_title}</div>
                      <div style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)', marginTop: 2 }}>Kanca: &ldquo;{v.selected_hook}&rdquo;</div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* MONETIZATION & RPM INTELLIGENCE */}
            <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <Award size={17} color="var(--vf4-amber)" />
                <h2 style={{ margin: 0, fontSize: '1.08rem', fontWeight: 650 }}>Gelir (RPM) &amp; Özgünlük Kalkanı</h2>
              </div>
              {monetizationData ? (
                <>
                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                    <div className="vf4-selectable-row" style={{ cursor: 'default', padding: 12 }}>
                      <div style={{ fontSize: '0.75rem', color: 'var(--vf4-ink-muted)' }}>Para Kazanma Güvenliği</div>
                      <div style={{ fontSize: '1.4rem', fontWeight: 700, color: 'var(--vf4-ok)' }}>
                        {monetizationData.monetization_safety_score}/100
                      </div>
                    </div>
                    <div className="vf4-selectable-row" style={{ cursor: 'default', padding: 12 }}>
                      <div style={{ fontSize: '0.75rem', color: 'var(--vf4-ink-muted)' }}>Global EN Çarpanı</div>
                      <div style={{ fontSize: '1.4rem', fontWeight: 700, color: 'var(--vf4-ice)' }}>
                        {monetizationData.rpm_estimates_usd_per_1k_views?.global_en_upside_multiplier}×
                      </div>
                    </div>
                  </div>
                  <div style={{ fontSize: '0.82rem', color: 'var(--vf4-ink-2)', lineHeight: 1.5 }}>
                    <div><strong>TR Shorts Tahmini RPM:</strong> ${monetizationData.rpm_estimates_usd_per_1k_views?.tr_shorts?.join(' – $')} / 1K</div>
                    <div><strong>Global EN Shorts RPM:</strong> ${monetizationData.rpm_estimates_usd_per_1k_views?.global_en_shorts?.join(' – $')} / 1K</div>
                    <div><strong>En İyi TR Yayın Saatleri:</strong> {(monetizationData.posting_heatmap?.turkey_trt_peaks || []).join(' · ')}</div>
                  </div>
                  <div style={{ fontSize: '0.8rem', color: 'var(--vf4-amber)', background: 'rgba(229,169,76,0.08)', padding: 10, borderRadius: 10 }}>
                    {monetizationData.growth_strategy_tip}
                  </div>
                </>
              ) : (
                <div style={{ fontSize: '0.84rem', color: 'var(--vf4-ink-muted)' }}>Gelir analizi yükleniyor...</div>
              )}
            </div>
          </div>

          {/* HOOK & THUMBNAIL A/B BATTLE + COMMENT MINER */}
          <div className="vf4-split-queue">
            <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <Swords size={16} color="var(--vf4-ice)" />
                <h2 style={{ margin: 0, fontSize: '1.06rem', fontWeight: 650 }}>Kanca &amp; VLM Kapak A/B Savaşı</h2>
              </div>
              <textarea
                className="vf4-textarea"
                rows={4}
                value={abHooksText}
                onChange={(e) => setAbHooksText(e.target.value)}
                placeholder="Her satıra 1 kanca cümlesi yazın..."
              />
              <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
                {bundlesList.length > 0 && (
                  <select className="vf4-select" style={{ maxWidth: 240 }} value={abBundleId} onChange={(e) => setAbBundleId(e.target.value)}>
                    <option value="">Kapak seçme (Sadece Kanca)</option>
                    {bundlesList.slice(0, 12).map((b) => (
                      <option key={b.id} value={b.id}>{b.title?.slice(0, 38)}</option>
                    ))}
                  </select>
                )}
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: '0.8rem', cursor: 'pointer' }}>
                  <input type="checkbox" checked={abUseVlm} onChange={(e) => setAbUseVlm(e.target.checked)} />
                  <span>Gemma-4 Vision Puanlasın</span>
                </label>
                <button type="button" className="vf4-btn-primary sm" disabled={abBusy} onClick={handleRunABBattle}>
                  {abBusy ? 'Analiz Ediliyor...' : 'A/B Savaşını Başlat'}
                </button>
              </div>
              {abResult?.ranked_hooks && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
                  {abResult.ranked_hooks.map((h: any) => (
                    <div key={h.index} className={`vf4-selectable-row ${h.rank === 1 ? 'selected' : ''}`} style={{ cursor: 'default', padding: '9px 12px' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.8rem' }}>
                        <strong>#{h.rank} · {h.score}/100 ({h.est_read_sec} sn)</strong>
                        <span style={{ color: 'var(--vf4-ink-muted)' }}>{h.word_count} kelime</span>
                      </div>
                      <div style={{ fontSize: '0.85rem', marginTop: 3 }}>{h.hook}</div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <MessageSquareText size={16} color="var(--vf4-amber)" />
                <h2 style={{ margin: 0, fontSize: '1.06rem', fontWeight: 650 }}>Yorum Madencisi → Bölüm 2-3-4 Üretici</h2>
              </div>
              <textarea
                className="vf4-textarea"
                rows={4}
                value={commentsText}
                onChange={(e) => setCommentsText(e.target.value)}
                placeholder="YouTube / Reels / TikTok yorumlarını buraya yapıştırın..."
              />
              <div>
                <button type="button" className="vf4-btn-glass sm" disabled={miningBusy} onClick={handleMineComments}>
                  <Flame size={14} /> {miningBusy ? 'Yorumlar Taranıyor...' : 'Devam Bölümleri & A/B Oylama Çıkar'}
                </button>
              </div>
              {mineResult?.sequels && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
                  {mineResult.sequels.map((sq: any, i: number) => (
                    <div key={i} className="vf4-selectable-row" style={{ cursor: 'default', padding: '9px 12px' }}>
                      <div style={{ fontSize: '0.76rem', color: 'var(--vf4-amber)', fontWeight: 650 }}>
                        Bölüm {sq.part_number || i + 2} · {sq.format_key}
                      </div>
                      <div style={{ fontWeight: 600, fontSize: '0.86rem' }}>{sq.title}</div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* CLOSED-LOOP PERFORMANCE MEMORY + SMART TRENDS */}
          <div className="vf4-split-queue">
            <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <h2 style={{ margin: 0, fontSize: '1.05rem', fontWeight: 650 }}>Kapalı Döngü Analitik Hafızası (CSV İçe Aktar)</h2>
              <textarea
                className="vf4-textarea"
                rows={3}
                value={csvText}
                onChange={(e) => setCsvText(e.target.value)}
                placeholder="YouTube Studio / TikTok CSV verisini yapıştırın (boş bırakırsanız örnek veri yüklenir)..."
              />
              <div style={{ display: 'flex', gap: 10 }}>
                <button type="button" className="vf4-btn-glass sm" disabled={importingCsv} onClick={handleImportMemoryCSV}>
                  {importingCsv ? 'İşleniyor...' : 'CSV İçe Aktar & Kazanan Kuralları Öğren'}
                </button>
              </div>
              {(memoryData?.winning_rules || []).length > 0 && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {memoryData.winning_rules.slice(0, 4).map((r: any, i: number) => (
                    <div key={i} style={{ fontSize: '0.82rem', color: 'var(--vf4-ok)' }}>
                      • {typeof r === 'string' ? r : r.rule || r.summary || JSON.stringify(r)}
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <h2 style={{ margin: 0, fontSize: '1.05rem', fontWeight: 650 }}>Akıllı Trend Küratörü (Boşta Skorlanmış)</h2>
                <button type="button" className="vf4-btn-glass sm" onClick={loadGrowthExtras}>Yenile</button>
              </div>
              {(smartTrends?.items || smartTrends?.candidates || []).slice(0, 4).map((t: any, i: number) => (
                <div key={t.id || i} className="vf4-selectable-row" style={{ cursor: 'default', padding: '9px 12px' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.78rem' }}>
                    <span style={{ color: 'var(--vf4-ice)' }}>Skor: {t.story_score ?? t.opportunity_score ?? '-'}</span>
                    <button
                      type="button"
                      className="vf4-link-btn"
                      style={{ fontSize: '0.76rem', color: 'var(--vf4-amber)', padding: 0 }}
                      onClick={() => {
                        setTopicTitle(t.title || '');
                        setSourceSummary(t.summary || '');
                        setSubTab('hybrid');
                      }}
                    >
                      Üretime Al →
                    </button>
                  </div>
                  <div style={{ fontWeight: 600, fontSize: '0.86rem', marginTop: 2 }}>{t.title}</div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* ===================================================================
          TAB 5: GECE FABRİKASI (BATCH-BY-STAGE RTX 3060 Ti VRAM & TERMAL KORUMA)
         =================================================================== */}
      {subTab === 'night_factory' && (
        <div className="vf4-split-queue">
          <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
              <div>
                <h2 style={{ margin: 0, fontSize: '1.15rem', fontWeight: 650 }}>Gece Fabrikası &amp; 4 Aşamalı Batch-by-Stage GPU Hattı</h2>
                <div style={{ fontSize: '0.82rem', color: 'var(--vf4-ink-2)', marginTop: 2 }}>
                  RTX 3060 Ti (8 GB VRAM) için modelleri aşama aşama yükler ve boşaltır; VRAM taşmasını önler.
                </div>
              </div>
            </div>

            {/* LIVE GPU THERMAL & VRAM GUARD */}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 10 }}>
              <div className="vf4-selectable-row" style={{ cursor: 'default', padding: 12 }}>
                <div style={{ fontSize: '0.74rem', color: 'var(--vf4-ink-muted)', display: 'flex', alignItems: 'center', gap: 5 }}>
                  <Activity size={13} /> GPU Sıcaklığı
                </div>
                <div style={{ fontSize: '1.3rem', fontWeight: 700, color: (gpuTemp || 0) >= nightTempLimit ? 'var(--vf4-danger)' : 'var(--vf4-ok)' }}>
                  {gpuTemp != null ? `${gpuTemp}°C` : 'Ölçülüyor'}
                </div>
                <div style={{ fontSize: '0.72rem', color: 'var(--vf4-ink-muted)' }}>Limit: ≤ {nightTempLimit}°C</div>
              </div>
              <div className="vf4-selectable-row" style={{ cursor: 'default', padding: 12 }}>
                <div style={{ fontSize: '0.74rem', color: 'var(--vf4-ink-muted)', display: 'flex', alignItems: 'center', gap: 5 }}>
                  <Cpu size={13} /> Boş VRAM
                </div>
                <div style={{ fontSize: '1.3rem', fontWeight: 700, color: 'var(--vf4-ice)' }}>
                  {vramFreeMb != null ? `${(vramFreeMb / 1024).toFixed(1)} GB` : '-'}
                </div>
                <div style={{ fontSize: '0.72rem', color: 'var(--vf4-ink-muted)' }}>
                  Kullanılan: {vramUsedMb != null ? `${(vramUsedMb / 1024).toFixed(1)} GB` : '-'}
                </div>
              </div>
              <div className="vf4-selectable-row" style={{ cursor: 'default', padding: 12 }}>
                <div style={{ fontSize: '0.74rem', color: 'var(--vf4-ink-muted)' }}>Bekleyen Konu</div>
                <div style={{ fontSize: '1.3rem', fontWeight: 700, color: 'var(--vf4-amber)' }}>
                  {nightState?.pending_count ?? nightQueueItems.filter((q: any) => q.status === 'queued' || q.status === 'pending').length}
                </div>
                <div style={{ fontSize: '0.72rem', color: 'var(--vf4-ink-muted)' }}>
                  {gpuGuard?.safe_to_run === false ? 'Oyun/Yük Koruması Aktif' : 'Üretime Uygun'}
                </div>
              </div>
            </div>

            {/* 4 BATCH STAGES */}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))', gap: 8 }}>
              {[
                ['1. Senaryo', 'Gemma-4 / Qwen3.6'],
                ['2. Ses (48 kHz)', 'VoxCPM2'],
                ['3. Görsel', '2D + 2.5D + 3D'],
                ['4. Montaj', 'ASS + SFX + -14 LUFS'],
              ].map(([st, desc]) => (
                <div key={st} style={{ padding: 10, borderRadius: 12, border: '1px solid var(--vf4-border)', background: 'rgba(255,255,255,0.03)' }}>
                  <div style={{ fontSize: '0.8rem', fontWeight: 650, color: 'var(--vf4-ice)' }}>{st}</div>
                  <div style={{ fontSize: '0.72rem', color: 'var(--vf4-ink-muted)', marginTop: 2 }}>{desc}</div>
                </div>
              ))}
            </div>

            <div style={{ display: 'flex', gap: 14, alignItems: 'center', flexWrap: 'wrap' }}>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: '0.84rem', cursor: 'pointer' }}>
                <input type="checkbox" checked={nightEnabled} onChange={(e) => setNightEnabled(e.target.checked)} />
                <span>Gece Modu Aktif</span>
              </label>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: '0.84rem' }}>
                <span>Max GPU Sıcaklığı: <strong>{nightTempLimit}°C</strong></span>
                <input type="range" min={68} max={85} value={nightTempLimit} onChange={(e) => setNightTempLimit(Number(e.target.value))} />
              </label>
            </div>

            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
              <button type="button" className="vf4-btn-glass sm" disabled={nightBusy} onClick={() => handleRunNightBatch(true)}>
                Simülasyon (Dry-Run)
              </button>
              <button type="button" className="vf4-btn-primary sm" disabled={nightBusy} onClick={() => handleRunNightBatch(false)}>
                <Moon size={14} /> Gece Partisini Şimdi Başlat
              </button>
            </div>

            {nightRunResult && (
              <div className="vf4-selectable-row" style={{ cursor: 'default', fontSize: '0.82rem', color: 'var(--vf4-ice)' }}>
                Son Çalıştırma: <strong>{nightRunResult.status}</strong> · {nightRunResult.reason || `${nightRunResult.dispatched_jobs?.length || 0} iş planlandı`}
              </div>
            )}
          </div>

          <div className="vf4-glass-card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <h2 style={{ margin: 0, fontSize: '1.08rem', fontWeight: 650 }}>Toplu Konu Kuyruğu Ekle</h2>
            <textarea
              className="vf4-textarea"
              rows={5}
              value={nightTopicsText}
              onChange={(e) => setNightTopicsText(e.target.value)}
              placeholder="Her satıra 1 video konusu yazın..."
            />
            <div>
              <button type="button" className="vf4-btn-primary sm" disabled={nightBusy} onClick={handleEnqueueNight}>
                <Plus size={14} /> Gece Kuyruğuna Ekle
              </button>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 7, maxHeight: 240, overflowY: 'auto' }}>
              {nightQueueItems.slice(0, 12).map((item: any, idx: number) => (
                <div key={item.item_id || item.id || idx} className="vf4-selectable-row" style={{ cursor: 'default', padding: '8px 12px', display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                  <span style={{ fontSize: '0.84rem', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{item.topic_title || item.title}</span>
                  <span style={{ fontSize: '0.74rem', color: item.status === 'queued' || item.status === 'pending' ? 'var(--vf4-amber)' : 'var(--vf4-ok)' }}>{item.status}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
