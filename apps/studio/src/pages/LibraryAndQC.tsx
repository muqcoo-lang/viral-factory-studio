import React, { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, RefreshCw, RotateCcw, Send, ShieldAlert } from 'lucide-react';
import { api } from '../lib/api';
import { VideoPlayer916 } from '../components/VideoPlayer916';
import { COPY, Lang, ScreenId } from '../lib/i18n';

interface Props {
  selectedProductionId?: string;
  lang: Lang;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
  navigate: (screen: ScreenId, productionId?: string) => void;
}

export const LibraryPage: React.FC<Props> = ({ selectedProductionId, notify, navigate }) => {
  const [list, setList] = useState<any[]>([]);
  const [activeId, setActiveId] = useState<string>(selectedProductionId || '');
  const [detail, setDetail] = useState<any>(null);
  const [filter, setFilter] = useState('');

  const loadList = async () => {
    const r = await api.getProductions(filter || undefined);
    const items = r.data || [];
    setList(items);
    if (!activeId && items[0]) setActiveId(items[0].id);
  };

  useEffect(() => {
    if (selectedProductionId) setActiveId(selectedProductionId);
  }, [selectedProductionId]);

  useEffect(() => {
    loadList().catch((e) => notify(e.message, 'error'));
  }, [filter]);

  useEffect(() => {
    if (!activeId) return;
    api.getProduction(activeId).then(setDetail).catch((e) => notify(e.message, 'error'));
  }, [activeId]);

  const queuePublishDraft = async (platform: 'youtube' | 'instagram' | 'tiktok') => {
    if (!detail) return;
    try {
      await api.createPublishIntent({
        production_id: detail.id,
        platform,
        intended_slot: 'manual',
        title: detail.title,
        description: detail.brief_text,
        tags: ['shorts', '3d', detail.template_name],
        privacy_status: 'private',
        ai_disclosure: true,
      });
      notify(`${platform.toUpperCase()} için güvenli taslak yayın niyeti oluşturuldu.`, 'ok');
      navigate('publish');
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  const triggerRevise = async () => {
    if (!detail) return;
    try {
      await api.reviseProduction(detail.id, {
        target_stage: 'scene',
        reason: 'Kullanıcı stüdyodan yeni varyant/revizyon istedi',
        seed_offset: 7,
      });
      notify('Hedefli revizyon kuyruğa alındı.', 'ok');
      navigate('queue');
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  const masterArt = detail?.artifacts?.find((a: any) => a.id === detail.master_artifact_id) ||
    detail?.artifacts?.find((a: any) => a.artifact_type === 'master_mp4');
  const posterArt = detail?.artifacts?.find((a: any) => a.id === detail.poster_artifact_id) ||
    detail?.artifacts?.find((a: any) => a.artifact_type === 'poster_png');

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Video Kütüphanesi</h1>
          <p className="page-subtitle">
            Gerçek yerel 9:16 MP4 oynatıcı, platform güvenli alan kılavuzları, artifact SHA-256 manifesti ve güvenli dışa aktarım.
          </p>
        </div>
        <div className="row">
          <select aria-label="Durum filtresi" className="select" style={{ width: 170 }} value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="">Tüm Durumlar</option>
            <option value="APPROVED">APPROVED</option>
            <option value="NEEDS_REVIEW">NEEDS_REVIEW</option>
            <option value="RENDERING">RENDERING</option>
            <option value="FAILED">FAILED</option>
          </select>
          <button type="button" className="btn btn-ghost" onClick={loadList}><RefreshCw size={14} /></button>
        </div>
      </div>

      {list.length === 0 ? (
        <div className="empty-state">
          <h3>Kütüphane boş</h3>
          <p>Üretilen gerçek MP4 dosyaları, kaynak .blend projeleri ve QC raporları burada toplanır.</p>
          <button type="button" className="btn btn-primary" onClick={() => navigate('studio')}>İlk Videoyu Üret</button>
        </div>
      ) : (
        <div className="split-wide">
          <div className="panel stack-sm">
            <h2 className="panel-title">Üretimler ({list.length})</h2>
            <div className="stack-sm">
              {list.map((p) => (
                <button
                  type="button"
                  key={p.id}
                  className="panel"
                  style={{
                    textAlign: 'left',
                    cursor: 'pointer',
                    padding: '12px 14px',
                    borderColor: p.id === activeId ? 'var(--accent)' : undefined,
                  }}
                  onClick={() => setActiveId(p.id)}
                >
                  <div className="row-between">
                    <strong>{p.title}</strong>
                    <span className={`badge ${p.status === 'APPROVED' ? 'badge-ok' : p.status === 'FAILED' ? 'badge-danger' : 'badge-warn'}`}>
                      {p.status}
                    </span>
                  </div>
                  <div className="mono" style={{ color: 'var(--text-muted)', marginTop: 4 }}>
                    {p.template_name} · {p.engine_type} · {p.target_duration_sec}s · Rev #{p.current_revision}
                  </div>
                </button>
              ))}
            </div>
          </div>

          <div className="panel stack-md">
            {detail ? (
              <>
                <div className="row-between">
                  <div>
                    <h2 style={{ margin: 0, fontSize: 16 }}>{detail.title}</h2>
                    <div className="mono" style={{ color: 'var(--text-muted)' }}>ID: {detail.id}</div>
                  </div>
                  <div className="row">
                    <button type="button" className="btn btn-sm" onClick={() => navigate('qc', detail.id)}>QC Raporu</button>
                    <button type="button" className="btn btn-sm" onClick={triggerRevise}><RotateCcw size={13} /> Revize Et</button>
                  </div>
                </div>

                {masterArt ? (
                  <VideoPlayer916
                    src={masterArt.preview_url}
                    poster={posterArt?.preview_url}
                    downloadUrl={masterArt.download_url}
                    title={detail.title}
                  />
                ) : (
                  <div className="notice">Henüz final master.mp4 tamamlanmadı (Mevcut durum: {detail.status}).</div>
                )}

                {masterArt && (
                  <div className="row">
                    <button type="button" className="btn btn-sm btn-primary" onClick={() => queuePublishDraft('youtube')}>
                      <Send size={13} /> YouTube Taslağı
                    </button>
                    <button type="button" className="btn btn-sm" onClick={() => queuePublishDraft('instagram')}>
                      <Send size={13} /> Instagram Taslağı
                    </button>
                    <button type="button" className="btn btn-sm" onClick={() => queuePublishDraft('tiktok')}>
                      <Send size={13} /> TikTok Export Merkezi
                    </button>
                  </div>
                )}

                <div className="stack-sm">
                  <h3 className="panel-title">Kayıtlı Dosyalar ve Bütünlük (SHA-256)</h3>
                  <div className="table-wrap">
                    <table className="data-table">
                      <thead>
                        <tr><th>Tür</th><th>Boyut</th><th>SHA-256</th><th>İndir</th></tr>
                      </thead>
                      <tbody>
                        {(detail.artifacts || []).map((a: any) => (
                          <tr key={a.id}>
                            <td className="mono">{a.artifact_type}</td>
                            <td className="mono">{(a.size_bytes / 1024).toFixed(1)} KB</td>
                            <td className="mono">{a.sha256.slice(0, 14)}…</td>
                            <td><a className="btn btn-sm" href={a.download_url} download>Al</a></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </>
            ) : (
              <div style={{ color: 'var(--text-muted)' }}>Önizlemek için soldan bir üretim seçin.</div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};

export const QualityControlPage: React.FC<Props> = ({ selectedProductionId, lang, notify, navigate }) => {
  const [prods, setProds] = useState<any[]>([]);
  const [prodId, setProdId] = useState(selectedProductionId || '');
  const [reports, setReports] = useState<any[]>([]);

  useEffect(() => {
    api.getProductions().then((r) => {
      const items = r.data || [];
      setProds(items);
      if (!prodId && items[0]) setProdId(items[0].id);
    }).catch(() => {});
  }, []);

  useEffect(() => {
    if (selectedProductionId) setProdId(selectedProductionId);
  }, [selectedProductionId]);

  const loadQC = async (id: string) => {
    if (!id) return;
    try {
      const r = await api.getProductionQC(id);
      setReports(r.data || []);
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  useEffect(() => {
    if (prodId) void loadQC(prodId);
  }, [prodId]);

  const latest = reports[0];

  const handleManualApprove = async () => {
    if (!latest || !prodId) return;
    try {
      await api.createApproval({
        entity_type: 'production',
        entity_id: prodId,
        artifact_sha256: latest.artifact_sha256,
        decision: 'approved',
        notes: 'Kullanıcı örneklenen kareleri ve teknik/hak raporunu doğrulayarak onayladı.',
      });
      notify('Üretim mevcut artifact SHA-256 için manuel olarak onaylandı.', 'ok');
      void loadQC(prodId);
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Kalite Kontrol ve Denetim</h1>
          <p className="page-subtitle">
            Teknik geçiş, hak/politika geçişi, yaratıcı kalite, viral heuristic puanı ve güven düzeyi birbirini gizlemeden ayrı sunulur.
          </p>
        </div>
        <select aria-label="Üretim seçin" className="select" style={{ width: 320 }} value={prodId} onChange={(e) => setProdId(e.target.value)}>
          {prods.map((p) => (
            <option key={p.id} value={p.id}>{p.title} ({p.status})</option>
          ))}
        </select>
      </div>

      {!latest ? (
        <div className="empty-state">
          <h3>Seçili üretim için henüz QC raporu yok</h3>
          <p>Final MP4 oluşturulduğunda deterministik teknik QC, görsel analiz ve hak kontrolü otomatik yürütülür.</p>
        </div>
      ) : (
        <>
          <div className="notice notice-warn">
            <AlertTriangle size={16} />
            <span>{COPY[lang].viralDisclaimer}</span>
          </div>

          <div className="metric-strip">
            <div className="metric-cell">
              <div className="metric-label">Teknik Geçiş</div>
              <div className="metric-value" style={{ color: latest.technical_pass ? 'var(--ok)' : 'var(--danger)' }}>
                {latest.technical_pass ? 'PASS' : 'BLOCK'}
              </div>
              <div className="metric-meta">FFprobe + tam decode + EBU R128</div>
            </div>
            <div className="metric-cell">
              <div className="metric-label">Hak & Politika</div>
              <div className="metric-value" style={{ color: latest.rights_pass && latest.policy_pass ? 'var(--ok)' : 'var(--danger)' }}>
                {latest.rights_pass && latest.policy_pass ? 'PASS' : 'BLOCK'}
              </div>
              <div className="metric-meta">Lisans & AI disclosure kapısı</div>
            </div>
            <div className="metric-cell">
              <div className="metric-label">Yaratıcı Kalite</div>
              <div className="metric-value">{latest.creative_score != null ? latest.creative_score.toFixed(1) : 'N/A'}</div>
              <div className="metric-meta">Eşik: 85.0</div>
            </div>
            <div className="metric-cell">
              <div className="metric-label">Viral Heuristic</div>
              <div className="metric-value">{latest.viral_heuristic_score != null ? latest.viral_heuristic_score.toFixed(1) : 'N/A'}</div>
              <div className="metric-meta">Güven: {Math.round((latest.confidence || 0) * 100)}% (heuristic)</div>
            </div>
            <div className="metric-cell">
              <div className="metric-label">Kapı Kararı</div>
              <div className="metric-value" style={{ fontSize: 18 }}>{latest.decision.toUpperCase()}</div>
              <div className="metric-meta">VLM: {latest.vlm_available ? 'Aktif' : 'Yok (İnceleme zorunlu)'}</div>
            </div>
          </div>

          <div className="panel row-between">
            <div>
              <strong>Özet:</strong> {latest.summary}
              <div className="mono" style={{ color: 'var(--text-muted)', marginTop: 4 }}>
                Artifact SHA-256: {latest.artifact_sha256}
              </div>
            </div>
            <div className="row">
              <button
                type="button"
                className="btn btn-primary"
                disabled={!latest.technical_pass || !latest.rights_pass || !latest.policy_pass}
                onClick={handleManualApprove}
                title="Teknik veya hak engeli varsa manuel onay kilitlidir"
              >
                <CheckCircle2 size={15} /> Bu Hash’i Manuel Onayla
              </button>
              <button
                type="button"
                className="btn"
                onClick={() =>
                  api.reviseProduction(prodId, {
                    target_stage: latest.recommended_fix_stage || 'scene',
                    reason: latest.summary,
                    seed_offset: 3,
                  }).then(() => {
                    notify('Hedefli revizyon başlatıldı.', 'ok');
                    navigate('queue');
                  }).catch((e) => notify(e.message, 'error'))
                }
              >
                <RotateCcw size={14} /> Hedefli Revizyon ({latest.recommended_fix_stage || 'scene'})
              </button>
            </div>
          </div>

          {latest.sampled_frames && latest.sampled_frames.length > 0 && (
            <div className="panel stack-sm">
              <h2 className="panel-title">Gerçek Örneklenen Video Kareleri (Kanıt)</h2>
              <div className="frames-grid">
                {latest.sampled_frames.map((fr: any) => (
                  <div className="frame-thumb" key={fr.frame_id}>
                    {fr.artifact_id ? (
                      <img src={`/api/v1/artifacts/${fr.artifact_id}/preview`} alt={fr.frame_id} loading="lazy" />
                    ) : (
                      <div style={{ padding: 20, fontSize: 11, color: 'var(--text-muted)' }}>Kare {fr.frame_id}</div>
                    )}
                    <div className="frame-meta">{fr.frame_id} · {fr.timestamp_ms}ms</div>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="panel stack-sm">
            <h2 className="panel-title">Denetim Bulguları ({latest.findings.length})</h2>
            {latest.findings.length === 0 ? (
              <div style={{ color: 'var(--ok)' }}>Kritik veya majör bulgu tespit edilmedi.</div>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr><th>Önem</th><th>Kategori</th><th>Zaman / Kare</th><th>Açıklama</th><th>Düzeltme Aşaması</th></tr>
                  </thead>
                  <tbody>
                    {latest.findings.map((f: any) => (
                      <tr key={f.id}>
                        <td>
                          <span className={`badge ${f.severity === 'critical' ? 'badge-danger' : f.severity === 'major' ? 'badge-warn' : 'badge-info'}`}>
                            <ShieldAlert size={12} /> {f.severity}
                          </span>
                        </td>
                        <td className="mono">{f.category}</td>
                        <td className="mono">{f.timestamp_ms != null ? `${f.timestamp_ms}ms` : '—'} {f.frame_id || ''}</td>
                        <td>{f.description}</td>
                        <td className="mono">{f.fix_stage}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
};
