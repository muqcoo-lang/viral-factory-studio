// @vitest-environment jsdom
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent, cleanup } from '@testing-library/react';
import { App } from './App';
import { api } from './lib/api';
import * as apiMod from './lib/api';

describe('Viral Factory AI Studio 5.0 — Apple HIG Shell, Telemetry, P0-1 Queue Flow & Companion Views', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(apiMod, 'ensureSession').mockResolvedValue(undefined);
    vi.spyOn(api, 'getAutomationOverview').mockResolvedValue({
      emergency_stops: { publish_stopped: true, automation_stopped: false, production_stopped: false, publish_lock_status: 'locked' },
      rules: [],
    });
    vi.spyOn(api, 'getHardwareLive').mockResolvedValue({
      gpu: { gpu_name: 'RTX 3060 Ti', temp_c: 58, vram_used_gb: 5.2, vram_total_gb: 8.0 },
      loaded_models: ['Gemma-4-12B-it-GGUF'],
      queue_paused: false,
      queued_count: 1,
      work_cache_mb: 12.4,
      active_job: {
        id: 'job-live-001',
        title: 'Güneş Tutulması',
        status: 'RUNNING',
        status_label_tr: 'Üretiliyor',
        current_stage: 'Görsel üretimi',
        progress_pct: 64,
      },
    });
    vi.spyOn(api, 'getWeeklyDigest').mockResolvedValue({
      ok: true,
      ready_videos_count: 2,
      avg_qc_score: 91,
      ideal_duration_sec: 43,
      top_video: { id: 'b-caine', title: 'Michael Caine: 60 Yıllık Sinema Ustalığı', qc_score: 93, duration_sec: 42 },
      insights: ['İlk 3 saniyede soru + somut rakam öne çıkıyor.'],
      recommended_next_topics: [],
    });
    vi.spyOn(api, 'getActiveJobCapsule').mockResolvedValue({
      has_active: true,
      queued_count: 1,
      active_job: {
        id: 'job-live-001',
        title: 'Güneş Tutulması',
        status: 'RUNNING',
        status_label_tr: 'Üretiliyor',
        current_stage: 'Görsel üretimi',
        progress_pct: 64,
      },
    });
    vi.spyOn(api, 'getNotifications').mockResolvedValue({ unread_count: 2, items: [] });
    vi.spyOn(api, 'listBundles').mockResolvedValue({
      bundles: [
        {
          id: 'b-caine',
          title: 'Michael Caine: 60 Yıllık Sinema Ustalığı',
          content_type: 'SINGLE',
          category: 'sinema',
          duration_sec: 42,
          version: 1,
          version_count: 1,
          selected_cover_url: '/c1.jpg',
          video_url: '/v1.mp4',
        },
        {
          id: 'b-eclipse',
          title: 'Güneş Tutulması: 5 Derecelik Yörünge Sırrı',
          content_type: 'SINGLE',
          category: 'uzay',
          duration_sec: 41,
          version: 1,
          version_count: 1,
          selected_cover_url: '/c2.jpg',
          video_url: '/v2.mp4',
        },
      ],
      project_groups: [
        {
          id: 'b-caine',
          title: 'Michael Caine: 60 Yıllık Sinema Ustalığı',
          content_type: 'SINGLE',
          category: 'sinema',
          duration_sec: 42,
          version: 1,
          version_count: 1,
          selected_cover_url: '/c1.jpg',
          video_url: '/v1.mp4',
        },
        {
          id: 'b-eclipse',
          title: 'Güneş Tutulması: 5 Derecelik Yörünge Sırrı',
          content_type: 'SINGLE',
          category: 'uzay',
          duration_sec: 41,
          version: 1,
          version_count: 1,
          selected_cover_url: '/c2.jpg',
          video_url: '/v2.mp4',
        },
      ],
    });
    vi.spyOn(api, 'getJobs').mockResolvedValue({
      data: [
        {
          id: 'job-live-001',
          title: 'Güneş Tutulması',
          status: 'RUNNING',
          status_label_tr: 'Üretiliyor',
          current_stage: 'Görsel üretimi',
          progress_pct: 64,
          priority: 50,
          stage_steps: [
            { key: 'topic_analysis', label: 'Konu analizi', state: 'completed', state_label_tr: 'Tamamlandı' },
            { key: 'visual_production', label: 'Görsel üretimi', state: 'active', state_label_tr: 'Devam ediyor' },
          ],
        },
      ],
      summary: { active_running: 1, queued: 0, max_gpu_workers: 1 },
    });
    vi.spyOn(api, 'getJobDetail').mockResolvedValue({
      id: 'job-live-001',
      title: 'Güneş Tutulması',
      status: 'RUNNING',
      status_label_tr: 'Üretiliyor',
      current_stage: 'Görsel üretimi',
      progress_pct: 64,
      priority: 50,
      has_playable_video: false,
      missing_output_reason: 'Çıktı henüz hazır değil (Üretiliyor).',
      stage_steps: [
        { key: 'topic_analysis', label: 'Konu analizi', state: 'completed', state_label_tr: 'Tamamlandı' },
        { key: 'visual_production', label: 'Görsel üretimi', state: 'active', state_label_tr: 'Devam ediyor' },
      ],
      logs: [{ id: 1, stage: 'Görsel üretimi', message: 'Sahne 2 render ediliyor' }],
    });
    vi.spyOn(api, 'getV7Providers').mockResolvedValue({
      onboarding_completed: true,
      slots: {
        director: { provider: 'ollama', model: 'qwen3:8b' },
        video: { provider: 'wan22_local', model: 'wan22_ti2v_5b_q5' },
        voice: { provider: 'voxcpm2_local', model: 'VoxCPM2-48kHz' },
      },
      providers: {},
      cost_guard: { allow_paid_cloud: false, allow_silent_cloud_fallback: false, max_cloud_auto_revisions: 1, job_budget_usd_cap: 2, session_budget_usd_cap: 10 },
    });
    vi.spyOn(api, 'listV7Drafts').mockResolvedValue({ drafts: [] });
    vi.spyOn(api, 'getV7VoiceCatalog').mockResolvedValue({ voices: [], selected_default: null, cloud_warnings: [] });
    vi.spyOn(api, 'getV6Studios').mockResolvedValue({ studios: { '2d_animation': { styles: [] }, '3d_animation': { styles: [] }, realistic_video: { styles: [] } } });
    vi.spyOn(api, 'getV6Characters').mockResolvedValue({ characters: [] });
    vi.spyOn(api, 'getV7EditorPresets').mockResolvedValue({ color_grades: [], pacing_profiles: [], sfx_catalog: [] });
    vi.spyOn(api, 'getStorySeries').mockResolvedValue({ data: [] });
  });

  afterEach(() => {
    cleanup();
  });

  it('renders Apple v7.1 simplified 10-item sidebar, live GPU/Render card & Queue view', async () => {
    vi.spyOn(api, 'getWorkerStatus').mockResolvedValue({
      worker_running: true,
      queue_paused: false,
      max_concurrent_heavy: 1,
      fence_token: 3,
      free_disk_gb: 185.0,
    });
    window.location.hash = '#/trendler';
    render(<App />);
    const sidebarItems = screen.getByTestId('left-sidebar').querySelectorAll('.ap5-nav-item');
    expect(sidebarItems).toHaveLength(10);
    expect(screen.getByTestId('nav-discover').textContent).toContain('Trend Araştırma');
    expect(screen.getByTestId('nav-series').textContent).toContain('Dizi Stüdyosu');
    expect(screen.getByTestId('nav-cartoon').textContent).toContain('Çizgi Film Stüdyosu');
    expect(screen.getByTestId('nav-interactive').textContent).toContain('İnteraktif Hikâye');
    expect(screen.getByTestId('nav-other-genres').textContent).toContain('Diğer Türler');
    expect(screen.getByTestId('nav-production').textContent).toContain('Üretim Stüdyosu');
    expect(screen.getByTestId('nav-voice').textContent).toContain('Ses Kataloğu');
    expect(screen.getByTestId('nav-queue').textContent).toContain('Kuyruk & AI Editör');
    expect(screen.getByTestId('nav-projects').textContent).toContain('Kütüphane & Yayın');
    expect(screen.getByTestId('nav-settings').textContent).toContain('AI Motorları & Ayarlar');

    await waitFor(() => {
      expect(screen.getByTestId('sidebar-render-card').textContent).toContain('Güneş Tutulması');
      expect(screen.getByTestId('sidebar-render-card').textContent).toContain('RTX 3060 Ti');
      expect(screen.getByTestId('bottom-lock-pill').getAttribute('aria-label')).toContain('Yayın kilitli');
    });

    // Clicking Sidebar Live Render Card opens real single-slot Queue Manager view
    fireEvent.click(screen.getByTestId('sidebar-render-card'));
    await waitFor(() => {
      expect(screen.getByTestId('page-queue')).toBeTruthy();
      expect(screen.getByTestId('worker-health-label').textContent).toContain('Üretim İşçisi Çalışıyor');
    });
  });

  it('U01 & U02: New Video Wizard defaults to Manual mode, protects locked fields, and draft save NEVER starts render', async () => {
    vi.spyOn(api, 'getChannels').mockResolvedValue({ data: [] });
    vi.spyOn(api, 'listVoiceClones').mockResolvedValue({ clones: [] });
    vi.spyOn(api, 'listDrafts').mockResolvedValue({ drafts: [] });
    vi.spyOn(api, 'getProductionDefaults').mockResolvedValue({ defaults: {} });
    const createDraftSpy = vi.spyOn(api, 'createDraft').mockResolvedValue({ ok: true, id: 'draft-1', production_started: false });
    const produceSpy = vi.spyOn(api, 'produceSingleVideo').mockResolvedValue({ accepted: true, job_id: 'should-not-call' });

    window.location.hash = '#/yeni-video';
    render(<App />);
    await waitFor(() => {
      expect(screen.getByTestId('page-new-video')).toBeTruthy();
    });
    expect(screen.getByTestId('mode-manual').getAttribute('aria-checked')).toBe('true');

    // Enter topic on Step 0 (3-Step Studio), lock it, and save draft
    const titleInput = screen.getByTestId('wiz-topic-title') as HTMLInputElement;
    fireEvent.change(titleInput, { target: { value: 'Kara Delik Zaman Bükülmesi' } });
    fireEvent.click(screen.getByTestId('lock-topic_title'));
    expect(titleInput.disabled).toBe(true);

    fireEvent.click(screen.getByTestId('btn-save-draft-top'));
    await waitFor(() => {
      expect(createDraftSpy).toHaveBeenCalledTimes(1);
    });
    expect(produceSpy).not.toHaveBeenCalled();
  });

  it('P0-1 & v7.0: Trend Research Room generates a ScriptDraft and transfers cleanly to Slaytsız 2D/3D/Realistic Production Studio without auto-rendering', async () => {
    window.location.hash = '#/trendler';
    vi.spyOn(api, 'getTrendRadar').mockResolvedValue({
      candidates: [{ id: 'cand-1', title: 'Güneş Tutulması', summary: 'Ay yörüngesi 5.1 derece eğiktir.', source_url: 'https://nasa.gov' }],
      sources: [{ source_key: 'nasa', status: 'live_ok' }],
      evergreen_ideas: [],
    });
    vi.spyOn(api, 'generateV7TrendScript').mockResolvedValue({
      ai_provider_used: 'ollama:qwen3:14b',
      draft: {
        id: 'draft_trend_1',
        room_type: 'trend_research',
        title: 'Güneş Tutulması Sırrı',
        hook_3s: 'Ay neden her ay Güneşi örtmez?',
        target_duration_sec: 35,
        recommended_studio: 'realistic_video',
        recommended_style: 'documentary',
        ai_provider_used: 'ollama:qwen3:14b',
        scenes: [{ scene_index: 0, duration_sec: 5, narration_segment: 'Test anlatım', visual_action: 'orbit motion', sfx_cue: 'impact' }],
      },
    });
    const prodSpy = vi.spyOn(api, 'createV7Production').mockResolvedValue({ ok: true, job_id: 'should-not-auto-run' });

    render(<App />);
    await waitFor(() => expect(screen.getByTestId('room-trend_research')).toBeTruthy());
    fireEvent.change(screen.getByTestId('trend-topic-input'), { target: { value: 'Güneş Tutulması' } });
    fireEvent.click(screen.getByTestId('btn-generate-trend-script'));

    await waitFor(() => expect(screen.getByTestId('btn-transfer-to-production')).toBeTruthy());
    fireEvent.click(screen.getByTestId('btn-transfer-to-production'));

    await waitFor(() => {
      expect(prodSpy).not.toHaveBeenCalled();
      expect(screen.getByTestId('page-production-v7')).toBeTruthy();
      expect(screen.getByTestId('studio-mode-2d_animation')).toBeTruthy();
      expect(screen.getByTestId('studio-mode-3d_animation')).toBeTruthy();
      expect(screen.getByTestId('studio-mode-realistic_video')).toBeTruthy();
      expect(document.body.textContent || '').not.toContain('AI Sinematik 2.5D');
    });
  });

  it('renders clean VoxCPM2-only Voice Studio with Mix & Master and Voice Design sections', async () => {
    vi.spyOn(api, 'getVoiceHealth').mockResolvedValue({
      status: 'healthy',
      active_ui_engines: ['voxcpm2'],
      engines: {
        voxcpm2: { name: 'VoxCPM2 48kHz', installed: true, loaded_in_memory: false },
      },
    });
    vi.spyOn(api, 'listVoiceClones').mockResolvedValue({ profiles: [] });

    window.location.hash = '#/ses';
    render(<App />);
    await waitFor(() => {
      expect(screen.getByTestId('voice-studio-voxcpm2')).toBeTruthy();
      expect(screen.getByTestId('voice-section-mix-master')).toBeTruthy();
      expect(screen.getByTestId('voice-section-voice-design')).toBeTruthy();
    });

    const text = document.body.textContent || '';
    expect(text).toContain('Mix & Master');
    expect(text).toContain('VoxCPM2 Ses Tasarlama');
    for (const forbidden of ['Ahenk', 'Edge-TTS', 'Chatterbox', 'MOSS', 'Telaffuz Sözlüğü', 'Sesimi Klonla', 'Kör A/B/C']) {
      expect(text).not.toContain(forbidden);
    }
  });
});
