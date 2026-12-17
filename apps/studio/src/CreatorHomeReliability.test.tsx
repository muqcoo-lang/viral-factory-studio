// @vitest-environment jsdom
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent, cleanup } from '@testing-library/react';
import { CreatorHomePage } from './pages/CreatorHomeAndTrends';
import { api } from './lib/api';

describe('Section 1 & P2 Regression: Honest Async State, Fail-Closed Lock & A11y KPI', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it('P1 #1: 503 outage must NOT show 0 bundles, must NOT show GPU Hazır, must NOT show green Harici Yayın Kapalı', async () => {
    const err503 = Object.assign(new Error('HTTP 503'), { status: 503, code: 'HTTP_503' });
    vi.spyOn(api, 'listBundles').mockRejectedValue(err503);
    vi.spyOn(api, 'getTrendRadar').mockRejectedValue(err503);
    vi.spyOn(api, 'getStorySeries').mockRejectedValue(err503);
    vi.spyOn(api, 'getAutomationOverview').mockRejectedValue(err503);
    vi.spyOn(api, 'getResources').mockRejectedValue(err503);

    render(
      <CreatorHomePage
        goTab={vi.fn()}
        sendTrendToCreate={vi.fn()}
        openBundleDrawer={vi.fn()}
        notify={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId('kpi-bundles-value').textContent).not.toBe('0');
    });
    expect(screen.getByTestId('kpi-bundles-value').textContent).toMatch(/Çevrimdışı|Doğrulanamadı/i);
    expect(screen.getByTestId('kpi-gpu-value').textContent).not.toMatch(/Hazır/i);
    expect(screen.getByTestId('kpi-lock-card').textContent).toMatch(/Bilinmiyor|Doğrulanamadı/i);
    expect(screen.getByTestId('kpi-lock-card').textContent).not.toMatch(/Harici Yayın Kapalı/i);
    expect(screen.getByTestId('kpi-trends-sub').textContent).not.toContain('8 açık RSS/API');
  });

  it('P1 #1: 503 after successful load preserves 5 bundles as STALE instead of wiping them to 0', async () => {
    const fiveBundles = Array.from({ length: 5 }, (_, i) => ({
      id: `b-${i}`,
      title: `Paket ${i + 1}`,
      content_type: 'SINGLE',
      duration_sec: 42,
      resolution: '1080x1920',
      selected_cover_url: '/cover.jpg',
      export_zip_url: '/zip.zip',
    }));
    const listSpy = vi.spyOn(api, 'listBundles').mockResolvedValueOnce({ bundles: fiveBundles });
    vi.spyOn(api, 'getTrendRadar').mockResolvedValue({
      candidates: [{ id: 'c1', title: 'Test', category: 'Bilim', opportunity_score: 80, summary: 'S', source_name: 'NASA', recommended_format: 'SINGLE' }],
      sources: [
        { source_key: 's1', display_name: 'NASA', status: 'live_ok', last_fetched_at: '2026-12-07T12:00:00Z' },
        { source_key: 's2', display_name: 'BBC', status: 'error', last_error: '503' },
      ],
    });
    vi.spyOn(api, 'getStorySeries').mockResolvedValue({ series: [] });
    vi.spyOn(api, 'getAutomationOverview').mockResolvedValue({
      emergency_stops: { publish_stopped: true, automation_stopped: false, production_stopped: false },
      rules: [],
    });
    vi.spyOn(api, 'getResources').mockResolvedValue({
      gpu: { available: false, vram_used_mb: null },
      app_disk_free_gb: 50,
    });

    render(
      <CreatorHomePage
        goTab={vi.fn()}
        sendTrendToCreate={vi.fn()}
        openBundleDrawer={vi.fn()}
        notify={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId('kpi-bundles-value').textContent).toBe('5');
    });
    // Real source ratio 1/2 instead of hardcoded 8
    expect(screen.getByTestId('kpi-trends-sub').textContent).toContain('1/2');
    // Unmeasured GPU shows Ölçülmedi, never Hazır
    expect(screen.getByTestId('kpi-gpu-value').textContent).toMatch(/Ölçülmedi/i);
    // P2 #5: Security KPI card must be a semantic <button>
    expect(screen.getByTestId('kpi-lock-card').tagName).toBe('BUTTON');

    // Now inject 503 on refresh: must KEEP 5 bundles and mark STALE
    listSpy.mockRejectedValueOnce(Object.assign(new Error('HTTP 503'), { status: 503, code: 'HTTP_503' }));
    fireEvent.click(screen.getByRole('button', { name: /Yenile/i }));
    await waitFor(() => {
      expect(screen.getByTestId('kpi-bundles-status').textContent).toMatch(/Eski Veri|Çevrimdışı/i);
    });
    expect(screen.getByTestId('kpi-bundles-value').textContent).toBe('5');
  });

  it('P1 #1: Slow out-of-order response must NOT overwrite newer response', async () => {
    let resolveSlow!: (v: any) => void;
    const slowPromise = new Promise((res) => {
      resolveSlow = res;
    });
    const listSpy = vi
      .spyOn(api, 'listBundles')
      .mockReturnValueOnce(slowPromise as any)
      .mockResolvedValueOnce({
        bundles: [{ id: 'new-1', title: 'Yeni Paket', content_type: 'SINGLE', duration_sec: 40, resolution: '1080x1920' }],
      });
    vi.spyOn(api, 'getTrendRadar').mockResolvedValue({ candidates: [], sources: [] });
    vi.spyOn(api, 'getStorySeries').mockResolvedValue({ series: [] });
    vi.spyOn(api, 'getAutomationOverview').mockResolvedValue({
      emergency_stops: { publish_stopped: true, automation_stopped: false, production_stopped: false },
      rules: [],
    });
    vi.spyOn(api, 'getResources').mockResolvedValue({ gpu: { available: false, vram_used_mb: null } });

    render(
      <CreatorHomePage
        goTab={vi.fn()}
        sendTrendToCreate={vi.fn()}
        openBundleDrawer={vi.fn()}
        notify={vi.fn()}
      />,
    );

    // Trigger newer refresh immediately while first request is still in-flight
    fireEvent.click(screen.getByRole('button', { name: /Yenile/i }));
    await waitFor(() => {
      expect(screen.getByTestId('kpi-bundles-value').textContent).toBe('1');
    });

    // Now resolve the older slow request with stale 0 bundles -> MUST BE IGNORED
    resolveSlow({ bundles: [] });
    await new Promise((r) => setTimeout(r, 40));
    expect(listSpy).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId('kpi-bundles-value').textContent).toBe('1');
  });
});
