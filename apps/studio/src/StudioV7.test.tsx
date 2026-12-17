// @vitest-environment jsdom
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent, cleanup } from '@testing-library/react';
import { App } from './App';
import { api } from './lib/api';
import * as apiMod from './lib/api';

describe('Viral Video Factory v7.0 — Universal 9-Item UI, Hardware Wizard, 4 Rooms, Slaytsız Studio, Voice Catalog, AI Editor & Telegram Bot', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    sessionStorage.clear();
    vi.spyOn(apiMod, 'ensureSession').mockResolvedValue(undefined);
    vi.spyOn(api, 'getHardwareLive').mockResolvedValue({
      gpu: { gpu_name: 'Universal GPU', temp_c: 52, vram_used_gb: 2.1, vram_total_gb: 12.0 },
      queue_paused: false,
      queued_count: 0,
      active_job: null,
    });
    vi.spyOn(api, 'getNotifications').mockResolvedValue({ unread_count: 0, items: [] });
    vi.spyOn(api, 'getAutomationOverview').mockResolvedValue({
      emergency_stops: { publish_stopped: true, automation_stopped: false, production_stopped: false },
      rules: [],
    });
    vi.spyOn(api, 'listBundles').mockResolvedValue({ bundles: [] });
    vi.spyOn(api, 'getTrendRadar').mockResolvedValue({ candidates: [], sources: [] });
    vi.spyOn(api, 'listV7Drafts').mockResolvedValue({ drafts: [] });
    vi.spyOn(api, 'listV7SeriesBibles').mockResolvedValue({ series: [] });
    vi.spyOn(api, 'getV7CartoonPresets').mockResolvedValue({
      presets: [
        { id: 'cartoon', label_tr: 'Klasik 2D Çizgi Film', studio: '2d_animation', style: 'cartoon' },
        { id: 'stylized_3d', label_tr: 'Stilize 3D Çizgi Film', studio: '3d_animation', style: 'stylized_3d' },
      ],
    });
    vi.spyOn(api, 'getV6Studios').mockResolvedValue({
      studios: {
        '2d_animation': { id: '2d_animation', name_tr: '2D Animation Studio', styles: [{ id: 'anime', name_tr: 'Anime' }] },
        '3d_animation': { id: '3d_animation', name_tr: '3D Animation Studio', styles: [{ id: 'cinematic_cgi', name_tr: 'Sinematik CGI' }] },
        realistic_video: { id: 'realistic_video', name_tr: 'Realistic Video Studio', styles: [{ id: 'photorealistic', name_tr: 'Fotogerçekçi Video' }] },
      },
    });
    vi.spyOn(api, 'getV6Characters').mockResolvedValue({ characters: [] });
    vi.spyOn(api, 'getV7VoiceCatalog').mockResolvedValue({
      voices: [
        { voice_key: 'local:tr_voxcpm2_belgesel_erkek', voice_id: 'tr_voxcpm2_belgesel_erkek', provider: 'voxcpm2_local', source: 'builtin_local', name: 'Kaan Belgesel', subtitle_tr: '48 kHz Yerel', preview_ready: true, preview_url: '/api/v1/v7/voices/preview/local:tr_voxcpm2_belgesel_erkek' },
        { voice_key: 'elevenlabs:el_1', voice_id: 'el_1', provider: 'elevenlabs', source: 'cloud_elevenlabs', name: 'Rachel Cloud', subtitle_tr: 'ElevenLabs', preview_ready: true, preview_url: '/api/v1/v7/voices/preview/elevenlabs:el_1' },
      ],
      selected_default: { voice_key: 'local:tr_voxcpm2_belgesel_erkek' },
      cloud_warnings: [],
    });
    vi.spyOn(api, 'getV7EditorPresets').mockResolvedValue({
      color_grades: [{ id: 'filmic_warm' }, { id: 'noir_contrast' }],
      pacing_profiles: [{ id: 'fast_viral', label_tr: 'Hızlı Viral Kurgu' }],
      sfx_catalog: [{ name: 'whoosh', label_tr: 'Geçiş Whoosh', duration_sec: 0.56, category: 'transition', description_tr: 'Swoosh' }],
    });
    vi.spyOn(api, 'getV7TelegramStatus').mockResolvedValue({
      enabled: false,
      auto_send_on_complete: true,
      has_token: false,
      allowed_chat_ids: [],
      polling_running: false,
      approvals: [],
    });
    vi.spyOn(api, 'getV7Providers').mockResolvedValue({
      onboarding_completed: true,
      slots: {
        director: { provider: 'ollama', model: 'qwen3:14b' },
        video: { provider: 'wan22_local', model: 'wan22_ti2v_5b_q5' },
        voice: { provider: 'voxcpm2_local', model: 'VoxCPM2-48kHz' },
      },
      providers: {
        ollama: { id: 'ollama', slot: 'director', name: 'Ollama (Qwen 3)', mode: 'local', default_model: 'qwen3:14b', models: ['qwen3:8b', 'qwen3:14b'], requires_api_key: false, has_key: true },
        openai: { id: 'openai', slot: 'director', name: 'OpenAI API', mode: 'cloud', default_model: 'gpt-4o-mini', models: ['gpt-4o-mini'], requires_api_key: true, has_key: false },
        wan22_local: { id: 'wan22_local', slot: 'video', name: 'Wan 2.2 TI2V 5B', mode: 'local', default_model: 'wan22_ti2v_5b_q5', models: ['wan22_ti2v_5b_q5'], requires_api_key: false, has_key: true },
        higgsfield: { id: 'higgsfield', slot: 'video', name: 'Higgsfield Video API', mode: 'cloud', default_model: 'dop-turbo', models: ['dop-turbo'], requires_api_key: true, supports_secret_key: true, has_key: false },
        voxcpm2_local: { id: 'voxcpm2_local', slot: 'voice', name: 'VoxCPM2 48 kHz', mode: 'local', default_model: 'VoxCPM2-48kHz', models: ['VoxCPM2-48kHz'], requires_api_key: false, has_key: true },
        elevenlabs: { id: 'elevenlabs', slot: 'voice', name: 'ElevenLabs API', mode: 'cloud', default_model: 'eleven_multilingual_v2', models: ['eleven_multilingual_v2'], requires_api_key: true, has_key: false },
      },
      cost_guard: { allow_paid_cloud: false, allow_silent_cloud_fallback: false, max_cloud_auto_revisions: 1, job_budget_usd_cap: 2, session_budget_usd_cap: 10 },
      spend_ledger: { session_spent_usd: 0, recent_count: 0 },
      consumer_web_vs_api_notice_tr: 'ChatGPT Plus, Claude Pro abonelikleri API kredisi içermez.',
    });
    vi.spyOn(api, 'analyzeV7Hardware').mockResolvedValue({
      hardware: { ram_total_gb: 32, cpu_cores_logical: 16, gpu: { available: true, name: 'NVIDIA RTX 4070', vram_total_mb: 12288 } },
      drives: [{ drive: 'E:', free_gb: 420, total_gb: 1000, media_type: 'SSD', suggested_ai_root: 'E:\\AI_Models', recommended: true }],
      local_engines: { ollama: { installed: true, running: true }, lemonade: { installed: false, running: false }, wan22: { installed: true, missing_required: [] }, voxcpm2: { installed: true } },
      recommendation: {
        tier_label_tr: 'Güçlü Yerel GPU (10–14 GB)',
        can_run_local_wan22: true,
        recommended_director: { provider: 'ollama', model: 'qwen3:14b', reason_tr: 'Qwen 3 14B ideal' },
        recommended_video: { provider: 'wan22_local', model: 'wan22_ti2v_5b_q5', reason_tr: 'Wan 2.2 Q5' },
        recommended_voice: { provider: 'voxcpm2_local', model: 'VoxCPM2-48kHz', reason_tr: 'VoxCPM2' },
      },
      consumer_web_vs_api_notice_tr: 'ChatGPT Plus, Claude Pro abonelikleri API kredisi içermez.',
    });
  });

  afterEach(() => cleanup());

  it('auto-opens First-Run Hardware & Auto-Setup Wizard when onboarding_completed is false', async () => {
    vi.spyOn(api, 'getV7Providers').mockResolvedValueOnce({
      onboarding_completed: false,
      slots: { director: { provider: 'ollama', model: 'qwen3:8b' }, video: { provider: 'wan22_local', model: 'wan22_ti2v_5b_q5' }, voice: { provider: 'voxcpm2_local', model: 'VoxCPM2-48kHz' } },
      providers: {},
      cost_guard: { allow_paid_cloud: false, allow_silent_cloud_fallback: false },
    });
    window.location.hash = '#/trendler';
    render(<App />);
    await waitFor(() => {
      expect(screen.getByTestId('v7-setup-wizard')).toBeTruthy();
      expect(screen.getByTestId('v7-setup-wizard').textContent).toContain('NVIDIA RTX 4070');
      expect(screen.getByTestId('v7-setup-wizard').textContent).toContain('ChatGPT Plus');
    });
  });

  it('navigates all 4 Research Rooms (Trend, Dizi, İnteraktif, Diğer Türler Spor/Magazin/Haber/Belgesel)', async () => {
    window.location.hash = '#/trendler';
    render(<App />);
    await waitFor(() => expect(screen.getByTestId('room-trend_research')).toBeTruthy());

    fireEvent.click(screen.getByTestId('nav-series'));
    await waitFor(() => expect(screen.getByTestId('room-series_studio')).toBeTruthy());

    fireEvent.click(screen.getByTestId('nav-interactive'));
    await waitFor(() => expect(screen.getByTestId('room-interactive_story')).toBeTruthy());

    fireEvent.click(screen.getByTestId('nav-other-genres'));
    await waitFor(() => {
      expect(screen.getByTestId('room-other_genres')).toBeTruthy();
      expect(screen.getByTestId('genre-tab-spor')).toBeTruthy();
      expect(screen.getByTestId('genre-tab-magazin')).toBeTruthy();
      expect(screen.getByTestId('genre-tab-haber')).toBeTruthy();
      expect(screen.getByTestId('genre-tab-belgesel')).toBeTruthy();
    });
  });

  it('opens AI Providers 3-Slot Router, Cost Guard & Telegram Approval Bot panel', async () => {
    window.location.hash = '#/ayarlar';
    render(<App />);
    await waitFor(() => {
      expect(screen.getByTestId('page-ai-settings-v7')).toBeTruthy();
      expect(screen.getByTestId('slot-card-director')).toBeTruthy();
      expect(screen.getByTestId('slot-card-video')).toBeTruthy();
      expect(screen.getByTestId('slot-card-voice')).toBeTruthy();
    });

    fireEvent.click(screen.getByTestId('settings-subtab-telegram'));
    await waitFor(() => {
      expect(screen.getByTestId('panel-telegram-bot-v7')).toBeTruthy();
      expect(screen.getByTestId('panel-telegram-bot-v7').textContent).toContain('Long Polling');
    });
  });

  it('opens Queue & AI Editor Surgical QC tab cleanly', async () => {
    vi.spyOn(api, 'getJobs').mockResolvedValue({ data: [], summary: { active_running: 0, queued: 0, max_gpu_workers: 1 } });
    vi.spyOn(api, 'getWorkerStatus').mockResolvedValue({ worker_running: true, queue_paused: false, max_concurrent_heavy: 1, fence_token: 1, free_disk_gb: 200 });
    window.location.hash = '#/kuyruk';
    render(<App />);
    await waitFor(() => expect(screen.getByTestId('tab-ai-editor-qc')).toBeTruthy());
    fireEvent.click(screen.getByTestId('tab-ai-editor-qc'));
    await waitFor(() => {
      expect(screen.getByTestId('panel-ai-editor-qc')).toBeTruthy();
      expect(screen.getByTestId('panel-ai-editor-qc').textContent).toContain('EDIT_ONLY');
      expect(screen.getByTestId('panel-ai-editor-qc').textContent).toContain('SINGLE_SCENE_REGEN');
    });
  });

  it('supports inline ScriptDraft editing in Research Rooms and saves via updateV7Draft', async () => {
    const sampleDraft = {
      id: 'draft_edit_1',
      room_type: 'trend_research',
      title: 'İlk Başlık',
      hook_3s: 'İlk kanca',
      target_duration_sec: 30,
      ai_provider_used: 'ollama:qwen3:14b',
      scenes: [{ scene_index: 0, duration_sec: 5, narration_segment: 'İlk metin', visual_action: 'orbit motion', sfx_cue: 'impact' }],
    };
    vi.spyOn(api, 'listV7Drafts').mockResolvedValue({ drafts: [sampleDraft] });
    const updSpy = vi.spyOn(api, 'updateV7Draft').mockResolvedValue({
      ok: true,
      draft: { ...sampleDraft, title: 'Güncellenmiş Başlık' },
    });

    window.location.hash = '#/trendler';
    render(<App />);
    await waitFor(() => expect(screen.getByTestId('btn-edit-draft')).toBeTruthy());
    fireEvent.click(screen.getByTestId('btn-edit-draft'));
    await waitFor(() => expect(screen.getByTestId('btn-save-draft-edit')).toBeTruthy());
    fireEvent.click(screen.getByTestId('btn-save-draft-edit'));
    await waitFor(() => {
      expect(updSpy).toHaveBeenCalledWith('draft_edit_1', expect.objectContaining({ title: 'İlk Başlık' }));
    });
  });

  it('opens Çizgi Film Stüdyosu with always-visible editable dialogues & character cast', async () => {
    const saveSpy = vi.spyOn(api, 'saveV7Draft').mockResolvedValue({
      ok: true,
      draft: { id: 'cartoon_draft_1', room_type: 'cartoon_studio', title: 'Yeni Çizgi Film Bölümü', scenes: [], characters: [] },
    });

    window.location.hash = '#/cizgi-film';
    render(<App />);
    await waitFor(() => expect(screen.getByTestId('room-cartoon_studio')).toBeTruthy());

    fireEvent.click(screen.getByTestId('btn-blank-cartoon'));
    await waitFor(() => {
      expect(screen.getByTestId('cartoon-dialogue-editor')).toBeTruthy();
      expect(screen.getByTestId('dialogue-text-0-0')).toBeTruthy();
    });

    fireEvent.change(screen.getByTestId('dialogue-text-0-0'), { target: { value: 'Elif: Yeni test repliği!' } });
    fireEvent.click(screen.getByTestId('btn-add-cartoon-char'));
    fireEvent.click(screen.getByTestId('btn-add-dialogue-0'));
    fireEvent.click(screen.getByTestId('btn-save-cartoon'));

    await waitFor(() => {
      expect(saveSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          room_type: 'cartoon_studio',
          scenes: expect.arrayContaining([
            expect.objectContaining({
              dialogues: expect.arrayContaining([
                expect.objectContaining({ text: 'Elif: Yeni test repliği!' }),
              ]),
            }),
          ]),
        }),
      );
    });
  });

  it('lists all installed large local AI models without VRAM hiding and allows 1-click slot pick', async () => {
    vi.spyOn(api, 'getV7Providers').mockResolvedValue({
      onboarding_completed: true,
      slots: {
        director: { provider: 'lemonade', model: 'Gemma-4-12B-it-GGUF' },
        video: { provider: 'wan22_local', model: 'wan22_ti2v_5b_q5' },
        voice: { provider: 'voxcpm2_local', model: 'VoxCPM2-48kHz' },
      },
      providers: {
        lemonade: {
          id: 'lemonade',
          slot: 'director',
          name: 'Lemonade Server',
          mode: 'local',
          default_model: 'Gemma-4-12B-it-GGUF',
          models: ['Gemma-4-12B-it-GGUF', 'Qwen4-35B-A3B-Uncensored-GGUF', 'UD-Q8_K_XL'],
          installed_models: ['Gemma-4-12B-it-GGUF', 'Qwen4-35B-A3B-Uncensored-GGUF', 'UD-Q8_K_XL'],
          model_details: [],
          requires_api_key: false,
          has_key: true,
        },
        wan22_local: { id: 'wan22_local', slot: 'video', name: 'Wan 2.2 TI2V 5B', mode: 'local', default_model: 'wan22_ti2v_5b_q5', models: ['wan22_ti2v_5b_q5'], requires_api_key: false, has_key: true },
        voxcpm2_local: { id: 'voxcpm2_local', slot: 'voice', name: 'VoxCPM2 48 kHz', mode: 'local', default_model: 'VoxCPM2-48kHz', models: ['VoxCPM2-48kHz'], requires_api_key: false, has_key: true },
      },
      installed_local_models: {
        vram_total_mb: 8192,
        models: [
          { id: 'Gemma-4-12B-it-GGUF', name: 'Gemma-4-12B-it-GGUF', provider_id: 'lemonade', provider_label: 'Lemonade Server', slot: 'director', size_gb: 6.8, hardware_fit: 'ideal', hardware_note_tr: 'VRAM (8 GB) içine sığar (6.8 GB)', selectable: true },
          { id: 'Qwen4-35B-A3B-Uncensored-GGUF', name: 'Qwen4-35B-A3B-Uncensored-GGUF', provider_id: 'lemonade', provider_label: 'Lemonade Server', slot: 'director', size_gb: 34.4, hardware_fit: 'heavy', hardware_note_tr: '34.4 GB — RAM offload ile çalışır', selectable: true },
          { id: 'UD-Q8_K_XL', name: 'UD-Q8_K_XL', provider_id: 'lemonade', provider_label: 'Lemonade Server', slot: 'director', size_gb: 58.0, hardware_fit: 'heavy', hardware_note_tr: '58.0 GB — Büyük model', selectable: true },
        ],
      },
      slot_warnings: [],
      cost_guard: { allow_paid_cloud: false, allow_silent_cloud_fallback: false, max_cloud_auto_revisions: 1, job_budget_usd_cap: 2, session_budget_usd_cap: 10 },
      spend_ledger: { session_spent_usd: 0, recent_count: 0 },
      consumer_web_vs_api_notice_tr: 'ChatGPT Plus, Claude Pro abonelikleri API kredisi içermez.',
    });
    const pickSpy = vi.spyOn(api, 'selectV7ProviderSlot').mockResolvedValue({ ok: true, config: { slots: {}, providers: {} } });

    window.location.hash = '#/ayarlar';
    render(<App />);
    await waitFor(() => {
      const panel = screen.getByTestId('installed-local-models-panel');
      expect(panel).toBeTruthy();
      expect(panel.textContent).toContain('Qwen4-35B-A3B-Uncensored-GGUF');
      expect(panel.textContent).toContain('UD-Q8_K_XL');
    });

    fireEvent.click(screen.getByTestId('btn-pick-installed-lemonade-Qwen4-35B-A3B-Uncensored-GGUF'));
    await waitFor(() => {
      expect(pickSpy).toHaveBeenCalledWith({
        slot: 'director',
        provider_id: 'lemonade',
        model: 'Qwen4-35B-A3B-Uncensored-GGUF',
      });
    });
  });
});
