import React, { useCallback, useEffect, useState } from 'react';
import { Activity, Layers, RefreshCw, Scissors, Send, Shield, Sparkles } from 'lucide-react';
import { api } from '../lib/api';
import { QueueManagerPage } from './QueueManagerPage';
import { ResourceMonitorV6Page } from './ResourceMonitorV6Page';

type NotifyFn = (msg: string, tone?: 'ok' | 'error' | 'info') => void;

interface Props {
  hardwareLive: any;
  onRefreshTelemetry: () => void;
  onOpenEditor: (ref: string) => void;
  initialQueueJobId: string | null;
  notify: NotifyFn;
}

export const QueueEditorQCV7: React.FC<Props> = ({
  hardwareLive,
  onRefreshTelemetry,
  onOpenEditor,
  initialQueueJobId,
  notify,
}) => {
  const [subTab, setSubTab] = useState<'queue' | 'editor_qc' | 'resources'>('queue');
  const [presets, setPresets] = useState<any>(null);
  const [bundles, setBundles] = useState<any[]>([]);
  const [selectedBundleId, setSelectedBundleId] = useState('');
  const [layer, setLayer] = useState<'EDIT_ONLY' | 'VOICE_AND_EDIT' | 'SINGLE_SCENE_REGEN' | 'FULL_SCRIPT_REWRITE'>('EDIT_ONLY');
  const [colorGrade, setColorGrade] = useState('filmic_warm');
  const [sceneIdxStr, setSceneIdxStr] = useState('1');
  const [feedbackNote, setFeedbackNote] = useState('');
  const [busy, setBusy] = useState(false);

  const loadEditorData = useCallback(async () => {
    try {
      const [pr, bu] = await Promise.allSettled([api.getV7EditorPresets(), api.listBundles('ALL', false)]);
      if (pr.status === 'fulfilled') setPresets(pr.value);
      if (bu.status === 'fulfilled') {
        const list = (bu.value?.bundles || []).filter((x: any) => !x.is_trashed);
        setBundles(list);
        if (list.length > 0 && !selectedBundleId) setSelectedBundleId(list[0].id);
      }
    } catch {}
  }, [selectedBundleId]);

  useEffect(() => {
    if (subTab === 'editor_qc') void loadEditorData();
  }, [subTab, loadEditorData]);

  const selectedBundle = bundles.find((b) => b.id === selectedBundleId) || bundles[0];

  const handleSurgicalRevise = async () => {
    if (!selectedBundle) {
      notify('Revize edilecek bir proje seçin.', 'error');
      return;
    }
    const projectId = selectedBundle.project_id || selectedBundle.source_entity_id || selectedBundle.id;
    const indices = sceneIdxStr
      .split(',')
      .map((s) => Number(s.trim()) - 1)
      .filter((n) => Number.isFinite(n) && n >= 0);
    setBusy(true);
    try {
      const res = await api.surgicalReviseV7(projectId, {
        layer,
        feedback_note: feedbackNote.trim() || `AI Editör & Cerrahi QC (${layer})`,
        target_scene_indices: layer === 'SINGLE_SCENE_REGEN' ? (indices.length ? indices : [0]) : [],
        edit_adjustments: { color_grade: colorGrade },
        bundle_id: selectedBundle.id,
        send_to_telegram_after: true,
      });
      notify(`Cerrahi revizyon kuyruğa alındı (${res.layer} · İş #${String(res.job_id).slice(0, 8)}).`, 'ok');
      setSubTab('queue');
      onRefreshTelemetry();
    } catch (err: any) {
      notify(err?.message || 'Cerrahi revizyon başlatılamadı (proje v7 checkpoint gerektirir).', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleSendToTelegram = async () => {
    if (!selectedBundle) return;
    setBusy(true);
    try {
      const res = await api.sendBundleToV7Telegram(selectedBundle.id);
      notify(`Video Telegram onay botuna gönderildi (Onay #${res.approval?.id}).`, 'ok');
    } catch (err: any) {
      notify(err?.message || 'Telegram gönderimi başarısız (Ayarlar -> Telegram Botu kontrol edin).', 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div className="ap5-page-pad" style={{ paddingBottom: 0 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
          <div className="ap5-seg" role="tablist" aria-label="Kuyruk ve AI Editör Görünümü">
            <button type="button" className={`ap5-seg-btn ${subTab === 'queue' ? 'on' : ''}`} onClick={() => setSubTab('queue')}>
              <Layers size={13} style={{ marginRight: 5 }} /> Üretim Kuyruğu
            </button>
            <button type="button" data-testid="tab-ai-editor-qc" className={`ap5-seg-btn ${subTab === 'editor_qc' ? 'on' : ''}`} onClick={() => setSubTab('editor_qc')}>
              <Scissors size={13} style={{ marginRight: 5 }} /> AI Editör &amp; Cerrahi QC
            </button>
            <button type="button" className={`ap5-seg-btn ${subTab === 'resources' ? 'on' : ''}`} onClick={() => setSubTab('resources')}>
              <Activity size={13} style={{ marginRight: 5 }} /> Donanım &amp; Orkestratör
            </button>
          </div>
        </div>
      </div>

      {subTab === 'queue' && (
        <div className="ap5-page-pad" style={{ paddingTop: 4 }}>
          <QueueManagerPage
            initialJobId={initialQueueJobId}
            onOpenEditor={onOpenEditor}
            notify={notify}
          />
        </div>
      )}

      {subTab === 'editor_qc' && (
        <div className="ap5-page-pad" data-testid="panel-ai-editor-qc" style={{ paddingTop: 4, display: 'grid', gridTemplateColumns: 'minmax(0, 1.15fr) minmax(0, 1fr)', gap: 16 }}>
          <div className="ap5-card" style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ fontWeight: 700, fontSize: 14.5, display: 'flex', alignItems: 'center', gap: 8 }}>
              <Shield size={16} color="var(--ap5-blue)" /> Cerrahi AI Editör &amp; Revizyon Kontrolü
            </div>
            <div style={{ fontSize: 12.2, color: 'var(--ap5-label-2)' }}>
              Videoyu baştan üretmeden yalnızca hatalı katmana cerrahi müdahale yapın: Sadece Kurgu/SFX, Ses+Kurgu, Tekil Sahne veya Tam Senaryo Revizyonu.
            </div>

            <div>
              <label className="vf4-label">Video / Proje Seç</label>
              <div style={{ display: 'flex', gap: 8 }}>
                <select className="vf4-input" value={selectedBundleId} onChange={(e) => setSelectedBundleId(e.target.value)}>
                  {bundles.length === 0 && <option value="">Henüz tamamlanmış proje yok</option>}
                  {bundles.map((b) => (
                    <option key={b.id} value={b.id}>{b.title} ({Math.round(Number(b.duration_sec || 0))}s)</option>
                  ))}
                </select>
                <button type="button" className="ap5-icon-btn" onClick={() => void loadEditorData()} aria-label="Yenile">
                  <RefreshCw size={14} />
                </button>
              </div>
            </div>

            <div>
              <label className="vf4-label">Cerrahi Revizyon Katmanı</label>
              <select className="vf4-input" value={layer} onChange={(e) => setLayer(e.target.value as any)}>
                <option value="EDIT_ONLY">EDIT_ONLY — Sadece Kurgu / SFX / Renk / Altyazı (Hızlı · $0)</option>
                <option value="VOICE_AND_EDIT">VOICE_AND_EDIT — Seslendirme + Altyazı + Kurgu</option>
                <option value="SINGLE_SCENE_REGEN">SINGLE_SCENE_REGEN — Yalnızca Belirli Sahne(leri) Yeniden Üret</option>
                <option value="FULL_SCRIPT_REWRITE">FULL_SCRIPT_REWRITE — Senaryoyu Baştan Yaz &amp; Üret</option>
              </select>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
              <div>
                <label className="vf4-label">Renk Grading</label>
                <select className="vf4-input" value={colorGrade} onChange={(e) => setColorGrade(e.target.value)}>
                  {(presets?.color_grades || [{ id: 'filmic_warm' }, { id: 'noir_contrast' }, { id: 'vibrant_social' }, { id: 'documentary_neutral' }, { id: 'anime_pop' }]).map((g: any) => (
                    <option key={g.id} value={g.id}>{g.id}</option>
                  ))}
                </select>
              </div>
              {layer === 'SINGLE_SCENE_REGEN' && (
                <div>
                  <label className="vf4-label">Yenilenecek Sahne No (1, 2...)</label>
                  <input className="vf4-input" value={sceneIdxStr} onChange={(e) => setSceneIdxStr(e.target.value)} placeholder="Örn: 2" />
                </div>
              )}
            </div>

            <div>
              <label className="vf4-label">Editör / Revizyon Notu</label>
              <textarea
                className="vf4-input"
                rows={3}
                placeholder="Örn: 2. sahne daha aydınlık olsun, geçişlerde whoosh SFX belirginleşsin..."
                value={feedbackNote}
                onChange={(e) => setFeedbackNote(e.target.value)}
              />
            </div>

            <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', flexWrap: 'wrap' }}>
              <button type="button" className="ap5-btn" disabled={busy || !selectedBundle} onClick={() => void handleSendToTelegram()}>
                <Send size={13} /> Telegram Onayına Gönder
              </button>
              <button type="button" className="ap5-btn primary" disabled={busy || !selectedBundle} onClick={() => void handleSurgicalRevise()}>
                <Sparkles size={13} /> {busy ? 'İşleniyor...' : 'Cerrahi Revizyonu Başlat'}
              </button>
            </div>
          </div>

          <div className="ap5-card" style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ fontWeight: 700, fontSize: 14 }}>Dahili Broadcast SFX Kütüphanesi (48 kHz DSP)</div>
            <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>
              AI Editör, sahne geçişleri, kanca girişleri ve gerilim anlarında aşağıdaki telifsiz 48 kHz ses efektlerini otomatik yerleştirir.
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {(presets?.sfx_catalog || []).map((s: any) => (
                <div key={s.name} style={{ padding: '8px 10px', borderRadius: 8, border: '0.5px solid var(--ap5-sep)', fontSize: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <strong>{s.label_tr || s.name}</strong>
                    <span style={{ color: 'var(--ap5-label-2)' }}>{s.duration_sec}s · {s.category}</span>
                  </div>
                  <div style={{ color: 'var(--ap5-label-2)', fontSize: 11.5, marginTop: 2 }}>{s.description_tr}</div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {subTab === 'resources' && (
        <div className="ap5-page-pad" style={{ paddingTop: 4 }}>
          <ResourceMonitorV6Page notify={notify} />
        </div>
      )}
    </div>
  );
};
