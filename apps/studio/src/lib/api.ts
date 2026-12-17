/**
 * Typed Control Plane API client (Creator Studio 3.0) with loopback session bootstrap,
 * CSRF protection, JSON requests, and multipart FormData media/voice uploads.
 */

export interface APIErrorShape {
  error: {
    code: string;
    message: string;
    details?: unknown;
  };
  request_id?: string;
}

export class ApiError extends Error {
  status: number;
  code: string;
  details?: unknown;

  constructor(message: string, status: number, code: string, details?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

let csrfToken = '';
let sessionPromise: Promise<void> | null = null;

export function resetSessionCache(): void {
  csrfToken = '';
  sessionPromise = null;
}

export async function ensureSession(): Promise<void> {
  if (csrfToken) return;
  if (!sessionPromise) {
    sessionPromise = fetch('/api/v1/auth/session', {
      method: 'POST',
      credentials: 'include',
    })
      .then(async (res) => {
        if (!res.ok) {
          throw new ApiError(
            res.status === 401 || res.status === 403
              ? 'Yerel oturum yetkisiz (401/403)'
              : `Yerel oturum başlatılamadı (HTTP ${res.status})`,
            res.status,
            `HTTP_${res.status}`,
          );
        }
        let data: any;
        try {
          data = await res.json();
        } catch {
          throw new ApiError('Oturum yanıtı bozuk JSON içeriyor', 502, 'MALFORMED_JSON');
        }
        if (!data || typeof data !== 'object' || !data.csrf_token) {
          throw new ApiError('Geçersiz oturum yanıtı', 502, 'MALFORMED_JSON');
        }
        csrfToken = data.csrf_token;
      })
      .finally(() => {
        sessionPromise = null;
      });
  }
  return sessionPromise;
}

export async function apiRequest<T = any>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  await ensureSession();
  const method = (options.method || 'GET').toUpperCase();
  const isFormData = typeof FormData !== 'undefined' && options.body instanceof FormData;
  const headers: Record<string, string> = {
    ...(options.headers as Record<string, string> | undefined),
  };
  if (options.body && !isFormData && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json';
  }
  if (csrfToken && ['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
    headers['X-VF-CSRF'] = csrfToken;
  }

  let res: Response;
  try {
    res = await fetch(path, {
      ...options,
      method,
      headers,
      credentials: 'include',
    });
  } catch (networkErr: any) {
    throw new ApiError(
      networkErr?.message || 'Sunucuya erişilemiyor (ağ hatası)',
      0,
      'NETWORK_ERROR',
    );
  }

  if (res.status === 401 || res.status === 403) {
    csrfToken = '';
    try {
      await ensureSession();
    } catch {
      throw new ApiError(`Yetkisiz erişim (HTTP ${res.status})`, res.status, `HTTP_${res.status}`);
    }
    if (csrfToken && ['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
      headers['X-VF-CSRF'] = csrfToken;
    }
    res = await fetch(path, {
      ...options,
      method,
      headers,
      credentials: 'include',
    });
  }

  const contentType = res.headers.get('content-type') || '';
  let data: any;
  if (contentType.includes('application/json')) {
    const rawText = await res.text();
    try {
      data = JSON.parse(rawText);
    } catch {
      throw new ApiError('Sunucudan bozuk JSON yanıtı alındı', res.status || 502, 'MALFORMED_JSON');
    }
  } else {
    data = await res.text();
  }

  if (!res.ok) {
    const code =
      typeof data === 'object' && data?.error?.code ? String(data.error.code) : `HTTP_${res.status}`;
    const errMsg =
      typeof data === 'object' && data?.error?.message
        ? `${code}: ${data.error.message}`
        : `HTTP ${res.status}`;
    throw new ApiError(errMsg, res.status, code, data?.error?.details);
  }
  return data as T;
}

export const api = {
  // --- Core System & Legacy Preserved Endpoints ---
  getHealth: () => apiRequest('/api/v1/health'),
  getOverview: () => apiRequest('/api/v1/system/overview'),
  getResources: () => apiRequest('/api/v1/system/resources'),
  startCheck: () => apiRequest('/api/v1/system/start-check', { method: 'POST' }),
  getSettings: () => apiRequest('/api/v1/system/settings'),
  patchSetting: (key: string, value_json: Record<string, unknown>, confirm_critical_change = false) =>
    apiRequest(`/api/v1/system/settings/${encodeURIComponent(key)}`, {
      method: 'PATCH',
      body: JSON.stringify({ value_json, confirm_critical_change }),
    }),
  pauseSystem: () => apiRequest('/api/v1/system/pause', { method: 'POST' }),
  resumeSystem: () => apiRequest('/api/v1/system/resume', { method: 'POST' }),
  killPublishing: (enabled: boolean, reason: string) =>
    apiRequest('/api/v1/system/kill-publishing', {
      method: 'POST',
      body: JSON.stringify({ enabled, reason }),
    }),
  recoverLeases: () => apiRequest('/api/v1/system/recover-leases', { method: 'POST' }),
  getAudit: () => apiRequest('/api/v1/system/audit'),
  getLogs: (service: string) => apiRequest(`/api/v1/system/logs?service=${encodeURIComponent(service)}`),
  getN8nWorkflows: () => apiRequest('/api/v1/n8n/workflows'),

  getChannels: () => apiRequest('/api/v1/channels'),
  createChannel: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/channels', { method: 'POST', body: JSON.stringify(payload) }),
  updateChannel: (id: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/channels/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),

  getModels: () => apiRequest('/api/v1/models'),
  syncModels: () => apiRequest('/api/v1/models/sync', { method: 'POST' }),
  testModel: (id: string) => apiRequest(`/api/v1/models/${encodeURIComponent(id)}/test`, { method: 'POST' }),
  unloadModels: () => apiRequest('/api/v1/models/unload', { method: 'POST' }),

  getAgents: () => apiRequest('/api/v1/agents'),
  updateAgent: (role: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/agents/${role}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  getAgentPrompts: (role: string) => apiRequest(`/api/v1/agents/${role}/prompts`),
  createAgentPrompt: (role: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/agents/${role}/prompts`, { method: 'POST', body: JSON.stringify(payload) }),

  getTrends: (status?: string) => apiRequest(`/api/v1/trends${status ? `?status=${status}` : ''}`),
  ingestTrends: (offline_evergreen = false) =>
    apiRequest(`/api/v1/trends/ingest?offline_evergreen=${offline_evergreen}`, { method: 'POST' }),
  addManualTrend: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/trends/manual', { method: 'POST', body: JSON.stringify(payload) }),
  patchTrend: (id: string, status: string) =>
    apiRequest(`/api/v1/trends/${id}`, { method: 'PATCH', body: JSON.stringify({ status }) }),

  getProductions: (status?: string) => apiRequest(`/api/v1/productions${status ? `?status=${status}` : ''}`),
  getProduction: (id: string) => apiRequest(`/api/v1/productions/${id}`),
  createProduction: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/productions', { method: 'POST', body: JSON.stringify(payload) }),
  reviseProduction: (id: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/productions/${id}/revise`, { method: 'POST', body: JSON.stringify(payload) }),
  getProductionQC: (id: string) => apiRequest(`/api/v1/productions/${id}/qc`),

  getJobs: (status?: string) => apiRequest(`/api/v1/jobs${status ? `?status=${encodeURIComponent(status)}` : ''}`),
  getJobDetail: (id: string) => apiRequest(`/api/v1/jobs/${encodeURIComponent(id)}/detail`),
  getActiveJobCapsule: () => apiRequest('/api/v1/jobs/active-capsule'),
  getWorkerStatus: () => apiRequest('/api/v1/jobs/worker-status'),
  startOrRepairWorker: () => apiRequest('/api/v1/jobs/worker/start-repair', { method: 'POST' }),
  pauseGlobalQueue: (reason = 'user_queue_pause') =>
    apiRequest('/api/v1/jobs/queue/pause', { method: 'POST', body: JSON.stringify({ reason }) }),
  resumeGlobalQueue: () => apiRequest('/api/v1/jobs/queue/resume', { method: 'POST' }),
  reorderQueueJobs: (job_ids: string[]) =>
    apiRequest('/api/v1/jobs/reorder', { method: 'POST', body: JSON.stringify({ job_ids }) }),
  clearJobHistory: (include_failed = false) =>
    apiRequest(`/api/v1/jobs/history?include_failed=${include_failed}`, { method: 'DELETE' }),
  pauseJob: (id: string) => apiRequest(`/api/v1/jobs/${encodeURIComponent(id)}/pause`, { method: 'POST' }),
  resumeJob: (id: string) => apiRequest(`/api/v1/jobs/${encodeURIComponent(id)}/resume`, { method: 'POST' }),
  updateJobPriority: (id: string, priority: number) =>
    apiRequest(`/api/v1/jobs/${encodeURIComponent(id)}/priority?priority=${priority}`, { method: 'POST' }),
  openJobFolder: (id: string) => apiRequest(`/api/v1/jobs/${encodeURIComponent(id)}/open-folder`, { method: 'POST' }),
  cancelJob: (id: string) => apiRequest(`/api/v1/jobs/${encodeURIComponent(id)}/cancel`, { method: 'POST' }),
  retryJob: (id: string) => apiRequest(`/api/v1/jobs/${encodeURIComponent(id)}/retry`, { method: 'POST' }),

  // --- Video Drafts & Presets (ONARIM Section 3 — NEVER auto-starts render!) ---
  listDrafts: (is_preset?: boolean) =>
    apiRequest(`/api/v1/drafts${is_preset !== undefined ? `?is_preset=${is_preset}` : ''}`),
  createDraft: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/drafts', { method: 'POST', body: JSON.stringify(payload) }),
  updateDraft: (id: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/drafts/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(payload) }),
  duplicateDraft: (id: string) =>
    apiRequest(`/api/v1/drafts/${encodeURIComponent(id)}/duplicate`, { method: 'POST' }),
  deleteDraft: (id: string) =>
    apiRequest(`/api/v1/drafts/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  createApproval: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/approvals', { method: 'POST', body: JSON.stringify(payload) }),
  getLicenses: () => apiRequest('/api/v1/licenses'),

  getAccounts: () => apiRequest('/api/v1/accounts'),
  getAccountsSetupDiagnostics: () => apiRequest('/api/v1/accounts/setup-diagnostics'),
  connectAccount: (platform: string, login_method?: string) => {
    const resolvedMethod = login_method || (platform === 'instagram' ? 'instagram_login' : platform === 'tiktok' ? 'oauth2_pkce' : 'oauth2_pkce');
    return apiRequest(`/api/v1/accounts/${encodeURIComponent(platform)}/connect`, {
      method: 'POST',
      body: JSON.stringify({ login_method: resolvedMethod }),
    });
  },
  saveOAuthConfigWizard: (payload: {
    platform?: string;
    client_id?: string;
    client_secret?: string;
    redirect_uri?: string;
    instagram_login_method?: 'instagram_login' | 'facebook_login';
    clear_platform?: boolean;
  }) => apiRequest('/api/v1/accounts/config-wizard', { method: 'POST', body: JSON.stringify(payload) }),
  testAccount: (id: string) => apiRequest(`/api/v1/accounts/${encodeURIComponent(id)}/test`, { method: 'POST' }),
  refreshAccountToken: (id: string) => apiRequest(`/api/v1/accounts/${encodeURIComponent(id)}/refresh`, { method: 'POST' }),
  updateAccountPermissions: (
    id: string,
    payload: { auto_publish_allowed?: boolean; channel_id?: string | null; audit_status?: string },
  ) =>
    apiRequest(`/api/v1/accounts/${encodeURIComponent(id)}/permissions`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  disconnectAccount: (id: string) => apiRequest(`/api/v1/accounts/${encodeURIComponent(id)}/disconnect`, { method: 'POST' }),

  getPublishIntents: () => apiRequest('/api/v1/publish-intents'),
  createPublishIntent: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/publish-intents', { method: 'POST', body: JSON.stringify(payload) }),
  executePublishIntent: (id: string, dry_run = true, confirm_live_upload = false) =>
    apiRequest(`/api/v1/publish-intents/${id}/execute`, {
      method: 'POST',
      body: JSON.stringify({ dry_run, confirm_live_upload }),
    }),
  markUserPublished: (id: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/publish-intents/${id}/mark-user-published`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  cancelPublishIntent: (id: string) => apiRequest(`/api/v1/publish-intents/${id}/cancel`, { method: 'POST' }),

  getAnalytics: (platform?: string) => apiRequest(`/api/v1/analytics${platform ? `?platform=${platform}` : ''}`),
  collectAnalytics: () => apiRequest('/api/v1/analytics/collect', { method: 'POST' }),

  getExperiments: () => apiRequest('/api/v1/experiments'),
  createExperiment: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/experiments', { method: 'POST', body: JSON.stringify(payload) }),
  evaluateExperiments: () => apiRequest('/api/v1/experiments/evaluate', { method: 'POST' }),
  rollbackStrategy: (id: string) => apiRequest(`/api/v1/strategies/${id}/rollback`, { method: 'POST' }),

  getBackups: () => apiRequest('/api/v1/backups'),
  createBackup: (include_media = false, include_encrypted_secrets = false, confirm_encrypted_secrets = false) =>
    apiRequest('/api/v1/backups', {
      method: 'POST',
      body: JSON.stringify({ include_media, include_encrypted_secrets, confirm_encrypted_secrets }),
    }),

  // --- Turkish Voice Studio 3.0 & Sesimi Klonla ---
  getVoiceHealth: () => apiRequest('/api/v1/voice/health'),
  getVoices: () => apiRequest('/api/v1/voice/voices'),
  getVoiceBenchmarks: () => apiRequest('/api/v1/voice/benchmarks'),
  getVoiceDirectorEmotions: () => apiRequest('/api/v1/voice/director/emotions'),
  getPronunciationDict: () => apiRequest('/api/v1/voice/pronunciation'),
  updatePronunciationDict: (entries: Record<string, string>) =>
    apiRequest('/api/v1/voice/pronunciation', { method: 'PUT', body: JSON.stringify({ entries }) }),
  synthesizeVoice: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/voice/synthesize', { method: 'POST', body: JSON.stringify(payload) }),
  synthesizeDirectedVoice: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/voice/director/synthesize', { method: 'POST', body: JSON.stringify(payload) }),
  resynthesizeSentence: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/voice/director/resynthesize-sentence', { method: 'POST', body: JSON.stringify(payload) }),
  compareVoiceAB: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/voice/director/ab-compare', { method: 'POST', body: JSON.stringify(payload) }),
  rerenderStoryShot: (episodeId: string, shotId: string, payload: Record<string, unknown> = { profile: 'final' }) =>
    apiRequest(`/api/v1/story/episodes/${encodeURIComponent(episodeId)}/shots/${encodeURIComponent(shotId)}/rerender`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  unloadVoice: (engine?: string) =>
    apiRequest(`/api/v1/voice/unload${engine ? `?engine=${encodeURIComponent(engine)}` : ''}`, { method: 'POST' }),
  listVoiceClones: () => apiRequest('/api/v1/voice/clones'),
  createVoiceClone: (formData: FormData) =>
    apiRequest('/api/v1/voice/clones', { method: 'POST', body: formData }),
  setDefaultVoiceClone: (profileId: string) =>
    apiRequest(`/api/v1/voice/clones/${encodeURIComponent(profileId)}/default`, { method: 'POST' }),
  revokeVoiceClone: (profileId: string, reason: string) =>
    apiRequest(`/api/v1/voice/clones/${encodeURIComponent(profileId)}/revoke`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),
  deleteVoiceClone: (profileId: string) =>
    apiRequest(`/api/v1/voice/clones/${encodeURIComponent(profileId)}`, { method: 'DELETE' }),
  createDesignedVoice: (payload: {
    display_name: string;
    voice_prompt: string;
    sample_text?: string;
    emotion?: string;
    seed?: number;
  }) => apiRequest('/api/v1/voice/design', { method: 'POST', body: JSON.stringify(payload) }),
  previewDesignedVoice: (payload: {
    voice_prompt: string;
    sample_text: string;
    emotion?: string;
    seed?: number;
    broadcast_master?: boolean;
  }) => apiRequest('/api/v1/voice/design/preview', { method: 'POST', body: JSON.stringify(payload) }),
  synthesizeDialogue: (payload: {
    lines: Array<{
      speaker: string;
      text: string;
      engine: string;
      voice_id: string;
      voice_profile_id?: string | null;
      voice_prompt?: string | null;
      emotion: string;
      pause_after_ms?: number;
    }>;
    broadcast_master?: boolean;
  }) => apiRequest('/api/v1/voice/dialogue', { method: 'POST', body: JSON.stringify(payload) }),
  repairBundleAudio: (bundleId: string) =>
    apiRequest(`/api/v1/bundles/${encodeURIComponent(bundleId)}/repair-audio`, { method: 'POST' }),

  // --- Story Engine, Shot Timeline & Audience Voting ---
  getStorySeries: () => apiRequest('/api/v1/story/series'),
  generateStorySeries: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/story/series/generate', { method: 'POST', body: JSON.stringify(payload) }),
  generateNextEpisode: (seriesId: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/story/series/${encodeURIComponent(seriesId)}/episodes/generate`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getStoryEpisode: (episodeId: string) => apiRequest(`/api/v1/story/episodes/${encodeURIComponent(episodeId)}`),
  updateStoryShot: (episodeId: string, shotId: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/story/episodes/${encodeURIComponent(episodeId)}/shots/${encodeURIComponent(shotId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  renderStoryEpisode: (episodeId: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/story/episodes/${encodeURIComponent(episodeId)}/render`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  enqueueStoryEpisode: (episodeId: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/story/episodes/${encodeURIComponent(episodeId)}/enqueue`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  openStoryVoting: (episodeId: string, windowHours = 24) =>
    apiRequest(`/api/v1/story/episodes/${encodeURIComponent(episodeId)}/voting/open?window_hours=${windowHours}`, {
      method: 'POST',
    }),
  submitStoryVote: (episodeId: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/story/episodes/${encodeURIComponent(episodeId)}/votes`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  closeStoryVoting: (episodeId: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/story/episodes/${encodeURIComponent(episodeId)}/voting/close`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // --- Viral Factory 4.0: Active Trend Radar (11 Categories + Filters + 5 Approaches) ---
  getTrendRadar: (params?: {
    region?: string;
    language?: string;
    source?: string;
    category?: string;
    fmt?: string;
    time_window?: string;
    trend_direction?: string;
    status?: string;
    favorite_only?: boolean;
    watchlist_only?: boolean;
    q?: string;
  }) => {
    const qs = new URLSearchParams();
    if (params?.region && params.region !== 'ALL') qs.set('region', params.region);
    if (params?.language && params.language !== 'ALL') qs.set('language', params.language);
    if (params?.source && params.source !== 'ALL') qs.set('source', params.source);
    if (params?.category && params.category !== 'ALL') qs.set('category', params.category);
    if (params?.fmt && params.fmt !== 'ALL') qs.set('fmt', params.fmt);
    if (params?.time_window && params.time_window !== 'ALL') qs.set('time_window', params.time_window);
    if (params?.trend_direction && params.trend_direction !== 'ALL') qs.set('trend_direction', params.trend_direction);
    if (params?.status && params.status !== 'ALL') qs.set('status', params.status);
    if (params?.favorite_only) qs.set('favorite_only', 'true');
    if (params?.watchlist_only) qs.set('watchlist_only', 'true');
    if (params?.q) qs.set('q', params.q);
    const s = qs.toString();
    return apiRequest(`/api/v1/trends/radar${s ? `?${s}` : ''}`);
  },
  patchTrendCandidate: (candidateId: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/trends/candidates/${encodeURIComponent(candidateId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  regenerateTrendHooks: (candidateId: string) =>
    apiRequest(`/api/v1/trends/candidates/${encodeURIComponent(candidateId)}/regenerate-hooks`, { method: 'POST' }),
  fetchLiveTrends: (regions = ['TR', 'GLOBAL'], include_rss = true) =>
    apiRequest('/api/v1/trends/radar/fetch', { method: 'POST', body: JSON.stringify({ regions, include_rss }) }),
  importManualTrends: (payload: { csv_text?: string; url?: string; title?: string; region?: string; language?: string }) =>
    apiRequest('/api/v1/trends/radar/import', { method: 'POST', body: JSON.stringify(payload) }),
  saveYouTubeApiKey: (api_key: string) =>
    apiRequest('/api/v1/trends/radar/youtube-key', { method: 'PUT', body: JSON.stringify({ api_key }) }),

  // --- Creator Studio 3.0/4.0: Unified Cinema, Publish Bundles & Manual Upload ---
  listBundles: (content_type?: string, grouped = false) => {
    const qs = new URLSearchParams();
    if (content_type && content_type !== 'ALL') qs.set('content_type', content_type);
    if (grouped) qs.set('grouped', 'true');
    const s = qs.toString();
    return apiRequest(`/api/v1/bundles${s ? `?${s}` : ''}`);
  },
  listBundlesFiltered: (params?: {
    view?: 'all' | 'drafts' | 'ready' | 'favorites' | 'archived' | 'trash' | 'missing';
    content_type?: string;
    channel_id?: string;
    status?: string;
    tag?: string;
    collection?: string;
    q?: string;
    min_duration?: number;
    max_duration?: number;
    sort?: 'newest' | 'oldest' | 'title' | 'duration' | 'size';
    grouped?: boolean;
  }) => {
    const qs = new URLSearchParams();
    if (params?.view) qs.set('view', params.view);
    if (params?.content_type && params.content_type !== 'ALL') qs.set('content_type', params.content_type);
    if (params?.channel_id && params.channel_id !== 'ALL') qs.set('channel_id', params.channel_id);
    if (params?.status && params.status !== 'ALL') qs.set('status', params.status);
    if (params?.tag) qs.set('tag', params.tag);
    if (params?.collection) qs.set('collection', params.collection);
    if (params?.q) qs.set('q', params.q);
    if (params?.min_duration !== undefined) qs.set('min_duration', String(params.min_duration));
    if (params?.max_duration !== undefined) qs.set('max_duration', String(params.max_duration));
    if (params?.sort) qs.set('sort', params.sort);
    if (params?.grouped) qs.set('grouped', 'true');
    const s = qs.toString();
    return apiRequest(`/api/v1/bundles${s ? `?${s}` : ''}`);
  },
  archiveBundle: (bundleId: string) =>
    apiRequest(`/api/v1/bundles/${encodeURIComponent(bundleId)}/archive`, { method: 'POST' }),
  unarchiveBundle: (bundleId: string) =>
    apiRequest(`/api/v1/bundles/${encodeURIComponent(bundleId)}/unarchive`, { method: 'POST' }),
  favoriteBundle: (bundleId: string, favorite?: boolean) =>
    apiRequest(
      `/api/v1/bundles/${encodeURIComponent(bundleId)}/favorite${favorite !== undefined ? `?favorite=${favorite}` : ''}`,
      { method: 'POST' },
    ),
  trashBundle: (bundleId: string) =>
    apiRequest(`/api/v1/bundles/${encodeURIComponent(bundleId)}/trash`, { method: 'POST' }),
  restoreBundle: (bundleId: string) =>
    apiRequest(`/api/v1/bundles/${encodeURIComponent(bundleId)}/restore`, { method: 'POST' }),
  duplicateBundle: (bundleId: string) =>
    apiRequest(`/api/v1/bundles/${encodeURIComponent(bundleId)}/duplicate`, { method: 'POST' }),
  getBundleDeleteImpact: (bundleId: string) =>
    apiRequest(`/api/v1/bundles/${encodeURIComponent(bundleId)}/delete-impact`),
  permanentDeleteBundle: (bundleId: string, confirm = true) =>
    apiRequest(`/api/v1/bundles/${encodeURIComponent(bundleId)}/permanent?confirm=${confirm}`, { method: 'DELETE' }),
  bulkBundlesAction: (
    bundle_ids: string[],
    action: 'archive' | 'unarchive' | 'favorite' | 'unfavorite' | 'trash' | 'restore' | 'permanent_delete',
    confirm = false,
  ) =>
    apiRequest('/api/v1/bundles/bulk', {
      method: 'POST',
      body: JSON.stringify({ bundle_ids, action, confirm }),
    }),
  reconcileBundleFiles: () => apiRequest('/api/v1/bundles/reconcile-files', { method: 'POST' }),
  openBundleFolder: (bundleId: string) =>
    apiRequest(`/api/v1/bundles/${encodeURIComponent(bundleId)}/open-folder`, { method: 'POST' }),
  setTrashAutoPurge: (enabled: boolean, days = 30) =>
    apiRequest('/api/v1/bundles/settings/auto-purge', {
      method: 'PUT',
      body: JSON.stringify({ enabled, days }),
    }),
  getBundleDetail: (bundleId: string) => apiRequest(`/api/v1/bundles/${encodeURIComponent(bundleId)}`),
  updateBundle: (bundleId: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/bundles/${encodeURIComponent(bundleId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  produceSingleVideo: (payload: Record<string, unknown>, idempotencyKey?: string) =>
    apiRequest('/api/v1/studio/produce-single', {
      method: 'POST',
      headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined,
      body: JSON.stringify(payload),
    }),
  uploadManualVideo: (formData: FormData) =>
    apiRequest('/api/v1/media/upload', { method: 'POST', body: formData }),

  // --- Viral Factory 4.0: Unified Editor, 7-Weight QC, Reference Analyzer, Viral Lab, Brand Kit, NL Assistant, Commercial ---
  listEditorProjects: () => apiRequest('/api/v1/v4/editor/projects'),
  getEditorProject: (ref: string) => apiRequest(`/api/v1/v4/editor/projects/${encodeURIComponent(ref)}`),
  saveEditorProject: (ref: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/v4/editor/projects/${encodeURIComponent(ref)}`, { method: 'PUT', body: JSON.stringify(payload) }),
  undoEditorProject: (ref: string) =>
    apiRequest(`/api/v1/v4/editor/projects/${encodeURIComponent(ref)}/undo`, { method: 'POST' }),
  redoEditorProject: (ref: string) =>
    apiRequest(`/api/v1/v4/editor/projects/${encodeURIComponent(ref)}/redo`, { method: 'POST' }),
  splitEditorScene: (ref: string, shot_id: string, split_at_word_index?: number) =>
    apiRequest(`/api/v1/v4/editor/projects/${encodeURIComponent(ref)}/split`, {
      method: 'POST',
      body: JSON.stringify({ shot_id, split_at_word_index }),
    }),
  compareEditorVersions: (ref: string, v_a: number, v_b: number) =>
    apiRequest(`/api/v1/v4/editor/projects/${encodeURIComponent(ref)}/compare?v_a=${v_a}&v_b=${v_b}`),
  rerenderEditorScene: (ref: string, payload: { shot_id: string; profile?: string; voice_engine?: string; voice_profile_id?: string | null }) =>
    apiRequest(`/api/v1/v4/editor/projects/${encodeURIComponent(ref)}/rerender-scene`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  analyzeReferenceVideo: (formData: FormData) =>
    apiRequest('/api/v1/v4/reference-analyze', { method: 'POST', body: formData }),
  analyzeQC7: (payload: { bundle_id?: string; episode_id?: string }) =>
    apiRequest('/api/v1/v4/qc/analyze', { method: 'POST', body: JSON.stringify(payload) }),
  generateViralLabMatrix: (payload: { topic_title: string; source_summary?: string; category?: string; bundle_id?: string }) =>
    apiRequest('/api/v1/v4/viral-lab/matrix', { method: 'POST', body: JSON.stringify(payload) }),
  getChannelBrandKit: (channelId: string) =>
    apiRequest(`/api/v1/v4/channels/${encodeURIComponent(channelId)}/brand-kit`),
  updateChannelBrandKit: (channelId: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/v4/channels/${encodeURIComponent(channelId)}/brand-kit`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  planAssistant: (prompt: string, channel_id?: string) =>
    apiRequest('/api/v1/v4/assistant/plan', { method: 'POST', body: JSON.stringify({ prompt, channel_id }) }),
  applyAssistant: (plan_id: string, confirm_external_action = false) =>
    apiRequest('/api/v1/v4/assistant/apply', { method: 'POST', body: JSON.stringify({ plan_id, confirm_external_action }) }),
  runIstanbul3SlotDryRun: (simulate_candidate_cap?: number) =>
    apiRequest(`/api/v1/v4/automation/istanbul-3slot-dryrun${simulate_candidate_cap !== undefined ? `?simulate_candidate_cap=${simulate_candidate_cap}` : ''}`, {
      method: 'POST',
    }),
  moveCalendarIntent: (intentId: string, scheduled_at_utc: string) =>
    apiRequest(`/api/v1/v4/calendar/intents/${encodeURIComponent(intentId)}/move`, {
      method: 'PATCH',
      body: JSON.stringify({ scheduled_at_utc, check_quiet_hours: true }),
    }),
  getStorageBreakdown: () => apiRequest('/api/v1/v4/commercial/storage'),
  cleanupStorage: (payload: { include_voice_cache?: boolean; include_tmp?: boolean; execute_delete?: boolean; user_confirmed?: boolean }) =>
    apiRequest('/api/v1/v4/commercial/cleanup', { method: 'POST', body: JSON.stringify(payload) }),
  exportMigrationZip: () => apiRequest('/api/v1/v4/commercial/migration-export', { method: 'POST' }),
  getLicenseState: () => apiRequest('/api/v1/v4/commercial/license'),
  setLicenseMode: (mode: string) =>
    apiRequest('/api/v1/v4/commercial/license', { method: 'POST', body: JSON.stringify({ mode }) }),
  getTelemetryPref: () => apiRequest('/api/v1/v4/commercial/telemetry'),
  setTelemetryPref: (enabled: boolean) =>
    apiRequest('/api/v1/v4/commercial/telemetry', { method: 'PUT', body: JSON.stringify({ enabled }) }),
  getProductionDefaults: () => apiRequest('/api/v1/v4/settings/production-defaults'),
  updateProductionDefaults: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/v4/settings/production-defaults', { method: 'PUT', body: JSON.stringify(payload) }),
  getUpdatesManifest: () => apiRequest('/api/v1/v4/commercial/updates'),
  getNotifications: () => apiRequest('/api/v1/v4/notifications'),
  markNotificationsRead: () => apiRequest('/api/v1/v4/notifications/mark-read', { method: 'POST' }),
  globalSearch: (q: string) => apiRequest(`/api/v1/v4/search?q=${encodeURIComponent(q)}`),
  getHelpCenter: (q?: string) => apiRequest(`/api/v1/v4/help${q ? `?q=${encodeURIComponent(q)}` : ''}`),

  // --- Creator Studio 3.0: Automation Center & 3-Way Emergency Stops ---
  getAutomationOverview: () => apiRequest('/api/v1/automation/overview'),
  createAutomationRule: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/automation/rules', { method: 'POST', body: JSON.stringify(payload) }),
  automationRuleAction: (ruleId: string, action: 'start' | 'pause' | 'resume' | 'stop' | 'cancel_queued' | 'delete' | 'dry-run' | 'run-now') =>
    apiRequest(`/api/v1/automation/rules/${encodeURIComponent(ruleId)}/${action}`, { method: 'POST' }),
  setEmergencyStops: (payload: { publish_stopped?: boolean; automation_stopped?: boolean; production_stopped?: boolean; reason?: string }) =>
    apiRequest('/api/v1/automation/emergency-stops', { method: 'POST', body: JSON.stringify(payload) }),

  // --- Creator Studio 3.0: System Center & Licenses ---
  scanSystemCenter: () => apiRequest('/api/v1/system-center/scan'),
  runSystemCenterAction: (payload: { component_key: string; action: 'verify' | 'repair' | 'cleanup_cache'; user_confirmed: boolean }) =>
    apiRequest('/api/v1/system-center/action', { method: 'POST', body: JSON.stringify(payload) }),
  createDiagnosticsZip: () => apiRequest('/api/v1/system-center/diagnostics-zip', { method: 'POST' }),
  getLicensesSummary: () => apiRequest('/api/v1/licenses/summary'),

  // --- Content Factory 4.1 & Creator Station Pro (Multi-AI, 2D/2.5D/3D, Vault, Growth, Night Factory, NLE/Multi-Cut) ---
  getFactoryAIRoles: () => apiRequest('/api/v1/factory/ai-roles'),
  updateFactoryAIRoles: (overrides: Record<string, string>) =>
    apiRequest('/api/v1/factory/ai-roles', { method: 'PUT', body: JSON.stringify({ overrides }) }),
  generateFactoryHybridScript: (payload: {
    topic_title: string;
    source_summary?: string;
    selected_hook?: string;
    category?: string;
    format_key?: string;
    target_duration_sec?: number;
    channel_key?: string;
    use_llm?: boolean;
    run_fact_check?: boolean;
    run_retention_check?: boolean;
  }) => apiRequest('/api/v1/factory/script/generate', { method: 'POST', body: JSON.stringify(payload) }),
  runFactoryFactCheck: (payload: { topic_title: string; source_summary?: string; scenes: any[]; use_llm?: boolean }) =>
    apiRequest('/api/v1/factory/script/fact-check', { method: 'POST', body: JSON.stringify(payload) }),
  analyzeFactoryRetention: (payload: { scenes: any[]; bundle_id?: string }) =>
    apiRequest('/api/v1/factory/retention/analyze', { method: 'POST', body: JSON.stringify(payload) }),
  getFactoryVisualStatus: () => apiRequest('/api/v1/factory/visuals/status'),
  renderFactory2DPreview: (payload: {
    template_key: string;
    title: string;
    subtitle?: string;
    visual_data?: Record<string, unknown>;
    accent_hex?: string;
    duration_sec?: number;
    aspect_ratio?: '9:16' | '16:9';
  }) => apiRequest('/api/v1/factory/visuals/render-2d-preview', { method: 'POST', body: JSON.stringify(payload) }),
  setFactoryCloudVideoKey: (payload: { provider: 'veo' | 'veo3' | 'kling' | 'runway' | 'sora'; api_key: string; opt_in: boolean }) =>
    apiRequest('/api/v1/factory/visuals/cloud-key', { method: 'POST', body: JSON.stringify(payload) }),
  listFactorySFX: () => apiRequest('/api/v1/factory/sfx'),
  listFactoryBrandAssets: (category?: string, channelId?: string) => {
    const qs = new URLSearchParams();
    if (category && category !== 'ALL') qs.set('category', category);
    if (channelId) qs.set('channel_id', channelId);
    const s = qs.toString();
    return apiRequest(`/api/v1/factory/assets${s ? `?${s}` : ''}`);
  },
  uploadFactoryBrandAsset: (formData: FormData) =>
    apiRequest('/api/v1/factory/assets', { method: 'POST', body: formData }),
  deleteFactoryBrandAsset: (assetId: string) =>
    apiRequest(`/api/v1/factory/assets/${encodeURIComponent(assetId)}`, { method: 'DELETE' }),
  listFactoryChannelDNA: () => apiRequest('/api/v1/factory/channel-dna'),
  saveFactoryChannelDNA: (channelKey: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/factory/channel-dna/${encodeURIComponent(channelKey)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  getFactorySmartTrends: (limit = 10, pregenerateTopN = 0) =>
    apiRequest(`/api/v1/factory/curator/smart-trends?limit=${limit}&pregenerate_top_n=${pregenerateTopN}`),
  updateFactoryCuratorConfig: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/factory/curator/config', { method: 'PUT', body: JSON.stringify(payload) }),
  getFactoryPerformanceMemory: (channelId?: string) =>
    apiRequest(`/api/v1/factory/memory${channelId ? `?channel_id=${encodeURIComponent(channelId)}` : ''}`),
  importFactoryMemoryCSV: (payload: { csv_text?: string; sample?: Record<string, unknown>; channel_id?: string; platform?: string }) =>
    apiRequest('/api/v1/factory/memory/import-csv', { method: 'POST', body: JSON.stringify(payload) }),
  mineFactoryComments: (payload: { comments_text: string; parent_title?: string; series_id?: string; use_llm?: boolean }) =>
    apiRequest('/api/v1/factory/comments/mine', { method: 'POST', body: JSON.stringify(payload) }),
  getFactoryNightState: () => apiRequest('/api/v1/factory/night-factory'),
  updateFactoryNightConfig: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/factory/night-factory', { method: 'PUT', body: JSON.stringify(payload) }),
  enqueueFactoryNightBatch: (payload: {
    topics: Array<Record<string, unknown> | string>;
    channel_id?: string;
    format_key?: string;
    visual_mode?: string;
    voice_engine?: string;
    duration_sec?: number;
    priority?: number;
  }) => apiRequest('/api/v1/factory/night-factory/enqueue', { method: 'POST', body: JSON.stringify(payload) }),
  runFactoryNightBatch: (payload: { dry_run?: boolean; max_items?: number }) =>
    apiRequest('/api/v1/factory/night-factory/run', { method: 'POST', body: JSON.stringify(payload) }),
  bundleMultiCut: (bundleId: string, payload?: { teaser_duration_sec?: number; include_teaser?: boolean; include_shorts_9x16?: boolean; include_landscape_16x9?: boolean }) =>
    apiRequest(`/api/v1/factory/bundles/${encodeURIComponent(bundleId)}/multi-cut`, {
      method: 'POST',
      body: JSON.stringify(payload || { teaser_duration_sec: 20, include_teaser: true, include_shorts_9x16: true, include_landscape_16x9: true }),
    }),
  bundleExportNLE: (bundleId: string, payload?: { target_nle?: string; fps?: number; include_sfx_stem?: boolean }) =>
    apiRequest(`/api/v1/factory/bundles/${encodeURIComponent(bundleId)}/export-nle`, {
      method: 'POST',
      body: JSON.stringify(payload || { target_nle: 'davinci_resolve', fps: 30, include_sfx_stem: true }),
    }),
  bundleThumbnailStudio: (bundleId: string, payload?: { headline?: string; kicker?: string; accent_hex?: string; versus_left?: string; versus_right?: string; metric_callout?: string }) =>
    apiRequest(`/api/v1/factory/bundles/${encodeURIComponent(bundleId)}/thumbnails/studio`, {
      method: 'POST',
      body: JSON.stringify(payload || {}),
    }),
  getFactorySafeZones: () => apiRequest('/api/v1/factory/safe-zones'),

  // Creator Station Pro endpoints
  proMonetizationScore: (payload: { topic_title: string; category?: string; format_key?: string; hybrid_visuals?: boolean; original_voice?: boolean; fact_checked?: boolean }) =>
    apiRequest('/api/v1/factory/pro/monetization-score', { method: 'POST', body: JSON.stringify(payload) }),
  proWeeklyPack: (payload: { niche: string; channel_id?: string; focus_theme?: string; use_llm?: boolean; auto_enqueue_night?: boolean }) =>
    apiRequest('/api/v1/factory/pro/weekly-pack', { method: 'POST', body: JSON.stringify(payload) }),
  proABBattle: (payload: { topic_title?: string; hooks: string[]; bundle_id?: string; use_vlm?: boolean }) =>
    apiRequest('/api/v1/factory/pro/ab-battle', { method: 'POST', body: JSON.stringify(payload) }),
  proRenderHybridVideo: (payload: {
    topic_title: string;
    format_key?: string;
    category?: string;
    source_summary?: string;
    selected_hook?: string;
    voice_engine?: string;
    voice_id?: string;
    subtitle_style?: string;
    channel_id?: string;
    enable_mascot?: boolean;
    enable_sfx?: boolean;
    use_llm?: boolean;
    target_duration_sec?: number;
  }) => apiRequest('/api/v1/factory/pro/render-hybrid-video', { method: 'POST', body: JSON.stringify(payload) }),

  // v5.0 Apple Studio & Hardware Telemetry / Cover / Mixer / B-Roll / Weekly Digest APIs
  getHardwareLive: () => apiRequest('/api/v1/system/hardware-live'),
  cleanupWorkCache: () => apiRequest('/api/v1/system/cleanup-work-cache', { method: 'POST' }),
  getBundleDownloadUrl: (bundleId: string) => `/api/v1/bundles/${encodeURIComponent(bundleId)}/download`,
  getBundlePlatformCopy: (bundleId: string) =>
    apiRequest(`/api/v1/bundles/${encodeURIComponent(bundleId)}/platform-copy`),
  selectBundleCover: (bundleId: string, coverIndex: number) =>
    apiRequest(`/api/v1/bundles/${encodeURIComponent(bundleId)}/select-cover`, {
      method: 'POST',
      body: JSON.stringify({ cover_index: coverIndex }),
    }),
  voiceMixPreview: (payload: {
    text: string;
    voice_id?: string;
    engine?: string;
    voice_profile_id?: string | null;
    emotion?: string;
    master_preset?: 'broadcast_doc' | 'intimate_story' | 'raw';
    target_lufs?: number;
    true_peak_dbtp?: number;
    speech_gain?: number;
    music_gain?: number;
    sfx_gain?: number;
    auto_ducking?: boolean;
  }) => apiRequest('/api/v1/voice/mix-preview', { method: 'POST', body: JSON.stringify(payload) }),
  getBRollConfig: () => apiRequest('/api/v1/media/broll/config'),
  saveBRollConfig: (payload: {
    local_broll_dir?: string;
    pexels_api_key?: string;
    pixabay_api_key?: string;
    prefer_stock_when_available?: boolean;
  }) => apiRequest('/api/v1/media/broll/config', { method: 'PUT', body: JSON.stringify(payload) }),
  searchBRoll: (payload: { query: string; orientation?: string; limit?: number }) =>
    apiRequest('/api/v1/media/broll/search', { method: 'POST', body: JSON.stringify(payload) }),
  previewStoryboardV5: (payload: {
    topic_title: string;
    hook_text?: string;
    visual_layer?: string;
    scenes?: Array<{ narration: string; visual_mode: string; duration_sec: number }>;
  }) => apiRequest('/api/v1/v5/storyboard/preview', { method: 'POST', body: JSON.stringify(payload) }),
  getWeeklyDigest: () => apiRequest('/api/v1/analytics/weekly-digest'),

  // v5.1 Single-Model Architecture: Real LLM AI Öner, SDXL-Turbo Scene Preview & 4-Slot Stack
  aiSuggest: (payload: {
    action: 'full_draft' | 'subtitle' | 'hooks' | 'script' | 'scenes' | 'cover_headline' | 'scene_rewrite';
    topic_title: string;
    subtitle?: string;
    source_summary?: string;
    selected_hook?: string;
    script_body?: string;
    category?: string;
    format_key?: string;
    target_duration_sec?: number;
    aspect_ratio?: '9:16' | '16:9';
    scene_count?: number;
    scene_narration?: string;
    scene_visual_prompt?: string;
    rewrite_mode?: 'yeniden_yaz' | 'daha_kisa' | 'daha_carpici' | 'daha_dramatik';
  }) =>
    apiRequest('/api/v1/ai/suggest', {
      method: 'POST',
      body: JSON.stringify(payload),
      signal: typeof AbortSignal !== 'undefined' && typeof (AbortSignal as any).timeout === 'function' ? (AbortSignal as any).timeout(150000) : undefined,
    }),
  generateAiSceneImage: (payload: { prompt: string; aspect_ratio?: '9:16' | '16:9' | '1:1'; steps?: number }) =>
    apiRequest('/api/v1/factory/visuals/generate-ai-image', {
      method: 'POST',
      body: JSON.stringify(payload),
      signal: typeof AbortSignal !== 'undefined' && typeof (AbortSignal as any).timeout === 'function' ? (AbortSignal as any).timeout(240000) : undefined,
    }),
  getSingleStackStatus: () => apiRequest('/api/v1/system/single-stack'),
  testSingleStackSlot: (slot: 'brain' | 'voice' | 'subtitle' | 'visual') =>
    apiRequest('/api/v1/system/single-stack/test', {
      method: 'POST',
      body: JSON.stringify({ slot }),
      signal: typeof AbortSignal !== 'undefined' && typeof (AbortSignal as any).timeout === 'function' ? (AbortSignal as any).timeout(240000) : undefined,
    }),

  // v6.0 Next-Gen Wan 2.2 AI Video Engine, Orchestrator, Model Manager & Character Bible
  getV6Studios: () => apiRequest('/api/v1/v6/studios'),
  getV6Profiles: (aspectRatio: string = '9:16') =>
    apiRequest(`/api/v1/v6/profiles?aspect_ratio=${encodeURIComponent(aspectRatio)}`),
  getV6Estimate: (durationSec: number, profile: string) =>
    apiRequest(`/api/v1/v6/estimate?duration_sec=${durationSec}&profile=${encodeURIComponent(profile)}`),
  getV6OrchestratorStatus: () => apiRequest('/api/v1/v6/orchestrator/status'),
  pauseV6Orchestrator: () => apiRequest('/api/v1/v6/orchestrator/pause', { method: 'POST' }),
  resumeV6Orchestrator: () => apiRequest('/api/v1/v6/orchestrator/resume', { method: 'POST' }),
  cancelV6Orchestrator: () => apiRequest('/api/v1/v6/orchestrator/cancel', { method: 'POST' }),
  releaseV6Orchestrator: () => apiRequest('/api/v1/v6/orchestrator/release', { method: 'POST' }),
  getV6Hardware: () => apiRequest('/api/v1/v6/hardware'),
  updateV6Guardrails: (payload: Record<string, number>) =>
    apiRequest('/api/v1/v6/hardware/guardrails', { method: 'PUT', body: JSON.stringify(payload) }),
  analyzeV6Models: () => apiRequest('/api/v1/v6/models/analyze'),
  setV6ModelStorage: (pathOrDrive: string) =>
    apiRequest('/api/v1/v6/models/storage', { method: 'POST', body: JSON.stringify({ path_or_drive: pathOrDrive }) }),
  downloadV6Models: (modelIds: string[], verifySha256: boolean = true) =>
    apiRequest('/api/v1/v6/models/download', { method: 'POST', body: JSON.stringify({ model_ids: modelIds, verify_sha256: verifySha256 }) }),
  getV6DownloadTasks: () => apiRequest('/api/v1/v6/models/downloads'),
  getV6Characters: () => apiRequest('/api/v1/v6/characters'),
  saveV6Character: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/v6/characters', { method: 'POST', body: JSON.stringify(payload) }),
  deleteV6Character: (charId: string) =>
    apiRequest(`/api/v1/v6/characters/${encodeURIComponent(charId)}`, { method: 'DELETE' }),
  createV6Production: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/v6/productions/create', { method: 'POST', body: JSON.stringify(payload) }),
  getV6Checkpoint: (projectId: string) =>
    apiRequest(`/api/v1/v6/productions/${encodeURIComponent(projectId)}/checkpoint`),

  // v7.0 Universal Multi-Provider Router, Hardware Setup Wizard, 4 Rooms, Voice Catalog, AI Editor, Surgical QC & Telegram Bot
  analyzeV7Hardware: () => apiRequest('/api/v1/v7/hardware/analyze'),
  getV7Providers: () => apiRequest('/api/v1/v7/providers'),
  rescanV7Providers: () => apiRequest('/api/v1/v7/providers/rescan', { method: 'POST' }),
  updateV7ScanDirs: (dirs: string[]) =>
    apiRequest('/api/v1/v7/providers/scan-dirs', { method: 'PUT', body: JSON.stringify({ dirs }) }),
  selectV7ProviderSlot: (payload: { slot: 'director' | 'video' | 'voice'; provider_id: string; model?: string; endpoint_override?: string }) =>
    apiRequest('/api/v1/v7/providers/slot', { method: 'PUT', body: JSON.stringify(payload) }),
  saveV7ProviderKey: (payload: { provider_id: string; api_key?: string; secret_key?: string; clear?: boolean }) =>
    apiRequest('/api/v1/v7/providers/key', { method: 'PUT', body: JSON.stringify(payload) }),
  testV7Provider: (providerId: string) =>
    apiRequest(`/api/v1/v7/providers/${encodeURIComponent(providerId)}/test`, { method: 'POST' }),
  updateV7CostGuard: (payload: {
    allow_paid_cloud?: boolean;
    max_cloud_auto_revisions?: number;
    job_budget_usd_cap?: number;
    session_budget_usd_cap?: number;
  }) => apiRequest('/api/v1/v7/cost-guard', { method: 'PUT', body: JSON.stringify(payload) }),
  resetV7SpendLedger: () => apiRequest('/api/v1/v7/cost-guard/reset-ledger', { method: 'POST' }),
  runV7SetupWizard: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/v7/setup-wizard/run', { method: 'POST', body: JSON.stringify(payload) }),
  getV7SetupTasks: () => apiRequest('/api/v1/v7/setup-wizard/tasks'),
  getV7SetupTask: (taskId: string) => apiRequest(`/api/v1/v7/setup-wizard/tasks/${encodeURIComponent(taskId)}`),
  completeV7Onboarding: (completed = true) =>
    apiRequest(`/api/v1/v7/setup-wizard/complete?completed=${completed}`, { method: 'POST' }),

  // v7.0 Phase 2: 4 Research & Script Rooms + ScriptDraft Vault
  listV7Drafts: (roomType?: string, subGenre?: string) => {
    const qs = new URLSearchParams();
    if (roomType && roomType !== 'ALL') qs.set('room_type', roomType);
    if (subGenre && subGenre !== 'ALL') qs.set('sub_genre', subGenre);
    const s = qs.toString();
    return apiRequest(`/api/v1/v7/drafts${s ? `?${s}` : ''}`);
  },
  getV7Draft: (draftId: string) => apiRequest(`/api/v1/v7/drafts/${encodeURIComponent(draftId)}`),
  saveV7Draft: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/v7/drafts', { method: 'POST', body: JSON.stringify(payload) }),
  updateV7Draft: (draftId: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/v7/drafts/${encodeURIComponent(draftId)}`, { method: 'PUT', body: JSON.stringify(payload) }),
  deleteV7Draft: (draftId: string) =>
    apiRequest(`/api/v1/v7/drafts/${encodeURIComponent(draftId)}`, { method: 'DELETE' }),
  generateV7TrendScript: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/v7/rooms/trend/generate-script', { method: 'POST', body: JSON.stringify(payload) }),
  listV7SeriesBibles: () => apiRequest('/api/v1/v7/rooms/series/bibles'),
  generateV7SeriesBible: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/v7/rooms/series/bibles/generate', { method: 'POST', body: JSON.stringify(payload) }),
  deleteV7SeriesBible: (seriesId: string) =>
    apiRequest(`/api/v1/v7/rooms/series/bibles/${encodeURIComponent(seriesId)}`, { method: 'DELETE' }),
  generateV7SeriesEpisode: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/v7/rooms/series/episodes/generate', { method: 'POST', body: JSON.stringify(payload) }),
  generateV7InteractiveEpisode: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/v7/rooms/interactive/generate', { method: 'POST', body: JSON.stringify(payload) }),
  recordV7InteractiveVotes: (draftId: string, votes: Record<string, number>) =>
    apiRequest(`/api/v1/v7/rooms/interactive/${encodeURIComponent(draftId)}/votes`, {
      method: 'POST',
      body: JSON.stringify({ votes }),
    }),
  continueV7InteractiveBranch: (draftId: string, payload: { winning_choice_key: string; duration_sec?: number; use_ai?: boolean }) =>
    apiRequest(`/api/v1/v7/rooms/interactive/${encodeURIComponent(draftId)}/continue`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getV7OtherGenresCatalog: () => apiRequest('/api/v1/v7/rooms/other-genres/catalog'),
  getV7CartoonPresets: () => apiRequest('/api/v1/v7/rooms/cartoon/presets'),
  generateV7CartoonScript: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/v7/rooms/cartoon/generate', { method: 'POST', body: JSON.stringify(payload) }),
  fetchV7FactSheet: (payload: { genre: string; topic: string; user_notes?: string; allow_live_network?: boolean }) =>
    apiRequest('/api/v1/v7/rooms/other-genres/fact-sheet', { method: 'POST', body: JSON.stringify(payload) }),
  generateV7OtherGenreScript: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/v7/rooms/other-genres/generate-script', { method: 'POST', body: JSON.stringify(payload) }),

  // v7.0 Phase 3: Slaytsız Production Studio + Previewable Voice Catalog
  createV7Production: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/v7/productions/create', { method: 'POST', body: JSON.stringify(payload) }),
  getV7VoiceCatalog: (includeCloudLive = true) =>
    apiRequest(`/api/v1/v7/voices/catalog?include_cloud_live=${includeCloudLive}`),
  setV7DefaultVoice: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/v7/voices/default', { method: 'PUT', body: JSON.stringify(payload) }),
  getV7VoicePreviewUrl: (voiceKey: string) => `/api/v1/v7/voices/preview/${encodeURIComponent(voiceKey)}`,

  // v7.0 Phase 4: AI Editor, Surgical QC & Telegram Bot
  getV7EditorPresets: () => apiRequest('/api/v1/v7/editor/presets'),
  surgicalReviseV7: (projectId: string, payload: Record<string, unknown>) =>
    apiRequest(`/api/v1/v7/productions/${encodeURIComponent(projectId)}/surgical-revise`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getV7TelegramStatus: () => apiRequest('/api/v1/v7/telegram/status'),
  updateV7TelegramConfig: (payload: Record<string, unknown>) =>
    apiRequest('/api/v1/v7/telegram/config', { method: 'PUT', body: JSON.stringify(payload) }),
  testV7Telegram: (sendPing = true) =>
    apiRequest(`/api/v1/v7/telegram/test?send_ping=${sendPing}`, { method: 'POST' }),
  startV7TelegramPolling: () => apiRequest('/api/v1/v7/telegram/polling/start', { method: 'POST' }),
  stopV7TelegramPolling: () => apiRequest('/api/v1/v7/telegram/polling/stop', { method: 'POST' }),
  sendBundleToV7Telegram: (bundleId: string) =>
    apiRequest(`/api/v1/v7/telegram/send-approval/${encodeURIComponent(bundleId)}`, { method: 'POST' }),
  approveV7Telegram: (approvalId: string) =>
    apiRequest(`/api/v1/v7/telegram/approvals/${encodeURIComponent(approvalId)}/approve`, { method: 'POST' }),
  rejectV7Telegram: (approvalId: string, payload: { feedback_text: string; category_hint?: string }) =>
    apiRequest(`/api/v1/v7/telegram/approvals/${encodeURIComponent(approvalId)}/reject`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
};
