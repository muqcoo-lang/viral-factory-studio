import React, { useEffect, useState } from 'react';
import { BarChart3, CheckCircle2, Download, FlaskConical, Link2, RotateCcw, Send, ShieldAlert } from 'lucide-react';
import { api } from '../lib/api';

interface Props {
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}

export const PublishCalendarPage: React.FC<Props> = ({ notify }) => {
  const [intents, setIntents] = useState<any[]>([]);

  const load = async () => {
    const r = await api.getPublishIntents();
    setIntents(r.data || []);
  };

  useEffect(() => {
    load().catch((e) => notify(e.message, 'error'));
  }, []);

  const runDry = async (id: string) => {
    try {
      const res = await api.executePublishIntent(id, true, false);
      notify(`Dry-run sonucu: ${res.outcome} (${res.message || ''})`, 'info');
      void load();
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  const markManual = async (id: string) => {
    try {
      await api.markUserPublished(id, { notes: 'TikTok Export Center üzerinden manuel yayınlandı' });
      notify('USER_REPORTED_PUBLISHED olarak işaretlendi (API doğrulanmamış).', 'ok');
      void load();
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Yayın Takvimi ve TikTok Export Merkezi</h1>
          <p className="page-subtitle">
            Her yayın niyeti idempotent outbox anahtarıyla korunur. Varsayılan dry-run hiçbir dış ağ yüklemesi yapmaz; TikTok için resmi dışa aktarım ve manuel onay akışı aktiftir.
          </p>
        </div>
      </div>

      <div className="panel">
        {intents.length === 0 ? (
          <div className="empty-state">
            <h3>Yayın kuyruğu boş</h3>
            <p>Video Kütüphanesi’nden QC’den geçmiş bir videoyu YouTube, Instagram veya TikTok Export Merkezi’ne ekleyebilirsiniz.</p>
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr><th>Platform</th><th>Başlık & Gizlilik</th><th>Durum</th><th>AI/Sponsor</th><th>İşlemler</th></tr>
              </thead>
              <tbody>
                {intents.map((it) => (
                  <tr key={it.id}>
                    <td><strong style={{ textTransform: 'uppercase' }}>{it.platform}</strong></td>
                    <td>
                      <div><strong>{it.title}</strong></div>
                      <div className="mono" style={{ color: 'var(--text-muted)' }} title={it.export_dir || undefined}>
                        {it.privacy_status} · {it.intended_slot}
                        {it.export_dir ? ` · Export: ${String(it.export_dir).split(/[\\/]/).pop()}` : ''}
                      </div>
                      {it.error_message && <div style={{ fontSize: 12, color: 'var(--danger)' }}>{it.error_message}</div>}
                    </td>
                    <td><span className="badge badge-neutral">{it.status}</span></td>
                    <td className="mono">AI:{it.ai_disclosure ? 'Evet' : 'Hayır'} / Sp:{it.sponsor_disclosure ? 'Evet' : 'Hayır'}</td>
                    <td className="row" style={{ flexWrap: 'nowrap', whiteSpace: 'nowrap' }}>
                      <button type="button" className="btn btn-sm" onClick={() => runDry(it.id)}><Send size={13} /> Dry-Run Test</button>
                      {it.platform === 'tiktok' && it.status !== 'USER_REPORTED_PUBLISHED' && (
                        <button type="button" className="btn btn-sm btn-primary" onClick={() => markManual(it.id)}>
                          <CheckCircle2 size={13} /> Manuel Yayınlandı İşaretle
                        </button>
                      )}
                      {['DRAFT', 'SCHEDULED'].includes(it.status) && (
                        <button type="button" className="btn btn-sm btn-ghost" onClick={() => api.cancelPublishIntent(it.id).then(load)}>İptal</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};

export const AccountsPage: React.FC<Props> = ({ notify }) => {
  const [data, setData] = useState<any>(null);

  const load = async () => {
    const r = await api.getAccounts();
    setData(r);
  };

  useEffect(() => {
    load().catch((e) => notify(e.message, 'error'));
  }, []);

  const connect = async (platform: string) => {
    try {
      const res = await api.connectAccount(platform);
      if (res.authorize_url) {
        window.open(res.authorize_url, '_blank', 'noopener,noreferrer');
      } else {
        notify(res.message || `${platform} için OAuth istemci kimlikleri .env dosyasında tanımlanmalıdır.`, 'info');
      }
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  const caps = data?.platform_capabilities || {};

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Sosyal Hesaplar (Resmî OAuth 2.0)</h1>
          <p className="page-subtitle">
            Parola istenmez; yalnızca resmî OAuth 2.0 + PKCE token’ları Windows DPAPI şifreli kasasında saklanır. Hesap bağlamadan yerel üretim tam çalışır.
          </p>
        </div>
      </div>

      <div className="grid-3">
        {(['youtube', 'instagram', 'tiktok'] as const).map((plat) => {
          const cap = caps[plat] || {};
          return (
            <div key={plat} className="panel stack-sm">
              <div className="row-between">
                <h2 className="panel-title" style={{ textTransform: 'capitalize' }}>{plat}</h2>
                <span className={`badge ${cap.oauth_configured ? 'badge-ok' : 'badge-warn'}`}>
                  {cap.oauth_configured ? 'OAuth Yapılandırıldı' : 'BLOCKED_EXTERNAL'}
                </span>
              </div>
              <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', lineHeight: 1.55 }}>
                {Array.isArray(cap.notes)
                  ? cap.notes.join(' · ')
                  : cap.notes || 'Resmî platform API adaptörü hazır.'}
              </div>
              <div className="mono" style={{ color: 'var(--text-muted)' }}>
                Direct Upload: {cap.supports_direct_upload ? 'API Destekli' : 'Export Merkezi'}<br />
                Varsayılan Gizlilik: {cap.default_privacy || 'private'}<br />
                Zorunlu Onay: {cap.requires_per_post_consent ? 'Her gönderide' : 'Politikaya bağlı'}
              </div>
              <button type="button" className="btn btn-primary btn-sm" onClick={() => connect(plat)}>
                <Link2 size={14} /> Resmî OAuth Bağlantısını Başlat
              </button>
            </div>
          );
        })}
      </div>

      <div className="panel stack-sm">
        <h2 className="panel-title">Bağlı Hesaplar ({data?.data?.length || 0})</h2>
        {(data?.data || []).length === 0 ? (
          <div style={{ color: 'var(--text-secondary)', fontSize: 13 }}>
            Henüz bağlı sosyal hesap yok. `docs/SOSYAL_HESAP_BAGLAMA.md` kılavuzundan Google Cloud / Meta / TikTok OAuth istemci adımlarını izleyebilirsiniz.
          </div>
        ) : (
          <table className="data-table">
            <thead>
              <tr><th>Platform</th><th>Hesap</th><th>Durum</th><th>Denetim</th><th>İşlem</th></tr>
            </thead>
            <tbody>
              {data.data.map((a: any) => (
                <tr key={a.id}>
                  <td>{a.platform}</td>
                  <td>{a.display_name} ({a.external_account_id})</td>
                  <td><span className="badge badge-neutral">{a.connection_status}</span></td>
                  <td className="mono">{a.audit_status}</td>
                  <td>
                    <button type="button" className="btn btn-sm btn-danger" onClick={() => api.disconnectAccount(a.id).then(load)}>
                      Ayır
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
};

export const AnalyticsPage: React.FC<Props> = ({ notify }) => {
  const [data, setData] = useState<any>(null);

  const load = async () => {
    const r = await api.getAnalytics();
    setData(r);
  };

  useEffect(() => {
    load().catch((e) => notify(e.message, 'error'));
  }, []);

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Performans ve Gerçek Analitik</h1>
          <p className="page-subtitle">
            Erişilemeyen metrikler N/A olarak gösterilir, sıfır izlenme diye yazılmaz. Platformlar arası metrik tanımları farklılık uyarısıyla sunulur.
          </p>
        </div>
        <div className="row">
          <button type="button" className="btn" onClick={() => api.collectAnalytics().then(() => { notify('Snapshot denetimi tamamlandı.', 'info'); void load(); })}>
            <BarChart3 size={14} /> Snapshot Topla
          </button>
          <a className="btn" href="/api/v1/analytics/export?fmt=csv" download><Download size={14} /> CSV</a>
          <a className="btn" href="/api/v1/analytics/export?fmt=json" download><Download size={14} /> JSON</a>
        </div>
      </div>

      {data?.cross_platform_warning && (
        <div className="notice notice-warn">
          <ShieldAlert size={16} />
          <span>
            {typeof data.cross_platform_warning === 'string'
              ? data.cross_platform_warning
              : data.cross_platform_warning?.message || 'Platform metrik tanımları farklıdır; doğrudan toplanmamalıdır.'}
          </span>
        </div>
      )}

      <div className="metric-strip">
        <div className="metric-cell">
          <div className="metric-label">Toplam Snapshot</div>
          <div className="metric-value">{data?.total_snapshots ?? 0}</div>
        </div>
        <div className="metric-cell">
          <div className="metric-label">Doğrulanmış Gönderi</div>
          <div className="metric-value">{data?.posts_count ?? 0}</div>
        </div>
        <div className="metric-cell">
          <div className="metric-label">Toplam İzlenme (İzinli)</div>
          <div className="metric-value">{data?.summary?.views != null ? data.summary.views : 'N/A'}</div>
        </div>
        <div className="metric-cell">
          <div className="metric-label">Ortalama İzleme Süresi</div>
          <div className="metric-value">{data?.summary?.avg_view_duration_sec != null ? `${data.summary.avg_view_duration_sec}s` : 'N/A'}</div>
        </div>
      </div>

      <div className="panel">
        {!data?.snapshots || data.snapshots.length === 0 ? (
          <div className="empty-state">
            <h3>Henüz harici platform performans verisi yok</h3>
            <p>Gerçek izlenme ve retention verisi yalnızca bağlı ve yetkili bir platformda yayın yapıldığında veya manuel CSV yüklendiğinde görünür. Sahte rakam üretilmez.</p>
          </div>
        ) : (
          <table className="data-table">
            <thead>
              <tr><th>Platform</th><th>Video ID</th><th>Metrik</th><th>Değer</th><th>Dönem</th><th>Kaynak</th></tr>
            </thead>
            <tbody>
              {data.snapshots.map((s: any) => (
                <tr key={s.id}>
                  <td>{s.platform}</td>
                  <td className="mono">{s.remote_video_id}</td>
                  <td className="mono">{s.metric_name}</td>
                  <td className="mono">{s.metric_value === null ? 'N/A' : `${s.metric_value} ${s.unit}`}</td>
                  <td className="mono">{s.period}</td>
                  <td className="mono">{s.source} ({s.availability_status})</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
};

export const ExperimentsPage: React.FC<Props> = ({ notify }) => {
  const [data, setData] = useState<{ experiments: any[]; strategies: any[] }>({ experiments: [], strategies: [] });
  const [channels, setChannels] = useState<any[]>([]);
  const [name, setName] = useState('İlk 2 Saniye Kamera Hızı Testi');
  const [hypothesis, setHypothesis] = useState('Daha hızlı başlangıç orbit hareketi 72 saatlik tamamlanma oranını artırır.');

  const load = async () => {
    const [ex, ch] = await Promise.all([api.getExperiments(), api.getChannels()]);
    setData(ex);
    setChannels(ch.data || []);
  };

  useEffect(() => {
    load().catch((e) => notify(e.message, 'error'));
  }, []);

  const createExp = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!channels[0]) return;
    try {
      await api.createExperiment({
        channel_id: channels[0].id,
        name,
        hypothesis,
        variable_name: 'camera_style',
        control_value: 'smooth_orbit_push',
        variant_value: 'dynamic_macro_pullback',
        min_sample_size: 10,
      });
      notify('A/B içerik deneyi oluşturuldu.', 'ok');
      void load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Deneyler ve Öğrenme Döngüsü</h1>
          <p className="page-subtitle">
            Strateji değişiklikleri sürümlü ve geri alınabilirdir. Öğrenme motoru güvenlik, telif, model veya yayın izni kurallarını asla kendi kendine değiştiremez.
          </p>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => api.evaluateExperiments().then((r) => { notify(r.summary || 'Değerlendirme tamamlandı.', 'info'); void load(); })}>
          <FlaskConical size={14} /> Kohortları Değerlendir
        </button>
      </div>

      <form className="panel grid-3" onSubmit={createExp}>
        <div className="field">
          <label htmlFor="ex-name">Deney Adı</label>
          <input id="ex-name" className="input" value={name} onChange={(e) => setName(e.target.value)} required />
        </div>
        <div className="field">
          <label htmlFor="ex-hyp">Hipotez</label>
          <input id="ex-hyp" className="input" value={hypothesis} onChange={(e) => setHypothesis(e.target.value)} required />
        </div>
        <div className="field" style={{ justifyContent: 'flex-end' }}>
          <button type="submit" className="btn btn-primary">Deney Başlat (N≥10)</button>
        </div>
      </form>

      <div className="panel stack-sm">
        <h2 className="panel-title">Strateji Sürümleri ve Geri Alma (Rollback)</h2>
        <table className="data-table">
          <thead>
            <tr><th>Sürüm</th><th>Durum</th><th>Kanıt Özeti</th><th>İşlem</th></tr>
          </thead>
          <tbody>
            {data.strategies.map((s) => (
              <tr key={s.id}>
                <td className="mono">v{s.version_number}</td>
                <td><span className={`badge ${s.status === 'active' ? 'badge-ok' : 'badge-neutral'}`}>{s.status}</span></td>
                <td>{s.evidence_summary}</td>
                <td>
                  {s.status !== 'active' && (
                    <button type="button" className="btn btn-sm" onClick={() => api.rollbackStrategy(s.id).then(() => { notify(`Strateji v${s.version_number} geri yüklendi.`, 'ok'); void load(); })}>
                      <RotateCcw size={13} /> Bu Sürüme Dön
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};
