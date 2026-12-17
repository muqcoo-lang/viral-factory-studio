export type Lang = 'tr' | 'en';

export type TopNavId = 'home' | 'create' | 'trends' | 'library' | 'publish_auto' | 'settings';

export type ScreenId =
  | 'overview'
  | 'story_studio'
  | 'story_timeline'
  | 'voice_studio'
  | 'studio'
  | 'queue'
  | 'library'
  | 'qc'
  | 'automation'
  | 'trends'
  | 'agents'
  | 'publish'
  | 'accounts'
  | 'analytics'
  | 'experiments'
  | 'channels'
  | 'models'
  | 'system';

export const TOP_NAV_ITEMS: Array<{ id: TopNavId; labelTr: string; labelEn: string; shortcut: string }> = [
  { id: 'home', labelTr: 'Ana Sayfa', labelEn: 'Home', shortcut: '1' },
  { id: 'create', labelTr: 'Üret', labelEn: 'Create', shortcut: '2' },
  { id: 'trends', labelTr: 'Trend Radarı', labelEn: 'Trend Radar', shortcut: '3' },
  { id: 'library', labelTr: 'Kütüphane', labelEn: 'Library', shortcut: '4' },
  { id: 'publish_auto', labelTr: 'Yayın & Otomasyon', labelEn: 'Publish & Auto', shortcut: '5' },
  { id: 'settings', labelTr: 'Ayarlar', labelEn: 'Settings', shortcut: '6' },
];

export const NAV_GROUPS: Array<{ titleTr: string; titleEn: string; items: Array<{ id: ScreenId; tr: string; en: string }> }> = [
  {
    titleTr: 'Komuta Merkezi',
    titleEn: 'Command Center',
    items: [
      { id: 'overview', tr: 'Ana Sayfa', en: 'Home' },
      { id: 'story_studio', tr: 'Hikâye Stüdyosu', en: 'Story Studio' },
      { id: 'story_timeline', tr: 'Sahne Zaman Çizelgesi', en: 'Shot Timeline' },
      { id: 'voice_studio', tr: 'Ses Stüdyosu & Klonlama', en: 'Voice Studio & Cloning' },
      { id: 'studio', tr: 'Tekil & Klasik Üretim', en: 'Single & Studio' },
      { id: 'queue', tr: 'İş Kuyruğu', en: 'Job Queue' },
    ],
  },
  {
    titleTr: 'İçerik & Araştırma',
    titleEn: 'Content & Discovery',
    items: [
      { id: 'trends', tr: 'Aktif Trend Radarı', en: 'Active Trend Radar' },
      { id: 'library', tr: 'Kütüphane & Paketler', en: 'Library & Bundles' },
      { id: 'qc', tr: 'Kalite Kontrol (QC)', en: 'Quality Control' },
    ],
  },
  {
    titleTr: 'Yayın & Otomasyon',
    titleEn: 'Publishing & Automation',
    items: [
      { id: 'publish', tr: 'Yayın Takvimi', en: 'Publish Calendar' },
      { id: 'automation', tr: 'Otomasyon & n8n', en: 'Automation & n8n' },
      { id: 'accounts', tr: 'Hesaplar', en: 'Accounts' },
    ],
  },
  {
    titleTr: 'Sistem & Analitik',
    titleEn: 'System & Analytics',
    items: [
      { id: 'analytics', tr: 'Analitik', en: 'Analytics' },
      { id: 'experiments', tr: 'Deneyler', en: 'Experiments' },
      { id: 'channels', tr: 'Kanallar & Marka', en: 'Channels & Brand' },
      { id: 'models', tr: 'Modeller', en: 'Models' },
      { id: 'agents', tr: 'Ajanlar', en: 'Agents' },
      { id: 'system', tr: 'Sistem Merkezi & Güvenlik', en: 'System Center & Security' },
    ],
  },
];

export const COPY = {
  tr: {
    appName: 'Viral Factory AI',
    appSub: 'SİNEMA STÜDYOSU 4.0',
    killActive: 'Yayın Kilidi Aktif',
    killOff: 'Harici Yayın Açık',
    searchPlaceholder: 'Ara veya komut çalıştır... (Ctrl+K)',
    startWizard: 'Kurulum Sihirbazı',
    viralDisclaimer: 'Bu sezgisel (heuristic) bir potansiyel puanıdır; gerçek izlenme veya viral olasılık garantisi değildir.',
  },
  en: {
    appName: 'Viral Factory AI',
    appSub: 'CINEMA STUDIO 4.0',
    killActive: 'Publish Lock Active',
    killOff: 'Live Publishing Open',
    searchPlaceholder: 'Search or jump to command... (Ctrl+K)',
    startWizard: 'Setup Wizard',
    viralDisclaimer: 'This is a heuristic potential score, not a probability or guaranteed view count.',
  },
};
