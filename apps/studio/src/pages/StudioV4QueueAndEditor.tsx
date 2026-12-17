import React, { useCallback, useEffect, useState } from 'react';
import {
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  CheckCircle2,
  Circle,
  Clock,
  FolderOpen,
  Layers,
  Loader2,
  Pause,
  Play,
  Plus,
  Redo2,
  RefreshCw,
  Scissors,
  ShieldCheck,
  Sparkles,
  Trash2,
  Undo2,
  Volume2,
  XCircle,
} from 'lucide-react';
import { api } from '../lib/api';

function fmtDuration(sec?: number | null): string {
  if (!sec || !Number.isFinite(sec)) return '00:00';
  const total = Math.max(0, Math.round(sec));
  return `${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`;
}

/* ==========================================================================
   ÜRETİM KUYRUĞU (EXACT 02.PNG TOP-RIGHT — P0-1 UNIFIED PERSISTENT QUEUE)
   ========================================================================== */
export const ProductionQueueV4View: React.FC<{
  initialJobId?: string | null;
  onOpenEditor: (projectRef: string) => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ initialJobId, onOpenEditor, notify }) => {
  const [jobs, setJobs] = useState<any[]>([]);
  const [summary, setSummary] = useState<any>({ active_running: 0, queued: 0, max_gpu_workers: 1 });
  const [selectedId, setSelectedId] = useState<string | null>(initialJobId || null);
  const [detail, setDetail] = useState<any | null>(null);
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [loading, setLoading] = useState(true);

  const loadJobs = useCallback(async () => {
    try {
      const res = await api.getJobs(statusFilter === 'ALL' ? undefined : statusFilter);
      const list = res.data || [];
      setJobs(list);
      if (res.summary) setSummary(res.summary);
      setSelectedId((prev) => {
        if (initialJobId && list.some((j: any) => j.id === initialJobId)) return initialJobId;
        if (prev && list.some((j: any) => j.id === prev)) return prev;
        return list[0]?.id || null;
      });
    } finally {
      setLoading(false);
    }
  }, [statusFilter, initialJobId]);

  useEffect(() => {
    loadJobs();
    const t = window.setInterval(loadJobs, 3000);
    return () => window.clearInterval(t);
  }, [loadJobs]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    let active = true;
    api
      .getJobDetail(selectedId)
      .then((d) => {
        if (active) setDetail(d);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [selectedId, jobs]);

  const act = async (fn: () => Promise<any>, okMsg: string) => {
    try {
      await fn();
      notify(okMsg, 'ok');
      await loadJobs();
    } catch (err: any) {
      notify(err?.message || 'İşlem başarısız', 'error');
    }
  };

  const openFolder = async (jobId: string) => {
    try {
      const res = await api.openJobFolder(jobId);
      notify(`Çıktı klasörü doğrulandı: ${res.output_dir}`, 'info');
    } catch (err: any) {
      notify(err?.message || 'Çıktı klasörü henüz yok', 'error');
    }
  };

  return (
    <div className="vf4-page" data-testid="vf4-queue-view">
      <div className="vf4-page-header">
        <div>
          <h1 className="vf4-page-title">Üretim kuyruğu</h1>
          <p className="vf4-page-sub">
            Oluşturulan videoların canlı üretim sürecini takip et · Tekil GPU çalışanı ({summary.active_running}/{summary.max_gpu_workers} aktif · {summary.queued} sırada)
          </p>
        </div>
        <div className="vf4-pill-bar">
          {[
            ['ALL', 'Tümü'],
            ['RUNNING', 'Üretiliyor'],
            ['QUEUED', 'Sırada'],
            ['SUCCEEDED', 'Tamamlandı'],
            ['FAILED', 'Başarısız'],
            ['CANCELLED', 'İptal'],
          ].map(([k, lbl]) => (
            <button key={k} type="button" className={`vf4-pill ${statusFilter === k ? 'active' : ''}`} onClick={() => setStatusFilter(k)}>
              {lbl}
            </button>
          ))}
        </div>
      </div>

      <div className="vf4-split-queue">
        {/* LEFT LIST OF JOBS */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {loading ? (
            <div className="vf4-glass-card">Kuyruk yükleniyor...</div>
          ) : jobs.length === 0 ? (
            <div className="vf4-glass-card" style={{ color: 'var(--vf4-ink-2)' }}>
              Bu filtrede henüz üretim işi yok.
            </div>
          ) : (
            jobs.map((j) => {
              const isSel = selectedId === j.id;
              return (
                <div
                  key={j.id}
                  data-testid={`queue-job-${j.id}`}
                  className={`vf4-selectable-row ${isSel ? 'selected' : ''}`}
                  onClick={() => setSelectedId(j.id)}
                  role="button"
                  tabIndex={0}
                  onKeyDown={(e) => e.key === 'Enter' && setSelectedId(j.id)}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
                    {j.thumbnail_url ? (
                      <img src={j.thumbnail_url} alt="" className="vf4-queue-thumb" />
                    ) : (
                      <div
                        className="vf4-queue-thumb"
                        style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--vf4-ice)', fontWeight: 700, fontSize: '0.78rem' }}
                      >
                        {j.queue_position ? `#${j.queue_position}` : j.job_type === 'story_episode' ? 'HİK' : '3B'}
                      </div>
                    )}
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                        <strong style={{ fontSize: '0.96rem', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{j.title}</strong>
                        <span style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)', fontVariantNumeric: 'tabular-nums' }}>
                          {Math.round(j.progress_pct || 0)}%
                        </span>
                      </div>
                      <div style={{ fontSize: '0.8rem', color: 'var(--vf4-ink-2)', marginTop: 3 }}>
                        {j.status_label_tr} · {j.current_stage} · Öncelik {j.priority}
                      </div>
                      <div className="vf4-progress-track" style={{ marginTop: 8 }}>
                        <div className="vf4-progress-fill" style={{ width: `${Math.min(100, j.progress_pct || 0)}%` }} />
                      </div>
                    </div>
                  </div>
                </div>
              );
            })
          )}
        </div>

        {/* RIGHT INSPECTOR PANEL (EXACT 02.PNG TOP-RIGHT CHECKLIST) */}
        <aside className="vf4-glass-card" aria-label="İş detayları" data-testid="queue-detail-panel">
          {!detail ? (
            <div style={{ color: 'var(--vf4-ink-2)' }}>Detayları görmek için soldan bir üretim işi seçin.</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              <div style={{ display: 'flex', gap: 14, alignItems: 'center' }}>
                {detail.thumbnail_url ? (
                  <img src={detail.thumbnail_url} alt="" className="vf4-queue-thumb" style={{ width: 84, height: 58 }} />
                ) : (
                  <div className="vf4-queue-thumb" style={{ width: 84, height: 58, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--vf4-amber)', fontWeight: 700 }}>
                    3B
                  </div>
                )}
                <div style={{ flex: 1, minWidth: 0 }}>
                  <h2 style={{ margin: 0, fontSize: '1.2rem' }}>{detail.title}</h2>
                  <div style={{ fontSize: '0.84rem', color: 'var(--vf4-ink-2)', marginTop: 3 }}>
                    {detail.status_label_tr} · İş #{detail.id.slice(0, 8)} {detail.eta_seconds != null ? `· Tahmini ${Math.round(detail.eta_seconds)} sn` : ''}
                  </div>
                </div>
              </div>

              {/* LARGE ICE-BLUE PROGRESS PILL (02.PNG) */}
              <div
                style={{
                  borderRadius: 999,
                  border: '1px solid var(--vf4-amber-ring)',
                  background: 'rgba(8, 10, 15, 0.72)',
                  padding: '4px',
                  position: 'relative',
                  overflow: 'hidden',
                }}
              >
                <div
                  style={{
                    height: 30,
                    borderRadius: 999,
                    width: `${Math.max(12, Math.min(100, detail.progress_pct || 0))}%`,
                    background: 'linear-gradient(90deg, rgba(229,169,76,0.28) 0%, #58b8eb 52%, #8ed8f8 100%)',
                    transition: 'width 320ms ease',
                  }}
                />
                <div
                  style={{
                    position: 'absolute',
                    inset: 0,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    padding: '0 16px',
                    fontSize: '0.84rem',
                    fontWeight: 700,
                  }}
                >
                  <span>Üretim</span>
                  <span>{Math.round(detail.progress_pct || 0)}%</span>
                </div>
              </div>

              {/* 5-STEP TURKISH STAGE CHECKLIST (EXACT 02.PNG) */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {(detail.stage_steps || []).map((st: any) => (
                  <div key={st.key} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '4px 2px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                      {st.state === 'completed' ? (
                        <CheckCircle2 size={18} color="var(--vf4-ok)" aria-hidden="true" />
                      ) : st.state === 'active' ? (
                        <Loader2 size={18} color="var(--vf4-amber)" aria-hidden="true" />
                      ) : st.state === 'failed' ? (
                        <XCircle size={18} color="var(--vf4-danger)" aria-hidden="true" />
                      ) : (
                        <Circle size={18} color="var(--vf4-ink-muted)" aria-hidden="true" />
                      )}
                      <span style={{ fontWeight: st.state === 'active' ? 650 : 500, color: st.state === 'pending' ? 'var(--vf4-ink-muted)' : 'var(--vf4-ink)' }}>
                        {st.label}
                      </span>
                    </div>
                    <span style={{ fontSize: '0.82rem', color: st.state === 'completed' ? 'var(--vf4-ok)' : st.state === 'active' ? 'var(--vf4-amber)' : 'var(--vf4-ink-muted)' }}>
                      {st.state_label_tr}
                    </span>
                  </div>
                ))}
              </div>

              {/* PLAYABLE VIDEO OR HONEST MISSING-OUTPUT REASON */}
              {detail.has_playable_video ? (
                <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                  <button
                    type="button"
                    className="vf4-btn-primary sm"
                    data-testid="queue-open-video-btn"
                    onClick={() => onOpenEditor(detail.bundle_id || detail.project_id)}
                  >
                    <Play size={14} fill="currentColor" aria-hidden="true" /> Videoyu ve Sahne Editörünü Aç
                  </button>
                  <button type="button" className="vf4-btn-glass sm" onClick={() => openFolder(detail.id)}>
                    <FolderOpen size={14} aria-hidden="true" /> Klasör Yolu
                  </button>
                </div>
              ) : (
                <div
                  style={{
                    borderRadius: 12,
                    border: '1px solid var(--vf4-border)',
                    background: 'rgba(255,255,255,0.03)',
                    padding: '10px 12px',
                    fontSize: '0.83rem',
                  }}
                >
                  <strong style={{ color: 'var(--vf4-amber)' }}>{detail.missing_output_reason || 'Çıktı bekleniyor'}</strong>
                  {detail.next_action_tr && <div style={{ color: 'var(--vf4-ink-2)', marginTop: 4 }}>{detail.next_action_tr}</div>}
                </div>
              )}

              {/* JOB CONTROLS: PAUSE / RESUME / PRIORITY / CANCEL / RETRY */}
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                {['QUEUED', 'RUNNING', 'LEASED'].includes(detail.status) && (
                  <button type="button" className="vf4-btn-glass sm" onClick={() => act(() => api.pauseJob(detail.id), 'Duraklatıldı.')}>
                    <Pause size={13} /> Duraklat
                  </button>
                )}
                {detail.status === 'PAUSED' && (
                  <button type="button" className="vf4-btn-primary sm" onClick={() => act(() => api.resumeJob(detail.id), 'Yeniden sıraya alındı.')}>
                    <Play size={13} /> Devam ettir
                  </button>
                )}
                {detail.status === 'QUEUED' && (
                  <>
                    <button
                      type="button"
                      className="vf4-btn-glass sm"
                      onClick={() => act(() => api.updateJobPriority(detail.id, Math.min(100, (detail.priority || 50) + 15)), 'Öncelik artırıldı.')}
                    >
                      <ArrowUp size={13} /> Öncelik +
                    </button>
                    <button
                      type="button"
                      className="vf4-btn-glass sm"
                      onClick={() => act(() => api.updateJobPriority(detail.id, Math.max(1, (detail.priority || 50) - 15)), 'Öncelik azaltıldı.')}
                    >
                      <ArrowDown size={13} /> Öncelik -
                    </button>
                  </>
                )}
                {['FAILED', 'CANCELLED'].includes(detail.status) && (
                  <button type="button" className="vf4-btn-primary sm" onClick={() => act(() => api.retryJob(detail.id), 'Yeniden sıraya alındı.')}>
                    <RefreshCw size={13} /> Yeniden dene
                  </button>
                )}
                {!['SUCCEEDED', 'CANCELLED', 'FAILED'].includes(detail.status) && (
                  <button type="button" className="vf4-btn-glass sm" onClick={() => act(() => api.cancelJob(detail.id), 'İptal istendi.')}>
                    <XCircle size={13} /> İptal et
                  </button>
                )}
              </div>

              {/* REAL LOG STREAM */}
              {Array.isArray(detail.logs) && detail.logs.length > 0 && (
                <div style={{ borderTop: '1px solid var(--vf4-border)', paddingTop: 10 }}>
                  <div style={{ fontSize: '0.78rem', fontWeight: 650, color: 'var(--vf4-ink-2)', marginBottom: 6 }}>İş Günlüğü</div>
                  <div style={{ maxHeight: 150, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 5, fontSize: '0.76rem' }}>
                    {detail.logs.slice(-8).map((lg: any) => (
                      <div key={lg.id} style={{ color: 'var(--vf4-ink-2)' }}>
                        <span style={{ color: 'var(--vf4-ice)' }}>[{lg.stage || lg.event_type}]</span> {lg.message}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </aside>
      </div>
    </div>
  );
};

/* ==========================================================================
   SAHNE EDİTÖRÜ (EXACT 02.PNG BOTTOM-LEFT — SINGLE + STORY + UPLOAD + DRAFT)
   ========================================================================== */
export const UnifiedSceneEditorV4View: React.FC<{
  projectRef: string;
  onBack: () => void;
  onJobQueued: (jobId: string) => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ projectRef, onBack, onJobQueued, notify }) => {
  const [project, setProject] = useState<any | null>(null);
  const [scenes, setScenes] = useState<any[]>([]);
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [rightTab, setRightTab] = useState<'script' | 'voice'>('script');
  const [saving, setSaving] = useState(false);
  const [qc7, setQc7] = useState<any | null>(null);
  const [previewAudioUrl, setPreviewAudioUrl] = useState<string | null>(null);
  const [synthBusy, setSynthBusy] = useState(false);
  const [voiceProfiles, setVoiceProfiles] = useState<any[]>([]);
  const [selectedVoiceEngine, setSelectedVoiceEngine] = useState<string>('voxcpm2');
  const [selectedVoiceProfileId, setSelectedVoiceProfileId] = useState<string>('');
  const [diffResult, setDiffResult] = useState<any | null>(null);

  const loadEditor = useCallback(async () => {
    try {
      const [pRes, vRes, dRes] = await Promise.allSettled([
        api.getEditorProject(projectRef),
        api.listVoiceClones(),
        api.getProductionDefaults(),
      ]);
      if (pRes.status === 'fulfilled') {
        setProject(pRes.value);
        setScenes(pRes.value.scenes || []);
      }
      if (vRes.status === 'fulfilled') {
        const rawClones = vRes.value.profiles || vRes.value.clones || vRes.value.data || [];
        setVoiceProfiles(
          rawClones.filter(
            (p: any) =>
              !p.revoked_at &&
              !p.revoked &&
              p.consent_confirmed !== false &&
              (p.engine_name === 'voxcpm2' || p.source_kind === 'voice_design'),
          ),
        );
      }
      if (dRes.status === 'fulfilled' && dRes.value?.defaults) {
        setSelectedVoiceEngine('voxcpm2');
        setSelectedVoiceProfileId(dRes.value.defaults.voice_profile_id || '');
      }
    } catch (err: any) {
      notify(err?.message || 'Proje editörde açılamadı', 'error');
    }
  }, [projectRef, notify]);

  useEffect(() => {
    loadEditor();
  }, [loadEditor]);

  const activeScenes = scenes.filter((s) => !s.deleted);
  const currentScene = activeScenes[selectedIdx] || activeScenes[0] || null;

  const persistScenes = async (nextScenes: any[], note = 'Otomatik taslak', snapshot = false) => {
    setSaving(true);
    try {
      const updated = await api.saveEditorProject(projectRef, {
        title: project?.title,
        subtitle: project?.subtitle,
        director_style: project?.director_style,
        scenes: nextScenes,
        note,
        create_version_snapshot: snapshot,
      });
      setProject(updated);
      setScenes(updated.scenes || nextScenes);
      if (snapshot) notify('Yeni sürüm anlık görüntüsü kaydedildi.', 'ok');
    } catch (err: any) {
      notify(err?.message || 'Kaydedilemedi', 'error');
    } finally {
      setSaving(false);
    }
  };

  const updateCurrentScene = (patch: Record<string, unknown>) => {
    if (!currentScene) return;
    setScenes((prev) => prev.map((s) => (s.shot_id === currentScene.shot_id ? { ...s, ...patch } : s)));
  };

  const handleAddScene = () => {
    const next = [
      ...scenes,
      {
        shot_id: `sc_new_${Date.now().toString(36).slice(-4)}`,
        scene_id: `scene_${scenes.length + 1}`,
        shot_index: scenes.length + 1,
        environment_key: currentScene?.environment_key || 'tech_editorial_stage',
        framing: 'medium_character',
        camera_motion: 'slow_push_in',
        lighting_preset: 'editorial_ice_amber',
        speaker: 'narrator_tr',
        emotion: 'merak',
        speed: 1.0,
        pause_ms: 250,
        emphasis: '',
        diegetic_label: 'YENİ SAHNE',
        diegetic_metric: '',
        dialogue_text: 'Yeni sahne anlatım metnini buraya yazabilirsiniz.',
        duration_sec: 6.0,
        deleted: false,
      },
    ];
    persistScenes(next, 'Yeni sahne eklendi');
  };

  const handleMoveScene = (dir: -1 | 1) => {
    if (!currentScene) return;
    const realIdx = scenes.findIndex((s) => s.shot_id === currentScene.shot_id);
    const swapIdx = realIdx + dir;
    if (realIdx < 0 || swapIdx < 0 || swapIdx >= scenes.length) return;
    const copy = [...scenes];
    [copy[realIdx], copy[swapIdx]] = [copy[swapIdx], copy[realIdx]];
    setSelectedIdx(Math.max(0, Math.min(activeScenes.length - 1, selectedIdx + dir)));
    persistScenes(copy, 'Sahne sırası güncellendi');
  };

  const handleSoftDeleteScene = () => {
    if (!currentScene || activeScenes.length <= 1) {
      notify('En az bir aktif sahne kalmalıdır.', 'info');
      return;
    }
    const next = scenes.map((s) => (s.shot_id === currentScene.shot_id ? { ...s, deleted: true } : s));
    setSelectedIdx(0);
    persistScenes(next, 'Sahne geçici silindi');
  };

  const handleSplit = async () => {
    if (!currentScene) return;
    try {
      const updated = await api.splitEditorScene(projectRef, currentScene.shot_id);
      setProject(updated);
      setScenes(updated.scenes || []);
      notify('Sahne iki parçaya bölündü.', 'ok');
    } catch (err: any) {
      notify(err?.message || 'Sahne bölünemedi', 'error');
    }
  };

  const handleUndo = async () => {
    try {
      const updated = await api.undoEditorProject(projectRef);
      setProject(updated);
      setScenes(updated.scenes || []);
      notify('Son değişiklik geri alındı.', 'info');
    } catch (err: any) {
      notify(err?.message || 'Geri alınacak adım yok', 'info');
    }
  };

  const handleRedo = async () => {
    try {
      const updated = await api.redoEditorProject(projectRef);
      setProject(updated);
      setScenes(updated.scenes || []);
      notify('Değişiklik yinelendi.', 'info');
    } catch (err: any) {
      notify(err?.message || 'Yinelenecek adım yok', 'info');
    }
  };

  const handleSynthesizeSentence = async () => {
    if (!currentScene?.dialogue_text) return;
    setSynthBusy(true);
    try {
      const res = await api.resynthesizeSentence({
        text: currentScene.dialogue_text,
        engine: 'voxcpm2',
        voice_profile_id: selectedVoiceProfileId || null,
        emotion: currentScene.emotion || 'merak',
        speed: currentScene.speed || 1.0,
        pause_after_ms: currentScene.pause_ms || 250,
        emphasis_words: currentScene.emphasis ? String(currentScene.emphasis).split(',').map((w) => w.trim()).filter(Boolean) : [],
      });
      setPreviewAudioUrl(res.audio_url);
      notify(`Cümle yerel olarak seslendirildi (${res.duration_sec} sn).`, 'ok');
    } catch (err: any) {
      notify(err?.message || 'Seslendirme hatası', 'error');
    } finally {
      setSynthBusy(false);
    }
  };

  const handleRerenderSingleScene = async () => {
    if (!currentScene) return;
    await persistScenes(scenes, 'Tek sahne revizyonu', true);
    try {
      const res = await api.rerenderEditorScene(projectRef, {
        shot_id: currentScene.shot_id,
        profile: 'final',
        voice_engine: 'voxcpm2',
        voice_profile_id: selectedVoiceProfileId || null,
      });
      notify('Tek sahne yeniden üretimi sıraya alındı · Değişmeyen sahneler korunur.', 'ok');
      onJobQueued(res.job_id);
    } catch (err: any) {
      notify(err?.message || 'Sıraya alınamadı', 'error');
    }
  };

  const handleRunQC7 = async () => {
    try {
      const res = await api.analyzeQC7({
        bundle_id: project?.bundle_id || undefined,
        episode_id: project?.episode_id || undefined,
      });
      setQc7(res);
    } catch (err: any) {
      notify(err?.message || 'QC analizi başarısız', 'error');
    }
  };

  const handleCompareVersions = async () => {
    const vers = project?.versions || [];
    if (vers.length < 2) {
      notify('Karşılaştırmak için önce en az 2 sürüm anlık görüntüsü kaydedin.', 'info');
      return;
    }
    const vB = vers[vers.length - 1].version;
    const vA = vers[vers.length - 2].version;
    const res = await api.compareEditorVersions(projectRef, vA, vB);
    setDiffResult(res);
  };

  // Compute cumulative timecodes for scenes
  let cursor = 0;
  const timedScenes = activeScenes.map((s) => {
    const start = cursor;
    const dur = Number(s.duration_sec || 6);
    cursor += dur;
    return { ...s, _start: start, _end: cursor };
  });

  if (!project) {
    return (
      <div className="vf4-page">
        <div className="vf4-glass-card">Sahne editörü yükleniyor...</div>
      </div>
    );
  }

  return (
    <div className="vf4-page" data-testid="vf4-editor-view">
      <div className="vf4-page-header">
        <div>
          <button type="button" className="vf4-link-btn" onClick={onBack} style={{ paddingLeft: 0, marginBottom: 4 }}>
            <ArrowLeft size={15} /> Geri dön
          </button>
          <h1 className="vf4-page-title">Sahne editörü · {project.title}</h1>
          <p className="vf4-page-sub">
            Senaryoyu, sesi ve sahneleri tek yerde düzenle · {project.source_kind} · {saving ? 'Kaydediliyor...' : 'Taslak güncel'}
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button type="button" className="vf4-btn-glass sm" onClick={handleUndo} disabled={!project.undo_depth} title="Geri al">
            <Undo2 size={14} /> Geri al
          </button>
          <button type="button" className="vf4-btn-glass sm" onClick={handleRedo} disabled={!project.redo_depth} title="Yinele">
            <Redo2 size={14} /> Yinele
          </button>
          <button type="button" className="vf4-btn-glass sm" onClick={() => persistScenes(scenes, 'Manuel sürüm kaydı', true)}>
            Sürüm Kaydet (v{(project.versions?.length || 1) + 1})
          </button>
          <button type="button" className="vf4-btn-glass sm" onClick={handleCompareVersions}>
            Sürüm Farkı
          </button>
          <button type="button" className="vf4-btn-glass sm" onClick={handleRunQC7} data-testid="editor-qc7-btn">
            <ShieldCheck size={14} /> 7 Ağırlıklı QC
          </button>
          <button type="button" className="vf4-btn-primary sm" onClick={handleRerenderSingleScene}>
            <Sparkles size={14} /> Tek Sahne Üret
          </button>
        </div>
      </div>

      {/* 3-COLUMN 02.PNG BOTTOM-LEFT EDITOR */}
      <div className="vf4-editor-grid">
        {/* LEFT: SCENES COLUMN */}
        <div className="vf4-glass-card" style={{ padding: 14, display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <strong style={{ fontSize: '0.92rem' }}>Sahneler ({timedScenes.length})</strong>
            <div style={{ display: 'flex', gap: 4 }}>
              <button type="button" className="vf4-icon-circle" style={{ width: 26, height: 26 }} onClick={() => handleMoveScene(-1)} aria-label="Sahneyi yukarı taşı">
                <ArrowUp size={13} />
              </button>
              <button type="button" className="vf4-icon-circle" style={{ width: 26, height: 26 }} onClick={() => handleMoveScene(1)} aria-label="Sahneyi aşağı taşı">
                <ArrowDown size={13} />
              </button>
            </div>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 380, overflowY: 'auto' }}>
            {timedScenes.map((sc, idx) => (
              <button
                key={sc.shot_id}
                type="button"
                className={`vf4-scene-thumb-btn ${idx === selectedIdx ? 'active' : ''}`}
                onClick={() => setSelectedIdx(idx)}
              >
                <div
                  style={{
                    height: 48,
                    borderRadius: 8,
                    background: 'linear-gradient(135deg, #1b2434 0%, #0e121c 100%)',
                    overflow: 'hidden',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    fontSize: '0.7rem',
                    color: 'var(--vf4-amber)',
                    fontWeight: 700,
                  }}
                >
                  {sc.poster_url ? <img src={sc.poster_url} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover' }} /> : `S${idx + 1}`}
                </div>
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontSize: '0.76rem', fontVariantNumeric: 'tabular-nums', color: 'var(--vf4-ink)' }}>
                    {Math.floor(sc._start / 60)}:{String(Math.round(sc._start % 60)).padStart(2, '0')} – {Math.floor(sc._end / 60)}:{String(Math.round(sc._end % 60)).padStart(2, '0')}
                  </div>
                  <div style={{ fontSize: '0.72rem', color: 'var(--vf4-ink-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {sc.diegetic_label || sc.environment_key}
                  </div>
                </div>
              </button>
            ))}
          </div>

          <div style={{ display: 'flex', gap: 6, marginTop: 'auto' }}>
            <button type="button" className="vf4-btn-glass sm" style={{ flex: 1 }} onClick={handleAddScene}>
              <Plus size={13} /> Sahne ekle
            </button>
            <button type="button" className="vf4-icon-circle" style={{ border: '1px solid var(--vf4-border)', width: 34, height: 34 }} onClick={handleSplit} aria-label="Sahneyi böl" title="Sahneyi böl">
              <Scissors size={13} />
            </button>
            <button type="button" className="vf4-icon-circle" style={{ border: '1px solid var(--vf4-border)', width: 34, height: 34 }} onClick={handleSoftDeleteScene} aria-label="Sahneyi sil" title="Geçici sil">
              <Trash2 size={13} />
            </button>
          </div>
        </div>

        {/* CENTER: CINEMA MONITOR */}
        <div className="vf4-glass-card" style={{ padding: 14, display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div
            style={{
              position: 'relative',
              width: '100%',
              minHeight: 360,
              borderRadius: 14,
              overflow: 'hidden',
              background: '#050609',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              border: '1px solid var(--vf4-border)',
            }}
          >
            {project.video_url ? (
              <video
                src={project.video_url}
                poster={project.cover_url || undefined}
                controls
                playsInline
                style={{ width: '100%', maxHeight: 420, objectFit: 'contain' }}
              />
            ) : (
              <div style={{ textAlign: 'center', padding: 28 }}>
                <Layers size={34} color="var(--vf4-amber)" />
                <div style={{ marginTop: 10, fontWeight: 650 }}>Taslak Sahne Önizlemesi</div>
                <p style={{ color: 'var(--vf4-ink-2)', fontSize: '0.86rem', maxWidth: 360 }}>
                  {currentScene?.dialogue_text || 'Sahne metnini düzenleyip "Tek Sahne Üret" ile gerçek 3B video oluşturabilirsiniz.'}
                </p>
              </div>
            )}
          </div>
          {project.provenance?.domain && (
            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', fontSize: '0.78rem', color: 'var(--vf4-ink-muted)' }}>
              <span>Alan: <strong style={{ color: 'var(--vf4-ink)' }}>{project.provenance.domain}</strong></span>
              <span>Yönetmen: <strong style={{ color: 'var(--vf4-ink)' }}>{project.director_style}</strong></span>
              <span>Çözünürlük: <strong style={{ color: 'var(--vf4-ink)' }}>{project.resolution || '1080x1920'}</strong></span>
            </div>
          )}
        </div>

        {/* RIGHT: SENARYO / SES TABS (EXACT 02.PNG BOTTOM-LEFT RIGHT PANEL) */}
        <aside className="vf4-glass-card" style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6, background: 'rgba(255,255,255,0.04)', padding: 4, borderRadius: 12 }}>
            <button
              type="button"
              className={`vf4-pill ${rightTab === 'script' ? 'active' : ''}`}
              style={{ justifyContent: 'center', border: 0 }}
              onClick={() => setRightTab('script')}
            >
              Senaryo
            </button>
            <button
              type="button"
              className={`vf4-pill ${rightTab === 'voice' ? 'active' : ''}`}
              style={{ justifyContent: 'center', border: 0 }}
              onClick={() => setRightTab('voice')}
            >
              Ses
            </button>
          </div>

          {!currentScene ? (
            <div style={{ color: 'var(--vf4-ink-2)' }}>Sahne seçin.</div>
          ) : rightTab === 'script' ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <label style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>Sahne Metni</label>
              <textarea
                className="vf4-textarea"
                rows={5}
                value={currentScene.dialogue_text || ''}
                onChange={(e) => updateCurrentScene({ dialogue_text: e.target.value })}
              />
              <label style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>Üst Bilgi Etiketi</label>
              <input
                className="vf4-input"
                value={currentScene.diegetic_label || ''}
                onChange={(e) => updateCurrentScene({ diegetic_label: e.target.value })}
              />
              <label style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>3B Sahne Ortamı</label>
              <select
                className="vf4-select"
                value={currentScene.environment_key || 'tech_editorial_stage'}
                onChange={(e) => updateCurrentScene({ environment_key: e.target.value })}
              >
                <option value="space_eclipse_totality">Uzay · Tam Güneş Tutulması</option>
                <option value="space_eclipse_orbit">Uzay · 5.1° Yörünge Mekaniği</option>
                <option value="space_eclipse_shadow">Uzay · Dünya Üstünde Umbra Gölgesi</option>
                <option value="cinema_bio_projector">Sinema · 35mm Projeksiyon Odası</option>
                <option value="cinema_bio_stage">Sinema · Tiyatro Sahnesi & Klaket</option>
                <option value="cinema_bio_filmstrip">Sinema · 35mm Film Şeridi & Ödül</option>
                <option value="history_period_horizon">Tarih · Sisli Dönem Ufku</option>
                <option value="tech_editorial_stage">Editoryal · Koyu Stüdyo Prizması</option>
                <option value="ocean_abyss_sub">Okyanus · Derin Keşif Kapsülü</option>
                <option value="radio_room">Hikâye · Radyo İstasyonu</option>
              </select>
              <button type="button" className="vf4-btn-primary sm" onClick={() => persistScenes(scenes, 'Sahne metni güncellendi')}>
                Taslağı Kaydet
              </button>
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <label style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>Türkçe Ses Motoru</label>
              <select
                className="vf4-select"
                value={selectedVoiceEngine}
                onChange={(e) => setSelectedVoiceEngine(e.target.value)}
              >
                <option value="voxcpm2">VoxCPM2 48 kHz (Yerel GPU · Tek Ses Motoru)</option>
              </select>

              <label style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>Tasarlanan Ses Profilin</label>
              <select
                className="vf4-select"
                value={selectedVoiceProfileId}
                onChange={(e) => setSelectedVoiceProfileId(e.target.value)}
              >
                <option value="">Yerleşik Anlatıcı Sesi</option>
                {voiceProfiles.map((vp) => (
                  <option key={vp.id} value={vp.id}>
                    İzinli Sesim · {vp.display_name}
                  </option>
                ))}
              </select>

              <label style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>Duygu Tonu</label>
              <select
                className="vf4-select"
                value={currentScene.emotion || 'merak'}
                onChange={(e) => updateCurrentScene({ emotion: e.target.value })}
              >
                <option value="merak">Merak</option>
                <option value="gizem">Gizem</option>
                <option value="hayranlik">Hayranlık</option>
                <option value="enerjik_belgesel">Enerjik Belgesel</option>
                <option value="gerilim">Gerilim</option>
                <option value="sicak_samimi">Sıcak & Samimi</option>
              </select>

              <div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>
                  <span>Hız</span>
                  <span>{Number(currentScene.speed || 1.0).toFixed(2)}×</span>
                </div>
                <input
                  type="range"
                  min={0.8}
                  max={1.25}
                  step={0.05}
                  value={Number(currentScene.speed || 1.0)}
                  onChange={(e) => updateCurrentScene({ speed: Number(e.target.value) })}
                  style={{ width: '100%' }}
                />
              </div>

              <div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>
                  <span>Cümle Sonu Durak</span>
                  <span>{currentScene.pause_ms || 250} ms</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={1500}
                  step={50}
                  value={Number(currentScene.pause_ms || 250)}
                  onChange={(e) => updateCurrentScene({ pause_ms: Number(e.target.value) })}
                  style={{ width: '100%' }}
                />
              </div>

              <label style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>Vurgulanacak Kelimeler (virgülle)</label>
              <input
                className="vf4-input"
                value={currentScene.emphasis || ''}
                onChange={(e) => updateCurrentScene({ emphasis: e.target.value })}
                placeholder="Örn: beş derece, iki Oscar"
              />

              <button type="button" className="vf4-btn-primary sm" onClick={handleSynthesizeSentence} disabled={synthBusy}>
                <Volume2 size={14} /> {synthBusy ? 'Seslendiriliyor...' : 'Cümleyi Dinle'}
              </button>
              {previewAudioUrl && <audio src={previewAudioUrl} controls style={{ width: '100%', height: 36 }} />}
            </div>
          )}
        </aside>
      </div>

      {/* BOTTOM VIDEO + AUDIO TIMELINE BAR (EXACT 02.PNG BOTTOM-LEFT TIMELINE) */}
      <section className="vf4-timeline-dock" aria-label="Video ve ses zaman çizelgesi">
        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.74rem', color: 'var(--vf4-ink-muted)', fontVariantNumeric: 'tabular-nums' }}>
          <span>V1 · Sahneler ({timedScenes.length})</span>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
            <Clock size={12} /> Toplam {fmtDuration(cursor)}
          </span>
        </div>
        <div className="vf4-timeline-track">
          {timedScenes.map((sc, idx) => (
            <button
              key={sc.shot_id}
              type="button"
              className={`vf4-timeline-clip ${idx === selectedIdx ? 'active' : ''}`}
              onClick={() => setSelectedIdx(idx)}
            >
              <div style={{ fontWeight: 650 }}>S{idx + 1} · {sc.diegetic_label || sc.environment_key}</div>
              <div style={{ color: 'var(--vf4-ink-2)', fontSize: '0.72rem', marginTop: 2 }}>{sc.duration_sec} sn · {sc.emotion}</div>
            </button>
          ))}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <span style={{ fontSize: '0.72rem', color: 'var(--vf4-ice)', fontWeight: 650, width: 32 }}>A1</span>
          <div className="vf4-waveform-bar" style={{ flex: 1 }} aria-hidden="true" />
        </div>
      </section>

      {/* 7-WEIGHT QC REPORT PANEL */}
      {qc7 && (
        <section className="vf4-glass-card" data-testid="qc7-report-panel">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
            <div>
              <h3 style={{ margin: 0 }}>7 Ağırlıklı Kalite Kontrol Raporu · {qc7.weighted_total_score}/100 ({qc7.decision})</h3>
              <p style={{ margin: '4px 0 0', fontSize: '0.82rem', color: 'var(--vf4-ink-2)' }}>{qc7.disclaimer_tr}</p>
            </div>
            <button type="button" className="vf4-btn-glass sm" onClick={() => setQc7(null)}>Kapat</button>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 10 }}>
            {(qc7.dimensions || []).map((d: any) => (
              <div key={d.key} style={{ border: '1px solid var(--vf4-border)', borderRadius: 12, padding: 12 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.78rem', color: 'var(--vf4-ink-2)' }}>
                  <span>{d.label_tr}</span>
                  <span>%{d.weight_pct}</span>
                </div>
                <div style={{ fontSize: '1.25rem', fontWeight: 700, marginTop: 4, color: d.blocking ? 'var(--vf4-danger)' : d.measured ? 'var(--vf4-ice)' : 'var(--vf4-amber)' }}>
                  {d.measured ? `${d.score}` : 'Ölçülmedi'}
                </div>
                <div style={{ fontSize: '0.72rem', color: 'var(--vf4-ink-muted)', marginTop: 4 }}>{d.method}</div>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* VERSION DIFF PANEL */}
      {diffResult && (
        <section className="vf4-glass-card">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <strong>Sürüm Karşılaştırması (v{diffResult.v_a} → v{diffResult.v_b}): {diffResult.diff_count} değişiklik</strong>
            <button type="button" className="vf4-btn-glass sm" onClick={() => setDiffResult(null)}>Kapat</button>
          </div>
          <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 8 }}>
            {(diffResult.diffs || []).map((df: any, i: number) => (
              <div key={i} style={{ fontSize: '0.82rem', padding: 8, borderRadius: 10, background: 'rgba(255,255,255,0.03)' }}>
                <strong>{df.shot_id} ({df.change}):</strong> {df.before_text || '—'} → {df.after_text || '—'}
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
};
