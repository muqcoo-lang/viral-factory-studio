import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  Clapperboard,
  Eye,
  EyeOff,
  Film,
  GitBranch,
  Layers,
  Mic,
  Play,
  RefreshCw,
  Save,
  ShieldCheck,
  Sparkles,
  Trash2,
  Users,
  Vote,
  Volume2,
} from 'lucide-react';
import { api } from '../lib/api';
import { COPY, Lang, ScreenId } from '../lib/i18n';
import { VoxCPM2VoiceStudio } from './VoxCPM2VoiceStudio';

interface StoryPageProps {
  lang: Lang;
  selectedEpisodeId?: string;
  onSelectEpisode?: (episodeId: string) => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
  navigate: (screen: ScreenId, productionId?: string) => void;
}

const EMOTION_OPTIONS = [
  { id: 'merak', label: 'Merak' },
  { id: 'gizem', label: 'Gizem' },
  { id: 'saskinlik', label: 'Şaşkınlık' },
  { id: 'gerilim', label: 'Gerilim' },
  { id: 'heyecanli', label: 'Heyecanlı' },
  { id: 'hayranlik', label: 'Hayranlık' },
  { id: 'sicak_samimi', label: 'Sıcak & Samimi' },
  { id: 'kararli', label: 'Kararlı' },
  { id: 'dogal_anlatici', label: 'Doğal Anlatıcı' },
  { id: 'uzgunluk', label: 'Hüzün' },
  { id: 'mizah', label: 'Mizah' },
];

const CAMERA_OPTIONS = [
  'dolly_zoom',
  'dolly_in',
  'orbit_pan',
  'crane_up',
  'ken_burns_parallax',
  'slow_push_in',
  'macro_pan_right',
  'handheld_subtle',
  'snap_zoom_in',
  'dolly_arc_left',
  'tracking_forward',
  'slow_tilt_down',
  'whip_settle_push',
  'subtle_shake',
  'dolly_pull_back',
  'steady_subtle_drift',
];

export const StoryStudioPage: React.FC<StoryPageProps> = ({
  selectedEpisodeId,
  onSelectEpisode,
  notify,
  navigate,
}) => {
  const [seriesList, setSeriesList] = useState<any[]>([]);
  const [activeSeriesIdx, setActiveSeriesIdx] = useState(0);
  const [activeEpId, setActiveEpId] = useState<string>(selectedEpisodeId || '');
  const [episode, setEpisode] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  // AI Story Generator state
  const [aiTopic, setAiTopic] = useState('');
  const [aiGenre, setAiGenre] = useState('mystery_thriller');
  const [aiDur, setAiDur] = useState(35);

  // Voting form state
  const [voterId, setVoterId] = useState('izleyici_01');
  const [voteComment, setVoteComment] = useState('A — verici odasına gir!');
  const [isSimVote, setIsSimVote] = useState(true);
  const [closeUseSim, setCloseUseSim] = useState(true);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  const loadSeries = async (keepEpId?: string, keepSeriesId?: string) => {
    try {
      const r = await api.getStorySeries();
      const list = r.data || [];
      setSeriesList(list);
      let sIdx = activeSeriesIdx;
      if (keepSeriesId) {
        const found = list.findIndex((s: any) => s.id === keepSeriesId);
        if (found >= 0) sIdx = found;
      } else if (keepEpId) {
        const found = list.findIndex((s: any) => (s.episodes || []).some((e: any) => e.id === keepEpId));
        if (found >= 0) sIdx = found;
      }
      if (sIdx < 0 || sIdx >= list.length) sIdx = 0;
      setActiveSeriesIdx(sIdx);
      const ser = list[sIdx] || list[0];
      if (ser && ser.episodes?.length) {
        const targetId = keepEpId || activeEpId || selectedEpisodeId || ser.episodes[0].id;
        setActiveEpId(targetId);
        onSelectEpisode?.(targetId);
        const epDetail = await api.getStoryEpisode(targetId);
        setEpisode(epDetail);
      }
    } catch (e: any) {
      notify(e.message, 'error');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadSeries(selectedEpisodeId);
  }, []);

  const selectSeries = async (idx: number) => {
    setActiveSeriesIdx(idx);
    const ser = seriesList[idx];
    if (ser?.episodes?.length) {
      await selectEpisode(ser.episodes[0].id);
    }
  };

  const handleCreateAiSeries = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!aiTopic.trim()) return;
    setBusyAction('generate_series');
    try {
      const res = await api.generateStorySeries({
        topic_or_premise: aiTopic.trim(),
        genre: aiGenre,
        language: 'tr-TR',
        target_duration_sec: aiDur,
        character_count: 2,
      });
      setAiTopic('');
      notify(
        `${res.series_title} oluşturuldu (${res.shot_count} hızlı AI sahnesi · ${res.generation_mode === 'llm' ? 'Gemma-4-12B' : 'Şablon'}).`,
        'ok',
      );
      await loadSeries(res.episode_id, res.series_id);
    } catch (err: any) {
      notify(err?.message || 'Hikâye serisi oluşturulamadı', 'error');
    } finally {
      setBusyAction(null);
    }
  };

  const handleGenerateNextEpisode = async () => {
    const ser = seriesList[activeSeriesIdx] || seriesList[0];
    if (!ser) return;
    setBusyAction('generate_next');
    try {
      const res = await api.generateNextEpisode(ser.id, {
        winning_branch: episode?.winning_branch === 'B' ? 'B' : 'A',
        target_duration_sec: aiDur,
      });
      notify(`${res.title} (${res.shot_count} AI sahnesi) oluşturuldu.`, 'ok');
      await loadSeries(res.episode_id, ser.id);
    } catch (err: any) {
      notify(err?.message || 'Sonraki bölüm üretilemedi', 'error');
    } finally {
      setBusyAction(null);
    }
  };

  const selectEpisode = async (epId: string) => {
    setActiveEpId(epId);
    onSelectEpisode?.(epId);
    try {
      const epDetail = await api.getStoryEpisode(epId);
      setEpisode(epDetail);
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  const handleOpenVoting = async () => {
    if (!episode) return;
    setBusyAction('open_vote');
    try {
      await api.openStoryVoting(episode.id, 24);
      notify('Bölüm oylaması 24 saatlik pencere ile açıldı.', 'ok');
      await selectEpisode(episode.id);
    } catch (e: any) {
      notify(e.message, 'error');
    } finally {
      setBusyAction(null);
    }
  };

  const handleSubmitVote = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!episode) return;
    setBusyAction('submit_vote');
    try {
      const res = await api.submitStoryVote(episode.id, {
        platform: isSimVote ? 'simulation' : 'manual',
        voter_external_id: voterId.trim(),
        raw_comment: voteComment.trim(),
        is_simulation: isSimVote,
      });
      if (res.is_valid) {
        notify(
          `${isSimVote ? '[SİMÜLASYON] ' : ''}Geçerli oy kaydedildi: Seçenek ${res.parsed_choice}`,
          'ok',
        );
      } else {
        notify(`Oy reddedildi (${res.rejection_reason || 'belirsiz'})`, 'info');
      }
      await selectEpisode(episode.id);
    } catch (err: any) {
      notify(err.message, 'error');
    } finally {
      setBusyAction(null);
    }
  };

  const handleCloseVoting = async () => {
    if (!episode) return;
    setBusyAction('close_vote');
    try {
      const res = await api.closeStoryVoting(episode.id, { include_simulation: closeUseSim });
      notify(
        `Dal ${res.winning_branch} kilitlendi -> ${res.next_episode_title} (${res.created ? 'yeni oluşturuldu' : 'mevcut dal korundu'})`,
        'ok',
      );
      await loadSeries(res.next_episode_id);
    } catch (e: any) {
      notify(e.message, 'error');
    } finally {
      setBusyAction(null);
    }
  };

  if (loading) {
    return <div className="panel">Hikâye evreni ve bölümler yükleniyor...</div>;
  }

  const series = seriesList[activeSeriesIdx] || seriesList[0];
  if (!series) {
    return <div className="panel">Henüz kayıtlı hikâye serisi bulunamadı.</div>;
  }

  const liveTally = episode?.votes_live || { valid_total: 0, valid_a: 0, valid_b: 0 };
  const simTally = episode?.votes_with_simulation || { valid_total: 0, valid_a: 0, valid_b: 0 };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Hikâye Stüdyosu — {series.title}</h1>
          <p className="page-subtitle">
            Çok-bölümlü karakter hikâye evreni, süreklilik (continuity) hafızası, A/B dallanma planı ve dürüst izleyici oylama yönetimi.
          </p>
        </div>
        <div className="row">
          <button
            type="button"
            className="btn"
            disabled={busyAction !== null}
            onClick={handleGenerateNextEpisode}
          >
            <Sparkles size={14} /> {busyAction === 'generate_next' ? 'Bölüm Yazılıyor...' : '+ Sonraki Bölümü AI ile Yaz'}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              if (episode?.id) onSelectEpisode?.(episode.id);
              navigate('story_timeline');
            }}
          >
            <Clapperboard size={15} /> Storyboard &amp; Render
          </button>
          <button type="button" className="btn" onClick={() => navigate('voice_studio')}>
            <Mic size={15} /> Ses Stüdyosu
          </button>
          <button type="button" className="btn btn-ghost" onClick={() => loadSeries(episode?.id)} aria-label="Yenile">
            <RefreshCw size={15} />
          </button>
        </div>
      </div>

      {/* AI Story Series Creator Card */}
      <form className="panel stack-sm" onSubmit={handleCreateAiSeries} data-testid="ai-story-creator">
        <div className="row-between">
          <div className="row">
            <Sparkles size={16} color="var(--accent)" />
            <h2 className="panel-title">Yeni Yapay Zekâ Hikâye Serisi Oluştur (Gemma-4-12B · 8 Hızlı AI Sahne)</h2>
          </div>
          {seriesList.length > 1 && (
            <div className="row" style={{ flexWrap: 'wrap', gap: 6 }}>
              {seriesList.map((s: any, idx: number) => (
                <button
                  key={s.id}
                  type="button"
                  className={`btn btn-sm ${idx === activeSeriesIdx ? 'btn-primary' : ''}`}
                  onClick={() => void selectSeries(idx)}
                >
                  {s.title}
                </button>
              ))}
            </div>
          )}
        </div>
        <div className="grid-3" style={{ gap: 10 }}>
          <div className="field" style={{ gridColumn: 'span 2' }}>
            <label htmlFor="ai-story-topic">Hikâye Fikri / Premisi</label>
            <input
              id="ai-story-topic"
              className="input"
              placeholder="Örn: Boğaz'ın altındaki terk edilmiş metro tünelinde her gece 03:17'de çalışan gizemli radyo"
              value={aiTopic}
              onChange={(e) => setAiTopic(e.target.value)}
            />
          </div>
          <div className="row" style={{ alignItems: 'flex-end', gap: 8 }}>
            <div className="field" style={{ flex: 1 }}>
              <label htmlFor="ai-story-genre">Tür</label>
              <select id="ai-story-genre" className="select" value={aiGenre} onChange={(e) => setAiGenre(e.target.value)}>
                <option value="mystery_thriller">Gizem &amp; Gerilim</option>
                <option value="sci_fi">Bilim Kurgu</option>
                <option value="documentary">Belgesel Dizi</option>
                <option value="crime_drama">Suç &amp; Dedektif</option>
                <option value="history_mystery">Tarihî Gizem</option>
              </select>
            </div>
            <button type="submit" className="btn btn-primary" disabled={busyAction !== null || aiTopic.trim().length < 4}>
              <Sparkles size={14} /> {busyAction === 'generate_series' ? 'Yazılıyor...' : 'Seri ve 1. Bölümü Üret'}
            </button>
          </div>
        </div>
      </form>

      {/* Series Premise & Episode Selector Strip */}
      <div className="panel stack-sm">
        <div className="row-between">
          <div className="row">
            <BookOpen size={16} color="var(--accent)" />
            <h2 className="panel-title">Seri İncili (Series Bible)</h2>
            <span className="badge badge-info">{series.language}</span>
            <span className="badge badge-neutral">{series.genre}</span>
          </div>
          <div className="row">
            {(series.episodes || []).map((ep: any) => (
              <button
                key={ep.id}
                type="button"
                className={`btn btn-sm ${episode?.id === ep.id ? 'btn-primary' : ''}`}
                onClick={() => selectEpisode(ep.id)}
              >
                Bölüm {ep.episode_number} ({ep.branch_key})
              </button>
            ))}
          </div>
        </div>
        <p style={{ margin: 0, color: 'var(--text-secondary)' }}>{series.premise}</p>

        <div className="grid-3" style={{ marginTop: 8 }}>
          <div style={{ padding: 12, borderRadius: 8, background: 'var(--bg-elevated)', border: '1px solid var(--border-subtle)' }}>
            <div className="metric-label">Evren Kuralları</div>
            <ul style={{ margin: '6px 0 0', paddingLeft: 16, fontSize: 12.5, color: 'var(--text-secondary)' }}>
              {(series.world_rules || []).map((r: string, i: number) => (
                <li key={i} style={{ marginBottom: 4 }}>{r}</li>
              ))}
            </ul>
          </div>
          <div style={{ padding: 12, borderRadius: 8, background: 'var(--bg-elevated)', border: '1px solid var(--border-subtle)' }}>
            <div className="metric-label">Açığa Çıkan Gerçekler</div>
            <ul style={{ margin: '6px 0 0', paddingLeft: 16, fontSize: 12.5, color: 'var(--text-secondary)' }}>
              {(series.revealed_facts || []).map((r: string, i: number) => (
                <li key={i} style={{ marginBottom: 4 }}>{r}</li>
              ))}
            </ul>
          </div>
          <div style={{ padding: 12, borderRadius: 8, background: 'var(--bg-elevated)', border: '1px solid var(--border-subtle)' }}>
            <div className="metric-label">Çözülmemiş Gizemler &amp; Envanter</div>
            <ul style={{ margin: '6px 0 0', paddingLeft: 16, fontSize: 12.5, color: 'var(--text-secondary)' }}>
              {(series.unresolved_questions || []).map((r: string, i: number) => (
                <li key={i} style={{ marginBottom: 4 }}>{r}</li>
              ))}
            </ul>
            <div className="row" style={{ flexWrap: 'wrap', gap: 4, marginTop: 8 }}>
              {(series.inventory || []).map((item: string, i: number) => (
                <span key={i} className="badge badge-neutral" style={{ fontSize: 11 }}>{item}</span>
              ))}
            </div>
          </div>
        </div>
      </div>

      {/* Characters Bible */}
      <div className="panel stack-sm">
        <div className="row">
          <Users size={16} color="var(--accent)" />
          <h2 className="panel-title">Karakter Kartları ve Kilitli Ses Kimlikleri</h2>
        </div>
        <div className="grid-3">
          {(series.characters || []).map((ch: any) => (
            <div
              key={ch.id}
              style={{
                padding: 14,
                borderRadius: 10,
                background: 'var(--bg-elevated)',
                border: '1px solid var(--border-subtle)',
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
              }}
            >
              <div className="row-between">
                <strong>{ch.name}</strong>
                <span className="badge badge-info">{ch.role}</span>
              </div>
              <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                Ses: {ch.voice_id} · Motor: {ch.voice_engine} · Seed: {ch.voice_seed}
              </div>
              {ch.appearance?.jacket_color_hex && (
                <div className="row" style={{ gap: 6, fontSize: 12 }}>
                  <span
                    style={{
                      width: 14,
                      height: 14,
                      borderRadius: 4,
                      background: ch.appearance.jacket_color_hex,
                      border: '1px solid var(--border-strong)',
                    }}
                  />
                  <span
                    style={{
                      width: 14,
                      height: 14,
                      borderRadius: 4,
                      background: ch.appearance.jacket_accent_hex || '#f59e0b',
                      border: '1px solid var(--border-strong)',
                    }}
                  />
                  <span style={{ color: 'var(--text-secondary)' }}>
                    {ch.state?.outfit || 'Kilitli kıyafet'} · {ch.state?.location || 'Aktif'}
                  </span>
                </div>
              )}
              <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                {(ch.goals || []).join(' · ')}
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Active Episode Details, Continuity & Interactive A/B Branching */}
      {episode && (
        <div className="split-wide">
          <div className="panel stack-sm">
            <div className="row-between">
              <div className="row">
                <GitBranch size={16} color="var(--accent)" />
                <h2 className="panel-title">{episode.title}</h2>
              </div>
              <span className={`badge ${episode.continuity?.passed ? 'badge-ok' : 'badge-danger'}`}>
                {episode.continuity?.passed ? 'Süreklilik GEÇTİ' : 'Süreklilik UYARISI'}
              </span>
            </div>

            <div className="row" style={{ flexWrap: 'wrap', gap: 8 }}>
              <span className="badge badge-neutral">Dal: {episode.branch_key}</span>
              <span className="badge badge-neutral">Shot: {episode.shots?.length || 0}</span>
              <span className="badge badge-neutral">
                Mekân Çeşitliliği: {new Set((episode.shots || []).map((s: any) => s.environment_key)).size}
              </span>
              <span className="badge badge-info">Oylama: {episode.voting_status}</span>
              {episode.winning_branch && (
                <span className="badge badge-ok">Kazanan Dal: {episode.winning_branch}</span>
              )}
            </div>

            <div className="row">
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => {
                  if (episode?.id) onSelectEpisode?.(episode.id);
                  navigate('story_timeline');
                }}
              >
                <Clapperboard size={14} /> {episode.media?.has_master ? 'Videoyu İzle & Timeline' : 'Storyboard & Render'}
              </button>
            </div>
            <div style={{ fontSize: 13, color: 'var(--text-secondary)' }}>
              <strong>Hook:</strong> {episode.hook_text}
            </div>
            {episode.recap_text && (
              <div style={{ fontSize: 12.5, color: 'var(--text-muted)' }}>
                <strong>Önceki Bölüm Özeti:</strong> {episode.recap_text}
              </div>
            )}

            <div className="grid-2" style={{ marginTop: 6 }}>
              <div
                style={{
                  padding: 12,
                  borderRadius: 10,
                  border: '1px solid rgba(226, 85, 85, 0.45)',
                  background: 'rgba(226, 85, 85, 0.08)',
                }}
              >
                <div className="row-between">
                  <strong style={{ color: '#f87171' }}>SEÇENEK A: {episode.choice_a?.short_label}</strong>
                </div>
                <p style={{ fontSize: 12.5, color: 'var(--text-secondary)', margin: '6px 0' }}>
                  {episode.choice_a?.description}
                </p>
                <div style={{ fontSize: 12, color: 'var(--text-muted)', borderTop: '1px solid var(--border-subtle)', paddingTop: 6 }}>
                  <strong>Dal A Devam Planı:</strong> {episode.choice_a_continuation}
                </div>
              </div>

              <div
                style={{
                  padding: 12,
                  borderRadius: 10,
                  border: '1px solid rgba(77, 163, 255, 0.45)',
                  background: 'rgba(77, 163, 255, 0.08)',
                }}
              >
                <div className="row-between">
                  <strong style={{ color: '#38bdf8' }}>SEÇENEK B: {episode.choice_b?.short_label}</strong>
                </div>
                <p style={{ fontSize: 12.5, color: 'var(--text-secondary)', margin: '6px 0' }}>
                  {episode.choice_b?.description}
                </p>
                <div style={{ fontSize: 12, color: 'var(--text-muted)', borderTop: '1px solid var(--border-subtle)', paddingTop: 6 }}>
                  <strong>Dal B Devam Planı:</strong> {episode.choice_b_continuation}
                </div>
              </div>
            </div>
          </div>

          {/* Honest Audience Voting Panel */}
          <div className="panel stack-sm">
            <div className="row-between">
              <div className="row">
                <Vote size={16} color="var(--accent)" />
                <h2 className="panel-title">İzleyici Oylama ve Dal Kilidi</h2>
              </div>
              {episode.voting_status === 'draft' && (
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={busyAction !== null}
                  onClick={handleOpenVoting}
                >
                  Oylamayı Aç
                </button>
              )}
            </div>

            <div style={{ padding: 10, borderRadius: 8, background: 'var(--bg-elevated)', border: '1px solid var(--border-subtle)' }}>
              <div className="row-between" style={{ fontSize: 12.5 }}>
                <span>Gerçek Canlı Oylar (Simülasyon Hariç)</span>
                <span className="mono">
                  {liveTally.valid_total === 0
                    ? 'Henüz gerçek oy verisi yok (0)'
                    : `A: ${liveTally.valid_a} (%${liveTally.pct_a}) · B: ${liveTally.valid_b} (%${liveTally.pct_b})`}
                </span>
              </div>
              <div className="row-between" style={{ fontSize: 12.5, marginTop: 4, color: 'var(--text-muted)' }}>
                <span>Simülasyon Dahil Test Toplamı</span>
                <span className="mono">
                  {simTally.valid_total === 0
                    ? '0 oy'
                    : `A: ${simTally.valid_a} (%${simTally.pct_a}) · B: ${simTally.valid_b} (%${simTally.pct_b})`}
                </span>
              </div>
            </div>

            <form className="stack-sm" onSubmit={handleSubmitVote}>
              <div className="grid-2">
                <div className="field">
                  <label htmlFor="vote-user">İzleyici Kimliği (Tekilleştirme)</label>
                  <input
                    id="vote-user"
                    className="input"
                    value={voterId}
                    onChange={(e) => setVoterId(e.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="vote-mode">Kayıt Türü</label>
                  <select
                    id="vote-mode"
                    className="select"
                    value={isSimVote ? 'sim' : 'manual'}
                    onChange={(e) => setIsSimVote(e.target.value === 'sim')}
                  >
                    <option value="sim">Test Simülasyonu (Açık Etiketli)</option>
                    <option value="manual">Manuel Gerçek Yorum Girişi</option>
                  </select>
                </div>
              </div>
              <div className="field">
                <label htmlFor="vote-comment">Yorum Metni (Örn: &quot;A&quot;, &quot;B seçeneği&quot;)</label>
                <input
                  id="vote-comment"
                  className="input"
                  value={voteComment}
                  onChange={(e) => setVoteComment(e.target.value)}
                  required
                />
              </div>
              <div className="row-between">
                <button type="submit" className="btn btn-sm" disabled={busyAction !== null}>
                  {isSimVote ? 'Simülasyon Oyu Ekle' : 'Gerçek Oy Kaydet'}
                </button>
                <div className="row">
                  <label className="row" style={{ fontSize: 12, cursor: 'pointer' }}>
                    <input
                      type="checkbox"
                      checked={closeUseSim}
                      onChange={(e) => setCloseUseSim(e.target.checked)}
                    />
                    <span>Simülasyonu say</span>
                  </label>
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    disabled={busyAction !== null}
                    onClick={handleCloseVoting}
                  >
                    Dalı Kilitle &amp; 2. Bölümü Oluştur
                  </button>
                </div>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};

export const VoiceStudioPage: React.FC<{ notify: StoryPageProps['notify'] }> = ({ notify }) => (
  <VoxCPM2VoiceStudio notify={notify} />
);

export const StoryTimelinePage: React.FC<StoryPageProps> = ({
  lang,
  selectedEpisodeId,
  onSelectEpisode,
  notify,
  navigate,
}) => {
  const [episodes, setEpisodes] = useState<any[]>([]);
  const [epId, setEpId] = useState<string>(selectedEpisodeId || '');
  const [episode, setEpisode] = useState<any>(null);
  const [videoKind, setVideoKind] = useState<'master' | 'animatic'>('master');
  const [editingShotId, setEditingShotId] = useState<string | null>(null);
  const [editDialogue, setEditDialogue] = useState('');
  const [editVisualPrompt, setEditVisualPrompt] = useState('');
  const [editEmotion, setEditEmotion] = useState('merak');
  const [editCamera, setEditCamera] = useState('dolly_in');
  const [busy, setBusy] = useState<string | null>(null);
  const [cacheBust, setCacheBust] = useState(0);

  const loadData = async (targetEp?: string) => {
    try {
      const r = await api.getStorySeries();
      const allEps = (r.data || []).flatMap((s: any) => s.episodes || []);
      setEpisodes(allEps);
      const id = targetEp || epId || selectedEpisodeId || allEps[0]?.id || '';
      if (id) {
        setEpId(id);
        onSelectEpisode?.(id);
        const detail = await api.getStoryEpisode(id);
        setEpisode(detail);
        if (!detail.media?.has_master && detail.media?.has_animatic) {
          setVideoKind('animatic');
        } else if (detail.media?.has_master) {
          setVideoKind('master');
        }
      }
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  useEffect(() => {
    void loadData(selectedEpisodeId);
  }, [selectedEpisodeId]);

  const startEdit = (sh: any) => {
    setEditingShotId(sh.shot_id);
    setEditDialogue(sh.dialogue_text || '');
    setEditVisualPrompt(sh.visual_prompt || '');
    setEditEmotion(sh.emotion || 'merak');
    setEditCamera(sh.camera_motion || 'dolly_in');
  };

  const saveAndRerenderShot = async (shotId: string, rerenderNow: boolean) => {
    if (!episode) return;
    setBusy(`shot_${shotId}`);
    try {
      await api.updateStoryShot(episode.id, shotId, {
        dialogue_text: editDialogue,
        visual_prompt: editVisualPrompt || undefined,
        emotion: editEmotion,
        camera_motion: editCamera,
      });
      if (rerenderNow) {
        const rr = await api.renderStoryEpisode(episode.id, {
          profile: episode.media?.has_master ? 'final' : 'animatic',
          voice_engine: 'voxcpm2',
          force_shot_ids: [shotId],
        });
        if (rr?.accepted || rr?.job_id) {
          notify(`Shot ${shotId} kaydedildi ve tek-slot üretim kuyruğuna alındı (İş #${String(rr.job_id || '').slice(0, 8)}).`, 'ok');
          navigate('queue', rr.job_id);
        } else {
          notify(`Shot ${shotId} güncellendi ve yalnızca bu shot yeniden üretildi (diğer shotlar önbellekten korundu).`, 'ok');
        }
      } else {
        notify(`Shot ${shotId} metni kaydedildi.`, 'ok');
      }
      setEditingShotId(null);
      setCacheBust((n) => n + 1);
      await loadData(episode.id);
    } catch (e: any) {
      notify(e.message, 'error');
    } finally {
      setBusy(null);
    }
  };

  const runEpisodeRender = async (profile: 'animatic' | 'final') => {
    if (!episode) return;
    setBusy(profile);
    try {
      const res = await api.renderStoryEpisode(episode.id, {
        profile,
        voice_engine: 'voxcpm2',
        force_shot_ids: [],
      });
      if (res?.accepted || res?.job_id) {
        notify(
          `${profile === 'final' ? '1080×1920 Final' : 'Animatik'} bölüm render tek-slot kuyruğa alındı (İş #${String(res.job_id || '').slice(0, 8)}).`,
          'ok',
        );
        navigate('queue', res.job_id);
      } else {
        notify(
          `${profile === 'final' ? '1080×1920 Final' : 'Animatik'} render tamamlandı (${res.duration_sec}s · QC: ${res.qc?.total_score}/100)`,
          'ok',
        );
      }
      setVideoKind(profile === 'final' ? 'master' : 'animatic');
      setCacheBust((n) => n + 1);
      await loadData(episode.id);
    } catch (e: any) {
      notify(e.message, 'error');
    } finally {
      setBusy(null);
    }
  };

  const qc = episode?.qc_report;
  const activeVideoUrl =
    videoKind === 'master' ? episode?.media?.master_url : episode?.media?.animatic_url;

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Storyboard, Shot Timeline ve Bağımsız Story QC</h1>
          <p className="page-subtitle">
            Her shot bağımsız MP4 + SHA-256 önbelleği ile saklanır. Tek bir sahneyi veya cümleyi tüm videoyu baştan almadan düzeltebilirsiniz.
          </p>
        </div>
        <div className="row">
          <button type="button" className="btn btn-ghost" onClick={() => navigate('story_studio')}>
            ← Hikâye Stüdyosu
          </button>
          <select
            aria-label="Bölüm seç"
            className="select"
            style={{ minWidth: 220 }}
            value={epId}
            onChange={(e) => void loadData(e.target.value)}
          >
            {episodes.map((ep) => (
              <option key={ep.id} value={ep.id}>
                Bölüm {ep.episode_number} ({ep.branch_key}) — {ep.title}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="btn"
            disabled={busy !== null || !episode}
            onClick={() => runEpisodeRender('animatic')}
          >
            <Layers size={14} /> {busy === 'animatic' ? 'Animatik Üretiliyor...' : 'Animatik Üret'}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy !== null || !episode}
            onClick={() => runEpisodeRender('final')}
          >
            <Sparkles size={14} /> {busy === 'final' ? '1080×1920 Render...' : 'Final Render (1080×1920)'}
          </button>
        </div>
      </div>

      {/* Video Player + Independent 100-Point Story QC */}
      {episode && (
        <div className="split-wide">
          <div className="panel stack-sm">
            <div className="row-between">
              <div className="row">
                <Film size={16} color="var(--accent)" />
                <h2 className="panel-title">Bölüm Video Önizleme (9:16)</h2>
              </div>
              <div className="row">
                {episode.media?.has_master && (
                  <button
                    type="button"
                    className={`btn btn-sm ${videoKind === 'master' ? 'btn-primary' : ''}`}
                    onClick={() => setVideoKind('master')}
                  >
                    1080×1920 Final
                  </button>
                )}
                {episode.media?.has_animatic && (
                  <button
                    type="button"
                    className={`btn btn-sm ${videoKind === 'animatic' ? 'btn-primary' : ''}`}
                    onClick={() => setVideoKind('animatic')}
                  >
                    Animatik
                  </button>
                )}
              </div>
            </div>

            {activeVideoUrl ? (
              <div style={{ display: 'flex', justifyContent: 'center', background: '#07090d', borderRadius: 10, padding: 10 }}>
                <video
                  key={`${activeVideoUrl}_${cacheBust}`}
                  controls
                  src={`${activeVideoUrl}?v=${cacheBust}`}
                  poster={episode.media?.poster_url ? `${episode.media.poster_url}?v=${cacheBust}` : undefined}
                  style={{ maxHeight: 540, width: 'auto', maxWidth: '100%', borderRadius: 8 }}
                />
              </div>
            ) : (
              <div className="empty-state">
                <Film size={28} />
                <h3>Bu bölüm henüz render edilmedi</h3>
                <p>Üstteki Animatik veya 1080×1920 Final Render düğmesiyle gerçek yerel MP4 çıktısını oluşturun.</p>
              </div>
            )}
          </div>

          <div className="panel stack-sm">
            <div className="row-between">
              <div className="row">
                <ShieldCheck size={16} color="var(--accent)" />
                <h2 className="panel-title">Bağımsız Story QC Raporu</h2>
              </div>
              {qc && (
                <span
                  className={`badge ${
                    qc.decision === 'APPROVED'
                      ? 'badge-ok'
                      : qc.decision === 'REJECTED' || qc.decision === 'HARD_FAIL_BLOCKED'
                      ? 'badge-danger'
                      : 'badge-warn'
                  }`}
                >
                  {qc.decision} · {qc.total_score}/100
                </span>
              )}
            </div>

            {!qc ? (
              <div style={{ color: 'var(--text-muted)', fontSize: 13 }}>
                Render tamamlandığında FFprobe + yerel Whisper ASR + 16 kare Contact Sheet bağımsız denetimi burada görünür.
              </div>
            ) : (
              <div className="stack-sm">
                <div className="grid-2">
                  <div style={{ padding: 10, borderRadius: 8, background: 'var(--bg-elevated)' }}>
                    <div className="metric-label">Türkçe ASR &amp; Anlaşılırlık</div>
                    <div className="mono" style={{ fontSize: 13, marginTop: 4 }}>
                      Dil: {qc.metrics?.asr_language || 'N/A'} ({qc.metrics?.asr_language_prob != null ? `${(qc.metrics.asr_language_prob * 100).toFixed(1)}%` : '—'})
                    </div>
                    <div className="mono" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                      WER: {qc.metrics?.asr_wer != null ? `${(qc.metrics.asr_wer * 100).toFixed(2)}%` : 'N/A'} · CER: {qc.metrics?.asr_cer != null ? `${(qc.metrics.asr_cer * 100).toFixed(2)}%` : 'N/A'}
                    </div>
                  </div>
                  <div style={{ padding: 10, borderRadius: 8, background: 'var(--bg-elevated)' }}>
                    <div className="metric-label">Yayın Ses &amp; Teknik</div>
                    <div className="mono" style={{ fontSize: 13, marginTop: 4 }}>
                      {qc.metrics?.width}×{qc.metrics?.height} @ {qc.metrics?.fps}fps · {qc.metrics?.duration_sec}s
                    </div>
                    <div className="mono" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                      {qc.metrics?.integrated_lufs} LUFS · {qc.metrics?.true_peak_dbtp} dBTP · {qc.metrics?.detected_scene_cuts} kesme
                    </div>
                  </div>
                </div>

                {/* Rubric Component Bars */}
                <div className="stack-sm" style={{ padding: 10, borderRadius: 8, background: 'var(--bg-elevated)' }}>
                  <div className="metric-label">100 Puanlık Rubrik Dağılımı</div>
                  {Object.entries(qc.component_scores || {}).map(([k, v]: [string, any]) => (
                    <div key={k} className="row-between" style={{ fontSize: 12 }}>
                      <span>{k}</span>
                      <span className="mono">
                        {typeof v === 'object' && v !== null ? `${v.score}/${v.max}` : String(v)}
                      </span>
                    </div>
                  ))}
                </div>

                {/* Separate Viral Potential Heuristic (Honest!) */}
                <div style={{ padding: 10, borderRadius: 8, border: '1px solid var(--border-subtle)', fontSize: 12 }}>
                  <div className="row-between">
                    <strong>Ayrı Viral Potansiyel Heuristic</strong>
                    <span className="badge badge-info">{qc.viral_heuristic_score}/100 (Eşik: {qc.viral_threshold || 80})</span>
                  </div>
                  <div style={{ color: 'var(--text-muted)', marginTop: 4 }}>
                    {qc.viral_disclaimer || COPY[lang].viralDisclaimer}
                  </div>
                </div>

                {qc.hard_fail_codes?.length > 0 && (
                  <div className="notice notice-warn">
                    <AlertTriangle size={15} />
                    <div>
                      <strong>Hard-Fail Red Nedenleri:</strong> {qc.hard_fail_codes.join(' · ')}
                    </div>
                  </div>
                )}

                {episode.media?.qc_contact_sheet_url && (
                  <div>
                    <div className="metric-label" style={{ marginBottom: 6 }}>16 Kare Kanıt Contact Sheet</div>
                    <img
                      src={`${episode.media.qc_contact_sheet_url}?v=${cacheBust}`}
                      alt="Story QC 16 kare contact sheet"
                      style={{ width: '100%', borderRadius: 8, border: '1px solid var(--border-subtle)' }}
                    />
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Shot-by-Shot Visual Timeline */}
      {episode && (
        <div className="panel stack-sm">
          <div className="row-between">
            <div className="row">
              <CheckCircle2 size={16} color="var(--accent)" />
              <h2 className="panel-title">Shot-by-Shot Zaman Çizelgesi ({episode.shots?.length || 0} Plan)</h2>
            </div>
            <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
              Herhangi bir shot’ı düzenleyip yalnızca o shot’ı yeniden render edebilirsiniz.
            </span>
          </div>

          <div className="grid-4" style={{ gap: 12 }}>
            {(episode.shots || []).map((sh: any) => {
              const isEditing = editingShotId === sh.shot_id;
              return (
                <div
                  key={sh.shot_id}
                  style={{
                    borderRadius: 10,
                    background: 'var(--bg-elevated)',
                    border: '1px solid var(--border-subtle)',
                    overflow: 'hidden',
                    display: 'flex',
                    flexDirection: 'column',
                  }}
                >
                  <div style={{ position: 'relative', aspectRatio: '9 / 12', background: '#0b0e14', overflow: 'hidden' }}>
                    {sh.poster_url ? (
                      <img
                        src={`${sh.poster_url}?v=${cacheBust}`}
                        alt={`Shot ${sh.shot_index} ${sh.environment_key}`}
                        style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                      />
                    ) : (
                      <div style={{ display: 'grid', placeItems: 'center', height: '100%', color: 'var(--text-muted)', fontSize: 12 }}>
                        Önizleme bekleniyor
                      </div>
                    )}
                    <span
                      className="badge badge-neutral"
                      style={{ position: 'absolute', top: 8, left: 8, background: 'rgba(10,14,22,0.86)' }}
                    >
                      #{sh.shot_index} · {sh.duration_sec}s
                    </span>
                    <span
                      className={`badge ${sh.render_status === 'rendered' ? 'badge-ok' : 'badge-info'}`}
                      style={{ position: 'absolute', top: 8, right: 8 }}
                    >
                      {sh.render_status}
                    </span>
                  </div>

                  <div style={{ padding: 10, display: 'flex', flexDirection: 'column', gap: 6, flex: 1 }}>
                    <div className="mono" style={{ fontSize: 11, color: 'var(--accent)' }}>
                      {sh.environment_key} · {sh.framing}
                    </div>
                    <div style={{ fontSize: 12.5, color: 'var(--text-primary)', lineHeight: 1.4 }}>
                      {sh.dialogue_text}
                    </div>
                    <div className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                      {sh.speaker} · {sh.emotion}
                    </div>

                    {sh.audio_url && (
                      <audio
                        controls
                        preload="none"
                        src={`${sh.audio_url}?v=${cacheBust}`}
                        style={{ width: '100%', height: 30, marginTop: 2 }}
                      />
                    )}

                    {!isEditing ? (
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ marginTop: 'auto' }}
                        onClick={() => startEdit(sh)}
                      >
                        Düzenle / Tek Shot Yenile
                      </button>
                    ) : (
                      <div className="stack-sm" style={{ marginTop: 6, paddingTop: 6, borderTop: '1px solid var(--border-subtle)' }}>
                        <textarea
                          className="textarea"
                          rows={2}
                          placeholder="Türkçe diyalog / anlatım"
                          value={editDialogue}
                          onChange={(e) => setEditDialogue(e.target.value)}
                        />
                        <textarea
                          className="textarea"
                          rows={2}
                          placeholder="SDXL Görsel Sahne Tarifi (İngilizce)"
                          value={editVisualPrompt}
                          onChange={(e) => setEditVisualPrompt(e.target.value)}
                        />
                        <select
                          className="select"
                          value={editEmotion}
                          onChange={(e) => setEditEmotion(e.target.value)}
                        >
                          {EMOTION_OPTIONS.map((em) => (
                            <option key={em.id} value={em.id}>{em.label}</option>
                          ))}
                          {!EMOTION_OPTIONS.some((x) => x.id === editEmotion) && (
                            <option value={editEmotion}>{editEmotion}</option>
                          )}
                        </select>
                        <select
                          className="select"
                          value={editCamera}
                          onChange={(e) => setEditCamera(e.target.value)}
                        >
                          {CAMERA_OPTIONS.map((cm) => (
                            <option key={cm} value={cm}>{cm}</option>
                          ))}
                        </select>
                        <div className="row" style={{ gap: 6 }}>
                          <button
                            type="button"
                            className="btn btn-sm btn-primary"
                            disabled={busy !== null}
                            onClick={() => saveAndRerenderShot(sh.shot_id, true)}
                          >
                            <Save size={12} /> {busy === `shot_${sh.shot_id}` ? 'Yenileniyor...' : 'Kaydet & Yenile'}
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            onClick={() => setEditingShotId(null)}
                          >
                            Vazgeç
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
};
