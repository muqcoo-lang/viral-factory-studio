import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  Cpu,
  FolderOpen,
  HardDrive,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Square,
  Trash2,
  Wrench,
} from 'lucide-react';
import { api } from '../lib/api';

const STATUS_BADGE: Record<string, { label: string; cls: string }> = {
  DRAFT: { label: 'Taslak', cls: 'muted' },
  QUEUED: { label: 'Sırada', cls: 'info' },
  WAITING_PREREQ: { label: 'Önkoşul bekliyor', cls: 'warn' },
  LEASED: { label: 'Başlatılıyor', cls: 'ice' },
  RUNNING: { label: 'Çalışıyor', cls: 'ice' },
  PAUSE_REQUESTED: { label: 'Duraklatılıyor', cls: 'warn' },
  PAUSED: { label: 'Duraklatıldı', cls: 'warn' },
  RETRY_WAIT: { label: 'Yeniden deneme bekliyor', cls: 'warn' },
  CANCEL_REQUESTED: { label: 'İptal ediliyor', cls: 'danger' },
  CANCELLED: { label: 'İptal edildi', cls: 'muted' },
  FAILED: { label: 'Başarısız', cls: 'danger' },
  SUCCEEDED: { label: 'Tamamlandı', cls: 'ok' },
  BLOCKED: { label: 'Engellendi', cls: 'danger' },
};

export const QueueManagerPage: React.FC<{
  initialJobId?: string | null;
  onOpenEditor: (projectRef: string) => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ initialJobId, onOpenEditor, notify }) => {
  const [worker, setWorker] = useState<any | null>(null);
  const [jobs, setJobs] = useState<any[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(initialJobId || null);
  const [detail, setDetail] = useState<any | null>(null);
  const [filterStatus, setFilterStatus] = useState<string>('ALL');
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [disconnected, setDisconnected] = useState(false);
  const [dragId, setDragId] = useState<string | null>(null);

  const refreshAll = useCallback(async () => {
    try {
      const [ws, js] = await Promise.all([api.getWorkerStatus(), api.getJobs()]);
      setWorker(ws);
      const list = js.jobs || js.data || [];
      setJobs(list);
      setDisconnected(false);
      if (!selectedId && list.length > 0) {
        setSelectedId(list[0].id);
      }
    } catch {
      setDisconnected(true);
    }
  }, [selectedId]);

  useEffect(() => {
    if (initialJobId) setSelectedId(initialJobId);
  }, [initialJobId]);

  useEffect(() => {
    refreshAll();
    const timer = window.setInterval(refreshAll, 2500);
    return () => window.clearInterval(timer);
  }, [refreshAll]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    api.getJobDetail(selectedId).then(setDetail).catch(() => {});
  }, [selectedId, jobs]);

  const handleGlobalPauseToggle = async () => {
    setBusyAction('global_pause');
    try {
      if (worker?.queue_paused) {
        await api.resumeGlobalQueue();
        notify('Tüm üretim kuyruğu sürdürüldü.', 'ok');
      } else {
        await api.pauseGlobalQueue('Kullanıcı kuyruğu duraklattı');
        notify('Tüm kuyruk duraklatıldı (sıradaki yeni işler başlatılmayacak).', 'info');
      }
      await refreshAll();
    } catch (err: any) {
      notify(err?.message || 'Kuyruk durumu değiştirilemedi', 'error');
    } finally {
      setBusyAction(null);
    }
  };

  const handleWorkerRepair = async () => {
    setBusyAction('repair');
    try {
      await api.startOrRepairWorker();
      notify('Üretim işçisi başlatıldı / onarıldı.', 'ok');
      await refreshAll();
    } catch (err: any) {
      notify(err?.message || 'İşçi onarılamadı', 'error');
    } finally {
      setBusyAction(null);
    }
  };

  const handleClearHistory = async () => {
    setBusyAction('clear_history');
    try {
      const res = await api.clearJobHistory(true);
      notify(`${res.deleted_jobs || 0} geçmiş iş kaydı temizlendi (videolarınız korundu).`, 'ok');
      await refreshAll();
    } catch (err: any) {
      notify(err?.message || 'Geçmiş temizlenemedi', 'error');
    } finally {
      setBusyAction(null);
    }
  };

  const handleJobAction = async (jobId: string, action: 'pause' | 'resume' | 'cancel' | 'retry') => {
    setBusyAction(`${jobId}:${action}`);
    try {
      if (action === 'pause') await api.pauseJob(jobId);
      else if (action === 'resume') await api.resumeJob(jobId);
      else if (action === 'cancel') await api.cancelJob(jobId);
      else if (action === 'retry') await api.retryJob(jobId);
      notify('İş durumu güncellendi.', 'ok');
      await refreshAll();
    } catch (err: any) {
      notify(err?.message || 'İşlem başarısız', 'error');
    } finally {
      setBusyAction(null);
    }
  };

  const queuedJobs = jobs.filter((j) => j.status === 'QUEUED');

  const reorderQueued = async (nextOrderedIds: string[]) => {
    try {
      await api.reorderQueueJobs(nextOrderedIds);
      notify('Sıra güncellendi.', 'ok');
      await refreshAll();
    } catch (err: any) {
      notify(err?.message || 'Sıralama güncellenemedi', 'error');
    }
  };

  const moveQueuedJob = (jobId: string, dir: -1 | 1) => {
    const ids = queuedJobs.map((j) => j.id);
    const idx = ids.indexOf(jobId);
    const target = idx + dir;
    if (idx < 0 || target < 0 || target >= ids.length) return;
    const copy = [...ids];
    const [m] = copy.splice(idx, 1);
    copy.splice(target, 0, m);
    reorderQueued(copy);
  };

  const handleDropOnQueued = (targetId: string) => {
    if (!dragId || dragId === targetId) return;
    const ids = queuedJobs.map((j) => j.id);
    const fromIdx = ids.indexOf(dragId);
    const toIdx = ids.indexOf(targetId);
    if (fromIdx < 0 || toIdx < 0) return;
    const copy = [...ids];
    const [moved] = copy.splice(fromIdx, 1);
    copy.splice(toIdx, 0, moved);
    setDragId(null);
    reorderQueued(copy);
  };

  const visibleJobs = jobs.filter((j) => {
    if (filterStatus === 'ALL') return true;
    if (filterStatus === 'ACTIVE') return ['QUEUED', 'WAITING_PREREQ', 'LEASED', 'RUNNING', 'PAUSE_REQUESTED', 'PAUSED', 'RETRY_WAIT'].includes(j.status);
    return j.status === filterStatus;
  });

  const workerAlive = Boolean(worker?.worker_running);

  return (
    <section className="vf4-page" data-testid="page-queue">
      <div className="vf4-page-header">
        <div>
          <div className="vf4-eyebrow">TEK-SLOT GÜVENİLİR ÜRETİM KUYRUĞU (MAKS. 1 AĞIR İŞ)</div>
          <h1 className="vf4-page-title">Üretim Kuyruğu</h1>
          <p className="vf4-page-sub">
            Aynı anda makine genelinde en fazla 1 ağır video üretimi çalışır. Sosyal medya kilidi veya n8n kapalı olsa da yerel üretim bağımsız sürer.
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button
            type="button"
            data-testid="btn-global-queue-pause"
            className={worker?.queue_paused ? 'vf4-btn-primary' : 'vf4-btn-secondary'}
            disabled={busyAction === 'global_pause'}
            onClick={handleGlobalPauseToggle}
          >
            {worker?.queue_paused ? <Play size={15} /> : <Pause size={15} />}
            {worker?.queue_paused ? 'Tüm Kuyruğu Sürdür' : 'Tüm Kuyruğu Duraklat'}
          </button>
          <button
            type="button"
            className="vf4-btn-ghost"
            data-testid="btn-clear-job-history"
            disabled={busyAction === 'clear_history'}
            onClick={handleClearHistory}
            title="Yalnızca tamamlanan/iptal edilen iş kayıtlarını temizler; video dosyalarına dokunmaz"
          >
            <Trash2 size={15} /> İş Geçmişini Temizle
          </button>
          <button type="button" className="vf4-btn-ghost" onClick={refreshAll} aria-label="Yenile">
            <RefreshCw size={15} />
          </button>
        </div>
      </div>

      {/* CONNECTION LOST / AUTO RECONNECT BANNER */}
      {disconnected && (
        <div className="vf4-alert danger" role="alert" style={{ marginBottom: 14 }}>
          <AlertTriangle size={16} />
          <span>Sunucu bağlantısı geçici olarak koptu — otomatik yeniden bağlanılıyor...</span>
          <button type="button" className="vf4-chip-mini" onClick={refreshAll}>Şimdi Dene</button>
        </div>
      )}

      {/* WORKER HEALTH & CAPACITY SLOT DIAGNOSTICS */}
      <div className={`vf4-surface-card ${!workerAlive ? 'border-danger' : ''}`} style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 14, flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            {workerAlive ? (
              <CheckCircle2 size={20} style={{ color: 'var(--vf4-ok)' }} />
            ) : (
              <AlertTriangle size={20} style={{ color: 'var(--vf4-danger)' }} />
            )}
            <div>
              <strong data-testid="worker-health-label">
                {workerAlive ? 'Üretim İşçisi Çalışıyor' : 'İşçi çalışmıyor!'}
                {worker?.queue_paused ? ' · TÜM KUYRUK DURAKLATILDI' : ''}
              </strong>
              <div className="vf4-muted" style={{ fontSize: '0.8rem', marginTop: 2 }}>
                Slot Limiti: {worker?.max_concurrent_heavy ?? 1} ağır iş · Fence Token #{worker?.fence_token ?? 0}
                {worker?.active_job_id ? ` · Aktif İş: ${String(worker.active_job_id).slice(0, 8)}` : ' · Boşta (Yeni iş bekleniyor)'}
                {worker?.wait_reason ? ` · Neden: ${worker.wait_reason}` : ''}
              </div>
            </div>
          </div>

          <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
            {worker?.free_disk_gb !== undefined && (
              <span className="vf4-badge"><HardDrive size={12} /> {Number(worker.free_disk_gb).toFixed(1)} GB boş</span>
            )}
            {worker?.gpu_vram_used_mb !== undefined && worker?.gpu_vram_used_mb !== null && (
              <span className="vf4-badge"><Cpu size={12} /> VRAM {worker.gpu_vram_used_mb} MB</span>
            )}
            <button
              type="button"
              data-testid="btn-worker-start-repair"
              className={workerAlive ? 'vf4-btn-ghost' : 'vf4-btn-primary'}
              disabled={busyAction === 'repair'}
              onClick={handleWorkerRepair}
            >
              <Wrench size={14} /> Başlat / Onar
            </button>
          </div>
        </div>
      </div>

      {/* FILTER BAR */}
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 14 }}>
        {[
          ['ALL', `Tümü (${jobs.length})`],
          ['ACTIVE', `Aktif & Sırada (${jobs.filter((j) => ['QUEUED', 'LEASED', 'RUNNING', 'PAUSED', 'RETRY_WAIT', 'WAITING_PREREQ'].includes(j.status)).length})`],
          ['SUCCEEDED', `Tamamlandı (${jobs.filter((j) => j.status === 'SUCCEEDED').length})`],
          ['FAILED', `Başarısız (${jobs.filter((j) => j.status === 'FAILED').length})`],
          ['CANCELLED', `İptal (${jobs.filter((j) => j.status === 'CANCELLED').length})`],
        ].map(([k, lbl]) => (
          <button
            key={k}
            type="button"
            className={`vf4-pill ${filterStatus === k ? 'active' : ''}`}
            onClick={() => setFilterStatus(k)}
          >
            {lbl}
          </button>
        ))}
      </div>

      {/* TWO-COLUMN SPLIT: QUEUE LIST + LIVE DETAIL PANEL */}
      <div className="vf4-split-main">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {visibleJobs.length === 0 ? (
            <div className="vf4-surface-card vf4-muted">Bu filtrede iş bulunmuyor. Yeni video oluşturarak kuyruğa iş ekleyebilirsiniz.</div>
          ) : (
            visibleJobs.map((j) => {
              const st = STATUS_BADGE[j.status] || { label: j.status, cls: 'muted' };
              const isQueued = j.status === 'QUEUED';
              const isRunning = j.status === 'RUNNING' || j.status === 'LEASED';
              const isPaused = j.status === 'PAUSED';
              const isRetryable = j.status === 'FAILED' || j.status === 'CANCELLED';
              const bundleId = j.result?.bundle_id;
              const videoUrl = j.result?.video_url;
              return (
                <div
                  key={j.id}
                  draggable={isQueued}
                  onDragStart={() => isQueued && setDragId(j.id)}
                  onDragOver={(e) => isQueued && e.preventDefault()}
                  onDrop={() => isQueued && handleDropOnQueued(j.id)}
                  onClick={() => setSelectedId(j.id)}
                  className={`vf4-queue-card ${selectedId === j.id ? 'selected' : ''}`}
                  data-testid={`job-row-${j.id}`}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 10 }}>
                    <div style={{ minWidth: 0 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <span className={`vf4-status-dot ${st.cls}`}>{st.label}</span>
                        {j.queue_position && <span className="vf4-badge">Sıra #{j.queue_position}</span>}
                        <span className="vf4-muted" style={{ fontSize: '0.75rem' }}>{j.job_type}</span>
                      </div>
                      <strong style={{ display: 'block', marginTop: 6, fontSize: '0.96rem', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                        {j.title || j.payload?.topic_title || j.id}
                      </strong>
                      <div className="vf4-muted" style={{ fontSize: '0.78rem', marginTop: 2 }}>
                        Aşama: {j.current_stage || '—'} · %{Math.round(j.progress_pct || 0)}
                        {j.error_message ? ` · Hata: ${j.error_message}` : ''}
                      </div>
                    </div>

                    <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', flexShrink: 0 }} onClick={(e) => e.stopPropagation()}>
                      {isQueued && (
                        <>
                          <button type="button" className="vf4-chip-mini" onClick={() => moveQueuedJob(j.id, -1)} aria-label="Sırada yukarı taşı" title="Yukarı taşı"><ArrowUp size={13} /></button>
                          <button type="button" className="vf4-chip-mini" onClick={() => moveQueuedJob(j.id, 1)} aria-label="Sırada aşağı taşı" title="Aşağı taşı"><ArrowDown size={13} /></button>
                        </>
                      )}
                      {(isQueued || isRunning) && (
                        <button type="button" className="vf4-chip-mini" onClick={() => handleJobAction(j.id, 'pause')} title="Yalnız bu işi duraklat">
                          <Pause size={13} /> Duraklat
                        </button>
                      )}
                      {isPaused && (
                        <button type="button" className="vf4-chip-mini" onClick={() => handleJobAction(j.id, 'resume')} title="Bu işi sürdür">
                          <Play size={13} /> Sürdür
                        </button>
                      )}
                      {(isQueued || isRunning || isPaused) && (
                        <button type="button" className="vf4-chip-mini danger" onClick={() => handleJobAction(j.id, 'cancel')} title="İptal et">
                          <Square size={12} /> İptal
                        </button>
                      )}
                      {isRetryable && (
                        <button type="button" className="vf4-chip-mini" onClick={() => handleJobAction(j.id, 'retry')}>
                          <RotateCcw size={13} /> Yeniden Dene
                        </button>
                      )}
                      {j.status === 'SUCCEEDED' && (bundleId || videoUrl) && (
                        <>
                          <button
                            type="button"
                            className="vf4-chip-mini"
                            data-testid={`job-open-video-${j.id}`}
                            onClick={() => (bundleId ? onOpenEditor(bundleId) : setSelectedId(j.id))}
                          >
                            Videoyu Aç
                          </button>
                          {bundleId && videoUrl && (
                            <button
                              type="button"
                              className="vf4-chip-mini"
                              onClick={() => setSelectedId(j.id)}
                            >
                              İzle
                            </button>
                          )}
                        </>
                      )}
                      {j.status === 'SUCCEEDED' && (
                        <button
                          type="button"
                          className="vf4-chip-mini"
                          onClick={async () => {
                            try {
                              const r = await api.openJobFolder(j.id);
                              notify(
                                r.opened_in_explorer
                                  ? `Klasör Windows Gezgini'nde açıldı: ${r.output_dir}`
                                  : `Çıktı klasörü: ${r.output_dir}`,
                                'info',
                              );
                            } catch (e: any) {
                              notify(e?.message || 'Klasör bulunamadı', 'error');
                            }
                          }}
                          title="Klasörü aç"
                        >
                          <FolderOpen size={13} />
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Progress Track */}
                  <div className="vf4-progress-track" style={{ marginTop: 10 }}>
                    <div className="vf4-progress-fill" style={{ width: `${Math.min(100, Math.max(0, j.progress_pct || 0))}%` }} />
                  </div>
                </div>
              );
            })
          )}
        </div>

        {/* LIVE INSPECTOR PANEL */}
        <aside className="vf4-surface-card" style={{ alignSelf: 'start', position: 'sticky', top: 82 }}>
          <strong style={{ display: 'block', marginBottom: 10 }}>Seçili İş Detayı & Canlı Log</strong>
          {!detail ? (
            <div className="vf4-muted">Detayları görmek için soldan bir iş seçin.</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10, fontSize: '0.84rem' }}>
              <div><strong>{detail.title || detail.id}</strong></div>
              <div className="vf4-muted">
                Durum: <strong>{STATUS_BADGE[detail.status]?.label || detail.status}</strong> · Deneme: {detail.attempt_count}/{detail.max_attempts}
              </div>
              {detail.error_message && (
                <div className="vf4-alert danger">{detail.error_message}</div>
              )}
              {detail.result?.video_url && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {detail.result?.bundle_id && (
                    <button
                      type="button"
                      className="ap5-btn primary"
                      onClick={() => onOpenEditor(detail.result.bundle_id)}
                    >
                      Sahne Editöründe Aç
                    </button>
                  )}
                  <video controls src={detail.result.video_url} style={{ width: '100%', borderRadius: 12, maxHeight: 280, background: '#000' }} />
                </div>
              )}
              <div>
                <div className="vf4-label">Olay Geçmişi ({(detail.events || []).length})</div>
                <div style={{ maxHeight: 260, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {(detail.events || []).slice(-20).reverse().map((ev: any) => (
                    <div key={ev.id} className="vf4-mini-card" style={{ padding: '7px 10px' }}>
                      <div style={{ fontSize: '0.73rem', color: 'var(--vf4-ice)' }}>{ev.stage || ev.event_type}</div>
                      <div style={{ fontSize: '0.8rem' }}>{ev.message}</div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </aside>
      </div>
    </section>
  );
};
