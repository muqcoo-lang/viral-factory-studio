import { describe, expect, it } from 'vitest';
import { COPY, NAV_GROUPS } from './lib/i18n';

describe('Studio Navigation & Localization Contracts', () => {
  it('exposes all 18 studio screens (15 core + Story Studio, Storyboard Timeline & Turkish Voice Studio)', () => {
    const allIds = NAV_GROUPS.flatMap((g) => g.items.map((i) => i.id));
    expect(allIds).toHaveLength(18);
    expect(new Set(allIds).size).toBe(18);
    expect(allIds).toContain('overview');
    expect(allIds).toContain('story_studio');
    expect(allIds).toContain('story_timeline');
    expect(allIds).toContain('voice_studio');
    expect(allIds).toContain('studio');
    expect(allIds).toContain('automation');
    expect(allIds).toContain('trends');
    expect(allIds).toContain('queue');
    expect(allIds).toContain('agents');
    expect(allIds).toContain('library');
    expect(allIds).toContain('qc');
    expect(allIds).toContain('publish');
    expect(allIds).toContain('accounts');
    expect(allIds).toContain('analytics');
    expect(allIds).toContain('experiments');
    expect(allIds).toContain('channels');
    expect(allIds).toContain('models');
    expect(allIds).toContain('system');
  });

  it('includes explicit TR and EN heuristic disclaimers (never viral guarantees)', () => {
    expect(COPY.tr.viralDisclaimer).toMatch(/heuristic/i);
    expect(COPY.en.viralDisclaimer).toMatch(/not a probability/i);
  });
});
