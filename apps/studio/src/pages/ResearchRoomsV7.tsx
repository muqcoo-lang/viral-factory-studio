import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  BookOpen,
  Edit3,
  FileCheck,
  GitBranch,
  Newspaper,
  Plus,
  RefreshCw,
  Save,
  Sparkles,
  Trash2,
  TrendingUp,
} from 'lucide-react';
import { api } from '../lib/api';

export type ResearchRoomKey = 'trend_research' | 'series_studio' | 'interactive_story' | 'other_genres';

interface Props {
  room: ResearchRoomKey;
  onTransferToProduction: (draft: any) => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}

const OTHER_GENRE_TABS = [
  { id: 'spor', label: 'Spor' },
  { id: 'magazin', label: 'Magazin' },
  { id: 'haber', label: 'Haber' },
  { id: 'belgesel', label: 'Belgesel' },
] as const;

export const ResearchRoomsV7: React.FC<Props> = ({ room, onTransferToProduction, notify }) => {
  const [drafts, setDrafts] = useState<any[]>([]);
  const [activeDraft, setActiveDraft] = useState<any | null>(null);
  const activeDraftRef = useRef<any | null>(null);
  const [editingDraft, setEditingDraft] = useState(false);
  const [editTitle, setEditTitle] = useState('');
  const [editHook, setEditHook] = useState('');
  const [editScenes, setEditScenes] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [useAi, setUseAi] = useState(true);
  const [aiAlert, setAiAlert] = useState<{ tone: 'error' | 'info'; message: string } | null>(null);

  useEffect(() => {
    activeDraftRef.current = activeDraft;
    setEditingDraft(false);
    if (activeDraft?.interactive_tree?.choices) {
      const nextVotes: Record<string, number> = { A: 0, B: 0, C: 0 };
      for (const ch of activeDraft.interactive_tree.choices) {
        if (ch?.key) nextVotes[String(ch.key).toUpperCase()] = Number(ch.vote_count || 0);
      }
      setVoteDraft(nextVotes);
    }
  }, [activeDraft]);

  // Room 1: Trend Research
  const [trendCandidates, setTrendCandidates] = useState<any[]>([]);
  const [trendTopic, setTrendTopic] = useState('');
  const [trendSummary, setTrendSummary] = useState('');
  const [trendUrl, setTrendUrl] = useState('');
  const [trendDuration, setTrendDuration] = useState(35);

  // Room 2: Series Studio
  const [seriesList, setSeriesList] = useState<any[]>([]);
  const [selectedSeriesId, setSelectedSeriesId] = useState('');
  const [seriesPremise, setSeriesPremise] = useState('');
  const [seriesGenre, setSeriesGenre] = useState('gerilim_gizem');
  const [episodeNum, setEpisodeNum] = useState(1);
  const [episodeFocus, setEpisodeFocus] = useState('');

  // Room 3: Interactive Story
  const [interPremise, setInterPremise] = useState('');
  const [interChoicesCount, setInterChoicesCount] = useState<2 | 3>(2);
  const [interVisualStudio, setInterVisualStudio] = useState<'2d_animation' | '3d_animation' | 'realistic_video'>('3d_animation');
  const [voteDraft, setVoteDraft] = useState<Record<string, number>>({ A: 0, B: 0, C: 0 });

  // Room 4: Other Genres (Spor / Magazin / Haber / Belgesel)
  const [otherGenre, setOtherGenre] = useState<'spor' | 'magazin' | 'haber' | 'belgesel'>('haber');
  const [otherTopic, setOtherTopic] = useState('');
  const [otherNotes, setOtherNotes] = useState('');
  const [otherDuration, setOtherDuration] = useState(45);
  const [factSheet, setFactSheet] = useState<any | null>(null);

  const loadRoomState = useCallback(async (preferredDraftId?: string) => {
    try {
      const dRes = await api.listV7Drafts(room);
      const list = dRes?.drafts || [];
      setDrafts(list);
      const cur = activeDraftRef.current;
      if (preferredDraftId) {
        const hit = list.find((d: any) => d.id === preferredDraftId);
        if (hit) setActiveDraft(hit);
      } else if (list.length > 0 && (!cur || cur.room_type !== room)) {
        setActiveDraft(list[0]);
      }
      if (room === 'trend_research') {
        api.getTrendRadar().then((r) => setTrendCandidates((r?.candidates || []).slice(0, 10))).catch(() => {});
      } else if (room === 'series_studio') {
        const sRes = await api.listV7SeriesBibles();
        const sList = sRes?.series || [];
        setSeriesList(sList);
        if (sList.length > 0 && !selectedSeriesId) setSelectedSeriesId(sList[0].id);
      }
    } catch {}
  }, [room, selectedSeriesId]);

  const startEditingActiveDraft = () => {
    if (!activeDraft) return;
    setEditTitle(activeDraft.title || '');
    setEditHook(activeDraft.hook_3s || '');
    setEditScenes((activeDraft.scenes || []).map((s: any) => ({ ...s })));
    setEditingDraft(true);
  };

  const handleSaveEditedDraft = async () => {
    if (!activeDraft?.id) return;
    setBusy(true);
    try {
      const res = await api.updateV7Draft(activeDraft.id, {
        title: editTitle.trim() || activeDraft.title,
        hook_3s: editHook.trim(),
        scenes: editScenes,
      });
      setActiveDraft(res.draft);
      setEditingDraft(false);
      notify('Senaryo taslağı güncellendi.', 'ok');
      await loadRoomState(res.draft?.id);
    } catch (err: any) {
      notify(err?.message || 'Taslak kaydedilemedi.', 'error');
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    setActiveDraft(null);
    setAiAlert(null);
    void loadRoomState();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [room]);

  const handleGenerateTrendScript = async () => {
    if (trendTopic.trim().length < 2) {
      notify('Lütfen araştırılacak trend konusunu yazın veya listeden seçin.', 'error');
      return;
    }
    setBusy(true);
    setAiAlert(null);
    try {
      const res = await api.generateV7TrendScript({
        topic: trendTopic.trim(),
        source_summary: trendSummary.trim(),
        source_url: trendUrl.trim(),
        duration_sec: trendDuration,
        use_ai: useAi,
      });
      setActiveDraft(res.draft);
      if (res.warning) setAiAlert({ tone: 'info', message: res.warning });
      notify(`Trend senaryosu hazırlandı (${res.ai_provider_used}). Üretime aktarmaya hazır.`, 'ok');
      await loadRoomState(res.draft?.id);
    } catch (err: any) {
      const msg = err?.message || 'Senaryo üretilemedi.';
      setAiAlert({ tone: 'error', message: msg });
      notify(msg, 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleCreateSeriesBible = async () => {
    if (seriesPremise.trim().length < 3) {
      notify('Lütfen dizi fikrini kısaca yazın.', 'error');
      return;
    }
    setBusy(true);
    setAiAlert(null);
    try {
      const res = await api.generateV7SeriesBible({
        premise: seriesPremise.trim(),
        genre: seriesGenre,
        use_ai: useAi,
      });
      setSelectedSeriesId(res.series.id);
      setSeriesPremise('');
      if (res.warning) setAiAlert({ tone: 'info', message: res.warning });
      notify(`"${res.series.title}" Dizi İncili oluşturuldu.`, 'ok');
      await loadRoomState();
    } catch (err: any) {
      const msg = err?.message || 'Dizi oluşturulamadı.';
      setAiAlert({ tone: 'error', message: msg });
      notify(msg, 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateEpisode = async () => {
    if (!selectedSeriesId) {
      notify('Önce bir dizi seçin veya oluşturun.', 'error');
      return;
    }
    setBusy(true);
    setAiAlert(null);
    try {
      const res = await api.generateV7SeriesEpisode({
        series_id: selectedSeriesId,
        episode_number: episodeNum,
        episode_focus: episodeFocus.trim(),
        duration_sec: 45,
        use_ai: useAi,
      });
      setActiveDraft(res.draft);
      if (res.warning) setAiAlert({ tone: 'info', message: res.warning });
      setEpisodeNum((n) => n + 1);
      notify(`Bölüm ${episodeNum} senaryosu oluşturuldu.`, 'ok');
      await loadRoomState(res.draft?.id);
    } catch (err: any) {
      const msg = err?.message || 'Bölüm senaryosu üretilemedi.';
      setAiAlert({ tone: 'error', message: msg });
      notify(msg, 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateInteractive = async () => {
    if (interPremise.trim().length < 3) {
      notify('İnteraktif hikâye başlangıç fikrini yazın.', 'error');
      return;
    }
    setBusy(true);
    setAiAlert(null);
    try {
      const res = await api.generateV7InteractiveEpisode({
        premise: interPremise.trim(),
        choice_count: interChoicesCount,
        visual_studio: interVisualStudio,
        use_ai: useAi,
      });
      setActiveDraft(res.draft);
      if (res.warning) setAiAlert({ tone: 'info', message: res.warning });
      notify('Seçimli interaktif bölüm ve seçim ağacı oluşturuldu.', 'ok');
      await loadRoomState(res.draft?.id);
    } catch (err: any) {
      const msg = err?.message || 'İnteraktif bölüm oluşturulamadı.';
      setAiAlert({ tone: 'error', message: msg });
      notify(msg, 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleContinueInteractive = async (choiceKey: string) => {
    if (!activeDraft?.id) return;
    setBusy(true);
    setAiAlert(null);
    try {
      await api.recordV7InteractiveVotes(activeDraft.id, voteDraft);
      const res = await api.continueV7InteractiveBranch(activeDraft.id, {
        winning_choice_key: choiceKey,
        duration_sec: 40,
        use_ai: useAi,
      });
      setActiveDraft(res.draft);
      if (res.warning) setAiAlert({ tone: 'info', message: res.warning });
      notify(`"${choiceKey}" dalından devam bölümü yazıldı!`, 'ok');
      await loadRoomState(res.draft?.id);
    } catch (err: any) {
      const msg = err?.message || 'Devam bölümü üretilemedi.';
      setAiAlert({ tone: 'error', message: msg });
      notify(msg, 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleFetchFactSheet = async () => {
    if (otherTopic.trim().length < 2) {
      notify('Önce araştırılacak konuyu girin.', 'error');
      return;
    }
    setBusy(true);
    try {
      const res = await api.fetchV7FactSheet({
        genre: otherGenre,
        topic: otherTopic.trim(),
        user_notes: otherNotes.trim(),
        allow_live_network: true,
      });
      setFactSheet(res.fact_sheet);
      notify(`${(res.fact_sheet?.sources || []).length} kaynak ile Fact-Sheet hazırlandı.`, 'ok');
    } catch (err: any) {
      notify(err?.message || 'Kaynak taraması başarısız.', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateOtherGenre = async () => {
    if (otherTopic.trim().length < 2) {
      notify('Lütfen konu başlığını yazın.', 'error');
      return;
    }
    setBusy(true);
    setAiAlert(null);
    try {
      const res = await api.generateV7OtherGenreScript({
        genre: otherGenre,
        topic: otherTopic.trim(),
        user_notes: otherNotes.trim(),
        fact_sheet: factSheet,
        duration_sec: otherDuration,
        use_ai: useAi,
        allow_live_network: !factSheet,
      });
      setFactSheet(res.fact_sheet);
      setActiveDraft(res.draft);
      if (res.warning) setAiAlert({ tone: 'info', message: res.warning });
      notify(`${otherGenre.toUpperCase()} senaryosu kaynak doğrulamalı olarak oluşturuldu.`, 'ok');
      await loadRoomState(res.draft?.id);
    } catch (err: any) {
      const msg = err?.message || 'Senaryo üretilemedi.';
      setAiAlert({ tone: 'error', message: msg });
      notify(msg, 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteDraft = async (id: string) => {
    await api.deleteV7Draft(id);
    if (activeDraft?.id === id) setActiveDraft(null);
    notify('Taslak silindi.', 'info');
    await loadRoomState();
  };

  const roomMeta = {
    trend_research: { title: 'Trend Araştırma Odası', sub: 'Yalnızca araştırma, kanca & senaryo yazımı — hazır olunca tek tıkla Üretim Stüdyosuna aktarın.', icon: <TrendingUp size={16} /> },
    series_studio: { title: 'Dizi Stüdyosu Odası', sub: 'Dizi evreni, karakter devamlılığı ve bölüm senaryoları — video üretimi ayrı stüdyoda yapılır.', icon: <BookOpen size={16} /> },
    interactive_story: { title: 'İnteraktif Hikâye Odası', sub: 'Sosyal medya yorumlarıyla yönlenen A/B/C seçimli bölümler ve dallanan hikâye ağacı.', icon: <GitBranch size={16} /> },
    other_genres: { title: 'Diğer Türler (Spor · Magazin · Haber · Belgesel)', sub: 'Canlı Fact-Sheet kaynak doğrulamalı araştırma ve senaryo yazım odası.', icon: <Newspaper size={16} /> },
  }[room];

  return (
    <div className="ap5-page-pad" data-testid={`room-${room}`} style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {/* Clean Room Header */}
      <div className="ap5-card" style={{ padding: 14, display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <div>
          <div style={{ fontWeight: 700, fontSize: 15, display: 'flex', alignItems: 'center', gap: 8 }}>
            {roomMeta.icon} {roomMeta.title}
          </div>
          <div style={{ fontSize: 12.2, color: 'var(--ap5-label-2)', marginTop: 2 }}>{roomMeta.sub}</div>
        </div>
        <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12.5, cursor: 'pointer' }}>
          <input type="checkbox" checked={useAi} onChange={(e) => setUseAi(e.target.checked)} />
          <Sparkles size={13} /> Aktif Yönetmen AI Desteği
        </label>
      </div>

      {/* Main 2-Column Workspace: Left Research/Writer | Right Shared ScriptDraft Preview & Vault */}
      {aiAlert && (
        <div
          data-testid="room-ai-alert"
          style={{
            padding: '10px 13px',
            borderRadius: 10,
            background: aiAlert.tone === 'error' ? 'rgba(255,69,58,0.12)' : 'rgba(255,159,10,0.14)',
            border: `0.5px solid ${aiAlert.tone === 'error' ? 'var(--ap5-red)' : 'var(--ap5-orange)'}`,
            color: aiAlert.tone === 'error' ? 'var(--ap5-red)' : 'var(--ap5-orange)',
            fontSize: 12.2,
            display: 'flex',
            alignItems: 'center',
            gap: 8,
          }}
        >
          <AlertTriangle size={14} style={{ flex: 'none' }} />
          <span>{aiAlert.message}</span>
        </div>
      )}
      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1.15fr) minmax(0, 1fr)', gap: 16, alignItems: 'start' }}>
        {/* LEFT COLUMN: ROOM-SPECIFIC RESEARCH & AI WRITER */}
        <div className="ap5-card" style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 14 }}>
          {room === 'trend_research' && (
            <>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <strong style={{ fontSize: 13 }}>Canlı Trend Adayları</strong>
                <button
                  type="button"
                  className="ap5-btn plain"
                  onClick={async () => {
                    await api.fetchLiveTrends();
                    await loadRoomState();
                    notify('Canlı trendler güncellendi.', 'ok');
                  }}
                >
                  <RefreshCw size={12} /> Canlı Tara
                </button>
              </div>
              {trendCandidates.length > 0 && (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  {trendCandidates.slice(0, 8).map((c) => (
                    <button
                      key={c.id}
                      type="button"
                      className="ap5-btn"
                      style={{ fontSize: 11.5, height: 'auto', padding: '5px 10px' }}
                      onClick={() => {
                        setTrendTopic(c.title || '');
                        setTrendSummary(c.summary || '');
                        setTrendUrl(c.source_url || '');
                      }}
                    >
                      {c.title}
                    </button>
                  ))}
                </div>
              )}
              <div>
                <label className="vf4-label">Araştırma Konusu / Trend Başlığı</label>
                <input
                  data-testid="trend-topic-input"
                  className="vf4-input"
                  placeholder="Örn: Yapay zekâ çiplerinde yeni enerji rekoru..."
                  value={trendTopic}
                  onChange={(e) => setTrendTopic(e.target.value)}
                />
              </div>
              <div>
                <label className="vf4-label">Kaynak Özeti / Araştırma Notları</label>
                <textarea
                  className="vf4-input"
                  rows={3}
                  placeholder="Haber metni, veriler veya kanca notları..."
                  value={trendSummary}
                  onChange={(e) => setTrendSummary(e.target.value)}
                />
              </div>
              <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
                <input className="vf4-input" style={{ width: 120 }} type="number" min={15} max={300} value={trendDuration} onChange={(e) => setTrendDuration(Number(e.target.value) || 35)} />
                <span style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>saniye hedef süre</span>
                <button type="button" data-testid="btn-generate-trend-script" className="ap5-btn primary" style={{ marginLeft: 'auto' }} disabled={busy} onClick={() => void handleGenerateTrendScript()}>
                  <Sparkles size={13} /> {busy ? 'Yazılıyor...' : 'AI ile Senaryo Yaz'}
                </button>
              </div>
            </>
          )}

          {room === 'series_studio' && (
            <>
              <div>
                <strong style={{ fontSize: 13 }}>1. Yeni Dizi İncili Oluştur</strong>
                <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
                  <input
                    data-testid="series-premise-input"
                    className="vf4-input"
                    placeholder="Dizi fikri: İstanbul altında kayıp metro istasyonunda zaman kapısı..."
                    value={seriesPremise}
                    onChange={(e) => setSeriesPremise(e.target.value)}
                  />
                  <button type="button" className="ap5-btn primary" disabled={busy} onClick={() => void handleCreateSeriesBible()}>
                    <Plus size={13} /> Dizi Kur
                  </button>
                </div>
              </div>
              <div style={{ borderTop: '0.5px solid var(--ap5-sep)', paddingTop: 12 }}>
                <strong style={{ fontSize: 13 }}>2. Seçili Dizi İçin Bölüm Senaryosu Yaz</strong>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 90px', gap: 8, marginTop: 8 }}>
                  <select className="vf4-input" value={selectedSeriesId} onChange={(e) => setSelectedSeriesId(e.target.value)}>
                    <option value="">Dizi seçin...</option>
                    {seriesList.map((s) => (
                      <option key={s.id} value={s.id}>{s.title} ({(s.episode_ids || []).length} bölüm)</option>
                    ))}
                  </select>
                  <input type="number" min={1} max={100} className="vf4-input" value={episodeNum} onChange={(e) => setEpisodeNum(Number(e.target.value) || 1)} title="Bölüm No" />
                </div>
                <textarea
                  className="vf4-input"
                  rows={3}
                  style={{ marginTop: 8 }}
                  placeholder="Bu bölümde ne olacak? (Opsiyonel yönlendirme)"
                  value={episodeFocus}
                  onChange={(e) => setEpisodeFocus(e.target.value)}
                />
                <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 8 }}>
                  <button type="button" data-testid="btn-generate-series-ep" className="ap5-btn primary" disabled={busy || !selectedSeriesId} onClick={() => void handleGenerateEpisode()}>
                    <Sparkles size={13} /> {busy ? 'Yazılıyor...' : `Bölüm ${episodeNum} Senaryosunu Yaz`}
                  </button>
                </div>
              </div>
            </>
          )}

          {room === 'interactive_story' && (
            <>
              <div>
                <label className="vf4-label">İnteraktif Hikâye Başlangıç Senaryosu</label>
                <textarea
                  data-testid="interactive-premise-input"
                  className="vf4-input"
                  rows={3}
                  placeholder="Örn: Kilitli denizaltında oksijen 10 dakikalık kaldı; kaptan iki tehlikeli yol arasında kaldı..."
                  value={interPremise}
                  onChange={(e) => setInterPremise(e.target.value)}
                />
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                <div>
                  <label className="vf4-label">İzleyici Seçenek Sayısı</label>
                  <select className="vf4-input" value={interChoicesCount} onChange={(e) => setInterChoicesCount(Number(e.target.value) as 2 | 3)}>
                    <option value={2}>2 Seçenek (A / B)</option>
                    <option value={3}>3 Seçenek (A / B / C)</option>
                  </select>
                </div>
                <div>
                  <label className="vf4-label">Önerilen Görsel Stüdyo</label>
                  <select className="vf4-input" value={interVisualStudio} onChange={(e) => setInterVisualStudio(e.target.value as any)}>
                    <option value="3d_animation">3D Animasyon</option>
                    <option value="2d_animation">2D Animasyon</option>
                    <option value="realistic_video">Realistik Video</option>
                  </select>
                </div>
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                <button type="button" data-testid="btn-generate-interactive" className="ap5-btn primary" disabled={busy} onClick={() => void handleGenerateInteractive()}>
                  <GitBranch size={13} /> {busy ? 'Üretiliyor...' : 'Seçimli Bölüm & Ağaç Oluştur'}
                </button>
              </div>
            </>
          )}

          {room === 'other_genres' && (
            <>
              <div className="ap5-seg" role="tablist" aria-label="Diğer Türler">
                {OTHER_GENRE_TABS.map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    data-testid={`genre-tab-${t.id}`}
                    className={`ap5-seg-btn ${otherGenre === t.id ? 'on' : ''}`}
                    onClick={() => {
                      setOtherGenre(t.id);
                      setFactSheet(null);
                    }}
                  >
                    {t.label}
                  </button>
                ))}
              </div>
              <div>
                <label className="vf4-label">Konu Başlığı ({OTHER_GENRE_TABS.find((x) => x.id === otherGenre)?.label})</label>
                <input
                  data-testid="other-genre-topic-input"
                  className="vf4-input"
                  placeholder="Örn: Şampiyonlar Ligi taktik kırılımı veya antik Göbeklitepe keşfi..."
                  value={otherTopic}
                  onChange={(e) => setOtherTopic(e.target.value)}
                />
              </div>
              <div>
                <label className="vf4-label">Ek Kaynak / Fact-Sheet Notları</label>
                <textarea
                  className="vf4-input"
                  rows={3}
                  placeholder="Kesin skorlar, tarihler, alıntılar veya kaynak bağlantıları..."
                  value={otherNotes}
                  onChange={(e) => setOtherNotes(e.target.value)}
                />
              </div>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                <input className="vf4-input" style={{ width: 90 }} type="number" min={15} max={300} value={otherDuration} onChange={(e) => setOtherDuration(Number(e.target.value) || 45)} />
                <span style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>sn</span>
                <button type="button" className="ap5-btn" disabled={busy} onClick={() => void handleFetchFactSheet()}>
                  <FileCheck size={13} /> Fact-Sheet Kaynak Ara
                </button>
                <button type="button" data-testid="btn-generate-other-genre" className="ap5-btn primary" style={{ marginLeft: 'auto' }} disabled={busy} onClick={() => void handleGenerateOtherGenre()}>
                  <Sparkles size={13} /> {busy ? 'Yazılıyor...' : 'Kaynaklı Senaryo Yaz'}
                </button>
              </div>
              {factSheet && (
                <div style={{ padding: 10, borderRadius: 10, background: 'var(--ap5-fill-2)', fontSize: 12 }}>
                  <strong>Fact-Sheet ({(factSheet.sources || []).length} kaynak)</strong>
                  {(factSheet.sources || []).map((s: any, idx: number) => (
                    <div key={idx} style={{ marginTop: 4, color: 'var(--ap5-label-2)' }}>• {s.title}: {s.snippet?.slice(0, 120)}</div>
                  ))}
                  {(factSheet.grounding_warnings || []).map((w: string, idx: number) => (
                    <div key={idx} style={{ marginTop: 4, color: 'var(--ap5-orange)' }}>⚠ {w}</div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>

        {/* RIGHT COLUMN: ACTIVE SCRIPTDRAFT PREVIEW + ONE-CLICK "ÜRETİME AKTAR" + VAULT */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          {activeDraft ? (
            <div className="ap5-card" style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 10 }} data-testid="active-script-draft-card">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
                <div>
                  <div style={{ fontWeight: 700, fontSize: 14.5 }}>{activeDraft.title}</div>
                  <div style={{ fontSize: 11.5, color: 'var(--ap5-label-2)', marginTop: 2 }}>
                    {activeDraft.target_duration_sec} sn · {(activeDraft.scenes || []).length} sahne · AI: {activeDraft.ai_provider_used}
                  </div>
                </div>
                <div style={{ display: 'flex', gap: 6, flexShrink: 0 }}>
                  {(activeDraft.ai_provider_used === 'offline_template' || activeDraft.ai_provider_used === 'manual_skeleton') && (
                    <span
                      style={{
                        fontSize: 10.5,
                        padding: '3px 8px',
                        borderRadius: 999,
                        background: 'rgba(255,159,10,0.16)',
                        color: 'var(--ap5-orange)',
                        fontWeight: 650,
                        alignSelf: 'center',
                      }}
                      title="Bu taslak canlı Yönetmen AI olmadan iskelet olarak üretilmiştir"
                    >
                      İskelet Taslak
                    </span>
                  )}
                  {editingDraft ? (
                    <button
                      type="button"
                      data-testid="btn-save-draft-edit"
                      className="ap5-btn"
                      disabled={busy}
                      onClick={() => void handleSaveEditedDraft()}
                    >
                      <Save size={13} /> Kaydet
                    </button>
                  ) : (
                    <button
                      type="button"
                      data-testid="btn-edit-draft"
                      className="ap5-btn"
                      onClick={startEditingActiveDraft}
                    >
                      <Edit3 size={13} /> Düzenle
                    </button>
                  )}
                  <button
                    type="button"
                    data-testid="btn-transfer-to-production"
                    className="ap5-btn primary"
                    onClick={() => onTransferToProduction(activeDraft)}
                  >
                    Üretime Aktar <ArrowRight size={13} />
                  </button>
                </div>
              </div>

              {editingDraft ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <div>
                    <label className="vf4-label">Senaryo Başlığı</label>
                    <input className="vf4-input" value={editTitle} onChange={(e) => setEditTitle(e.target.value)} />
                  </div>
                  <div>
                    <label className="vf4-label">3 sn Kanca</label>
                    <input className="vf4-input" value={editHook} onChange={(e) => setEditHook(e.target.value)} />
                  </div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 240, overflowY: 'auto' }}>
                    {editScenes.map((sc: any, i: number) => (
                      <div key={i} style={{ padding: 8, borderRadius: 8, border: '0.5px solid var(--ap5-sep)', fontSize: 12, display: 'flex', flexDirection: 'column', gap: 4 }}>
                        <div style={{ fontWeight: 600 }}>Sahne {i + 1}</div>
                        <textarea
                          className="vf4-input"
                          rows={2}
                          value={sc.narration_segment || ''}
                          onChange={(e) =>
                            setEditScenes((prev) =>
                              prev.map((item, idx) => (idx === i ? { ...item, narration_segment: e.target.value } : item)),
                            )
                          }
                        />
                        <input
                          className="vf4-input"
                          style={{ fontSize: 11.5 }}
                          placeholder="Görsel hareket komutu (EN)"
                          value={sc.visual_action || ''}
                          onChange={(e) =>
                            setEditScenes((prev) =>
                              prev.map((item, idx) => (idx === i ? { ...item, visual_action: e.target.value } : item)),
                            )
                          }
                        />
                      </div>
                    ))}
                  </div>
                </div>
              ) : (
                <>
                  {activeDraft.hook_3s && (
                    <div style={{ padding: '8px 10px', borderRadius: 8, background: 'var(--ap5-fill-2)', fontSize: 12 }}>
                      <strong>3 sn Kanca:</strong> {activeDraft.hook_3s}
                    </div>
                  )}

                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 240, overflowY: 'auto' }}>
                    {(activeDraft.scenes || []).map((sc: any, i: number) => (
                      <div key={i} style={{ padding: 8, borderRadius: 8, border: '0.5px solid var(--ap5-sep)', fontSize: 12 }}>
                        <div style={{ fontWeight: 600 }}>Sahne {i + 1} ({sc.duration_sec}s · SFX: {sc.sfx_cue})</div>
                        <div style={{ marginTop: 2 }}>{sc.narration_segment}</div>
                        <div style={{ fontSize: 11, color: 'var(--ap5-label-2)', marginTop: 2 }}>Görsel: {sc.visual_action}</div>
                      </div>
                    ))}
                  </div>
                </>
              )}

              {/* Interactive Choice Tree Controls */}
              {activeDraft.interactive_tree && (
                <div style={{ padding: 10, borderRadius: 10, background: 'var(--ap5-fill-2)', display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <div style={{ fontWeight: 650, fontSize: 12.5 }}>Seçim Ağacı (Derinlik {activeDraft.interactive_tree.depth || 1}) · {activeDraft.interactive_tree.voting_question}</div>
                  {(activeDraft.interactive_tree.choices || []).map((ch: any) => (
                    <div key={ch.key} style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12 }}>
                      <strong style={{ width: 20 }}>{ch.key}:</strong>
                      <span style={{ flex: 1 }}>{ch.label}</span>
                      <input
                        type="number"
                        min={0}
                        className="vf4-input"
                        style={{ width: 64, height: 26, fontSize: 11.5 }}
                        placeholder="Oy"
                        value={voteDraft[ch.key] ?? ch.vote_count ?? 0}
                        onChange={(e) => setVoteDraft((p) => ({ ...p, [ch.key]: Number(e.target.value) || 0 }))}
                      />
                      <button type="button" className="ap5-btn" style={{ height: 26, fontSize: 11.5 }} disabled={busy} onClick={() => void handleContinueInteractive(ch.key)}>
                        Devam Yaz →
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : (
            <div className="ap5-card" style={{ padding: 20, textAlign: 'center', color: 'var(--ap5-label-2)', fontSize: 12.5 }}>
              Soldaki panelden araştırma yapıp senaryo oluşturun veya aşağıdaki Senaryo Kasasından bir taslak seçin.
            </div>
          )}

          {/* Shared ScriptDraft Vault */}
          <div className="ap5-card" style={{ padding: 14 }}>
            <div style={{ fontWeight: 650, fontSize: 13, marginBottom: 8 }}>Senaryo Kasası ({drafts.length} kayıt)</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 220, overflowY: 'auto' }}>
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
                    background: activeDraft?.id === d.id ? 'var(--ap5-fill)' : 'transparent',
                    border: '0.5px solid var(--ap5-sep)',
                  }}
                >
                  <button
                    type="button"
                    style={{ border: 0, background: 'transparent', color: 'inherit', textAlign: 'left', flex: 1, cursor: 'pointer', padding: 0 }}
                    onClick={() => setActiveDraft(d)}
                  >
                    <div style={{ fontWeight: 600, fontSize: 12.2 }}>{d.title}</div>
                    <div style={{ fontSize: 11, color: 'var(--ap5-label-2)' }}>
                      {d.sub_genre || d.room_type} · {d.target_duration_sec}s · {d.status === 'sent_to_production' ? 'Üretime Aktarıldı' : 'Hazır'}
                    </div>
                  </button>
                  <button type="button" className="ap5-btn primary" style={{ height: 26, fontSize: 11 }} onClick={() => onTransferToProduction(d)}>
                    Üretime Aktar
                  </button>
                  <button type="button" className="ap5-icon-btn" onClick={() => void handleDeleteDraft(d.id)} aria-label="Sil">
                    <Trash2 size={13} />
                  </button>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
