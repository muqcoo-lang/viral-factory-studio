import React, { useEffect, useState } from 'react';
import { Bot, ExternalLink, Plus, RefreshCw, Save, Sparkles, Workflow } from 'lucide-react';
import { api } from '../lib/api';

interface Props {
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}

export const AutomationPage: React.FC<Props> = ({ notify }) => {
  const [n8n, setN8n] = useState<any>(null);
  const [settings, setSettings] = useState<any>({});
  const [mode, setMode] = useState('draft_only');
  const [confirmAuto, setConfirmAuto] = useState(false);

  const load = async () => {
    const [wf, st] = await Promise.all([api.getN8nWorkflows(), api.getSettings()]);
    setN8n(wf);
    setSettings(st.data || {});
    setMode(st.data?.['system.automation_mode']?.value?.mode || 'draft_only');
  };

  useEffect(() => {
    load().catch((e) => notify(e.message, 'error'));
  }, []);

  const saveMode = async () => {
    try {
      await api.patchSetting(
        'system.automation_mode',
        { ...(settings['system.automation_mode']?.value || {}), mode },
        confirmAuto,
      );
      notify('Otomasyon modu kaydedildi.', 'ok');
      setConfirmAuto(false);
      void load();
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Otomasyon ve n8n Orkestratörü</h1>
          <p className="page-subtitle">
            n8n arka planda 14 sürümlü iş akışını yürütür. Günlük kullanımda n8n arayüzünü açmanız gerekmez; gelişmiş inceleme için tek düğme sunulur.
          </p>
        </div>
        <div className="row">
          <a className="btn" href={n8n?.n8n_editor_url || 'http://127.0.0.1:5678'} target="_blank" rel="noreferrer">
            <ExternalLink size={14} /> Gelişmiş n8n Editörünü Aç
          </a>
        </div>
      </div>

      <div className="grid-2">
        <div className="panel stack-sm">
          <h2 className="panel-title">Çalışma Modu Politikası</h2>
          <div className="field">
            <label htmlFor="auto-mode">Üretim ve Yayın Modu</label>
            <select id="auto-mode" className="select" value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="off">Üretim Kapalı</option>
              <option value="draft_only">Taslak Modu (Varsayılan — Dış Yayın Yok)</option>
              <option value="auto_produce">Tam Otomatik Yerel Üretim + Onaylı Yayın</option>
              <option value="auto_publish_allowed">İzinli Platformlarda Otomatik Yayın (Açık Onay Gerektirir)</option>
            </select>
          </div>
          {mode === 'auto_publish_allowed' && (
            <label className="row notice notice-warn" style={{ cursor: 'pointer' }}>
              <input type="checkbox" checked={confirmAuto} onChange={(e) => setConfirmAuto(e.target.checked)} />
              <span>Bağlı ve yetkili platform hesaplarında politika uygun olduğunda otomatik yayın açılmasını onaylıyorum.</span>
            </label>
          )}
          <div>
            <button type="button" className="btn btn-primary" onClick={saveMode}><Save size={14} /> Modu Kaydet</button>
          </div>
        </div>

        <div className="panel stack-sm">
          <h2 className="panel-title">Zamanlama ve Sessiz Saatler</h2>
          <div className="mono" style={{ color: 'var(--text-secondary)' }}>
            Saat Dilimi: {settings['system.schedule']?.value?.timezone || 'Europe/Istanbul'} (DB: UTC)<br />
            Üretim Penceresi: {settings['system.schedule']?.value?.production_window_start || '09:00'} – {settings['system.schedule']?.value?.production_window_end || '23:00'}<br />
            Sessiz Saatler: {settings['system.schedule']?.value?.quiet_hours_start || '00:00'} – {settings['system.schedule']?.value?.quiet_hours_end || '07:30'}<br />
            Günlük Limit: {settings['system.schedule']?.value?.daily_production_cap ?? 1} video/gün<br />
            Kaçırılan İş Politikası: {settings['system.schedule']?.value?.missed_job_policy || 'move_next_slot'} (toplu spam yok)
          </div>
        </div>
      </div>

      <div className="panel stack-sm">
        <div className="panel-header">
          <h2 className="panel-title">
            <Workflow size={16} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
            Kayıtlı n8n İş Akışları ({n8n?.workflows?.length || 0})
          </h2>
          <span className={`badge ${n8n?.n8n_status === 'healthy' ? 'badge-ok' : 'badge-warn'}`}>
            n8n: {n8n?.n8n_status || 'kontrol ediliyor'}
          </span>
        </div>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr><th>Dosya</th><th>İş Akışı Adı</th><th>Node Sayısı</th><th>Etiketler</th></tr>
            </thead>
            <tbody>
              {(n8n?.workflows || []).map((w: any) => (
                <tr key={w.file}>
                  <td className="mono">{w.file}</td>
                  <td><strong>{w.name}</strong></td>
                  <td className="mono">{w.node_count}</td>
                  <td className="mono">{(w.tags || []).join(', ') || 'viralfactory'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};

export const TrendsPage: React.FC<Props> = ({ notify }) => {
  const [trends, setTrends] = useState<any[]>([]);
  const [topic, setTopic] = useState('');
  const [url, setUrl] = useState('');
  const [evidence, setEvidence] = useState('');

  const load = async () => {
    const r = await api.getTrends();
    setTrends(r.data || []);
  };

  useEffect(() => {
    load().catch((e) => notify(e.message, 'error'));
  }, []);

  const ingest = async (evergreen: boolean) => {
    try {
      const r = await api.ingestTrends(evergreen);
      notify(`${r.inserted} yeni sinyal işlendi (mod: ${r.mode}).`, 'ok');
      void load();
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  const addManual = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await api.addManualTrend({ topic, source_url: url || undefined, evidence_text: evidence || undefined });
      setTopic('');
      setUrl('');
      setEvidence('');
      notify('Manuel konu/kaynak doğrulandı ve eklendi.', 'ok');
      void load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Trend Radarı</h1>
          <p className="page-subtitle">
            Yalnız izinli RSS/kamu kaynakları ve kullanıcı kaynakları işlenir; scraping veya CAPTCHA aşma yoktur. Çevrimdışında evergreen özgün mod çalışır.
          </p>
        </div>
        <div className="row">
          <button type="button" className="btn" onClick={() => ingest(true)}><Sparkles size={14} /> Evergreen Fikirler</button>
          <button type="button" className="btn btn-primary" onClick={() => ingest(false)}><RefreshCw size={14} /> İzinli Kaynakları Tara</button>
        </div>
      </div>

      <form className="panel grid-3" onSubmit={addManual}>
        <div className="field">
          <label htmlFor="tr-topic">Manuel Konu / Fikir</label>
          <input id="tr-topic" className="input" required minLength={3} value={topic} onChange={(e) => setTopic(e.target.value)} placeholder="Örn: Saat mekanizması 3D makro animasyon" />
        </div>
        <div className="field">
          <label htmlFor="tr-url">İzinli Kaynak URL (Opsiyonel HTTPS)</label>
          <input id="tr-url" className="input" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://..." />
        </div>
        <div className="field" style={{ justifyContent: 'flex-end' }}>
          <button type="submit" className="btn btn-primary"><Plus size={14} /> Kaynak Ekle</button>
        </div>
      </form>

      <div className="panel">
        {trends.length === 0 ? (
          <div className="empty-state">
            <h3>Henüz trend sinyali yok</h3>
            <p>Yukarıdan izinli kaynakları tarayın veya çevrimdışı evergreen özgün fikirleri yükleyin.</p>
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr><th>Konu</th><th>Kaynak</th><th>Güven</th><th>Durum</th><th>Karar</th></tr>
              </thead>
              <tbody>
                {trends.map((t) => (
                  <tr key={t.id}>
                    <td>
                      <strong>{t.topic}</strong>
                      {t.evidence_text && <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>{t.evidence_text.slice(0, 120)}</div>}
                    </td>
                    <td className="mono">{t.source} ({t.permission_status})</td>
                    <td className="mono">{Math.round((t.confidence || 0) * 100)}%</td>
                    <td><span className="badge badge-neutral">{t.status}</span></td>
                    <td className="row">
                      <button type="button" className="btn btn-sm" onClick={() => api.patchTrend(t.id, 'saved').then(load)}>Kaydet</button>
                      <button type="button" className="btn btn-sm btn-ghost" onClick={() => api.patchTrend(t.id, 'rejected').then(load)}>Reddet</button>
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

export const AgentsPage: React.FC<Props> = ({ notify }) => {
  const [agents, setAgents] = useState<any[]>([]);
  const [selectedRole, setSelectedRole] = useState('');
  const [prompts, setPrompts] = useState<any[]>([]);
  const [newVersion, setNewVersion] = useState('1.0.1');
  const [content, setContent] = useState('');

  useEffect(() => {
    api.getAgents().then((r) => {
      const list = r.data || [];
      setAgents(list);
      if (list[0]) setSelectedRole(list[0].role);
    }).catch((e) => notify(e.message, 'error'));
  }, []);

  useEffect(() => {
    if (!selectedRole) return;
    api.getAgentPrompts(selectedRole).then((r) => {
      const pList = r.data || [];
      setPrompts(pList);
      if (pList[0]) setContent(pList[0].content);
    }).catch(() => {});
  }, [selectedRole]);

  const savePrompt = async () => {
    if (!selectedRole) return;
    try {
      await api.createAgentPrompt(selectedRole, {
        version: newVersion,
        content,
        approved_by_user: true,
        notes: 'Kullanıcı onaylı stüdyo güncellemesi',
      });
      notify(`${selectedRole} prompt v${newVersion} kaydedildi.`, 'ok');
      const r = await api.getAgentPrompts(selectedRole);
      setPrompts(r.data || []);
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Ajan Merkezi (18 Uzman Rol)</h1>
          <p className="page-subtitle">
            Her ajan sürümlü sistem prompt’u, katı JSON Schema sözleşmesi ve Lemonade yerel model yönlendirmesiyle çalışır; ajan çıktıları yalnız veridir.
          </p>
        </div>
      </div>

      <div className="split-wide">
        <div className="panel stack-sm" style={{ maxHeight: 620, overflowY: 'auto' }}>
          {agents.map((a) => (
            <button
              type="button"
              key={a.role}
              className="panel"
              style={{
                textAlign: 'left',
                cursor: 'pointer',
                padding: '10px 12px',
                borderColor: a.role === selectedRole ? 'var(--accent)' : undefined,
              }}
              onClick={() => setSelectedRole(a.role)}
            >
              <div className="row-between">
                <strong className="row"><Bot size={14} /> {a.display_name}</strong>
                <span className="badge badge-neutral">v{a.active_prompt_version}</span>
              </div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginTop: 4 }}>{a.description}</div>
              <div className="mono" style={{ color: 'var(--text-muted)', marginTop: 4 }}>
                {a.default_model_id} · T={a.temperature} · {a.schema_path}
              </div>
            </button>
          ))}
        </div>

        <div className="panel stack-md">
          <div className="row-between">
            <h2 className="panel-title">Prompt Sürüm Düzenleyici: <span className="mono">{selectedRole}</span></h2>
            <span className="badge badge-info">{prompts.length} sürüm</span>
          </div>
          <div className="field">
            <label htmlFor="ag-ver">Yeni Sürüm Etiketi</label>
            <input id="ag-ver" className="input mono" value={newVersion} onChange={(e) => setNewVersion(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="ag-prompt">Sistem Prompt’u (Kullanıcı Onaylı Kayıt)</label>
            <textarea
              id="ag-prompt"
              className="textarea mono"
              style={{ minHeight: 320 }}
              value={content}
              onChange={(e) => setContent(e.target.value)}
            />
          </div>
          <div className="row-between">
            <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
              Devam eden işler başlangıç snapshot’ını korur; yeni sürüm sonraki işlerde geçerli olur.
            </span>
            <button type="button" className="btn btn-primary" onClick={savePrompt}>
              <Save size={14} /> Onayla ve Yeni Sürüm Kaydet
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
