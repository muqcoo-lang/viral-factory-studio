import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Copy,
  ExternalLink,
  KeyRound,
  Link2,
  RefreshCw,
  ShieldCheck,
  Unplug,
  Wrench,
} from 'lucide-react';
import { api } from '../lib/api';

type PlatKey = 'youtube' | 'instagram' | 'tiktok';

const STATE_STYLES: Record<string, { label: string; cls: string }> = {
  setup_missing: { label: 'Kurulum eksik', cls: 'warn' },
  disconnected: { label: 'Bağlı değil', cls: 'muted' },
  awaiting_auth: { label: 'Yetkilendirme bekleniyor', cls: 'info' },
  connected: { label: 'Bağlı', cls: 'ok' },
  permission_missing: { label: 'İzin eksik', cls: 'warn' },
  token_expired: { label: 'Süresi doldu', cls: 'danger' },
  access_restricted: { label: 'Erişim kısıtlı', cls: 'warn' },
  connection_error: { label: 'Bağlantı hatası', cls: 'danger' },
};

export const AccountsAndSetupPage: React.FC<{
  initialWizardPlatform?: PlatKey | null;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ initialWizardPlatform = null, notify }) => {
  const [accounts, setAccounts] = useState<any[]>([]);
  const [platformCards, setPlatformCards] = useState<Record<string, any>>({});
  const [diag, setDiag] = useState<any | null>(null);
  const [wizardPlat, setWizardPlat] = useState<PlatKey>(initialWizardPlatform || 'youtube');
  const [wizardOpen, setWizardOpen] = useState<boolean>(Boolean(initialWizardPlatform));

  // Wizard inputs (NEVER pre-filled with secrets!)
  const [clientId, setClientId] = useState('');
  const [clientSecret, setClientSecret] = useState('');
  const [redirectUri, setRedirectUri] = useState('');
  const [igMethod, setIgMethod] = useState<'instagram_login' | 'facebook_login'>('instagram_login');
  const [busyKey, setBusyKey] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    try {
      const [accRes, diagRes] = await Promise.all([api.getAccounts(), api.getAccountsSetupDiagnostics()]);
      setAccounts(accRes.data || []);
      setPlatformCards(accRes.platform_statuses || accRes.platform_capabilities || {});
      setDiag(diagRes);
      const savedIg = diagRes?.platforms?.instagram?.active_login_method;
      if (savedIg === 'instagram_login' || savedIg === 'facebook_login') {
        setIgMethod(savedIg);
      }
    } catch (err: any) {
      notify(err?.message || 'Hesap durumları alınamadı', 'error');
    }
  }, [notify]);

  useEffect(() => {
    loadAll();
    const onMsg = (e: MessageEvent) => {
      if (e?.data?.type === 'vf_oauth_connected') {
        notify(`${String(e.data.platform || '').toUpperCase()} hesabı başarıyla bağlandı!`, 'ok');
        loadAll();
      }
    };
    window.addEventListener('message', onMsg);
    return () => window.removeEventListener('message', onMsg);
  }, [loadAll, notify]);

  const openWizardFor = (p: PlatKey) => {
    setWizardPlat(p);
    setClientId('');
    setClientSecret('');
    setRedirectUri(diag?.platforms?.[p]?.configured_redirect_uri || diag?.platforms?.[p]?.expected_redirect_uri || '');
    setWizardOpen(true);
  };

  const handleSaveWizard = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusyKey('save_wizard');
    try {
      await api.saveOAuthConfigWizard({
        platform: wizardPlat,
        client_id: clientId.trim() || undefined,
        client_secret: clientSecret.trim() || undefined,
        redirect_uri: redirectUri.trim() || undefined,
        instagram_login_method: wizardPlat === 'instagram' ? igMethod : undefined,
      });
      setClientSecret('');
      notify(`${wizardPlat.toUpperCase()} OAuth ayarları Windows DPAPI kasasına şifreli kaydedildi.`, 'ok');
      await loadAll();
    } catch (err: any) {
      notify(err?.message || 'OAuth ayarları kaydedilemedi', 'error');
    } finally {
      setBusyKey(null);
    }
  };

  const handleStartOAuth = async (platform: PlatKey) => {
    setBusyKey(`connect:${platform}`);
    try {
      const method = platform === 'instagram' ? igMethod : 'oauth2_pkce';
      const res = await api.connectAccount(platform, method);
      const authUrl = res.authorization_url || res.authorize_url;
      if (authUrl) {
        window.open(authUrl, '_blank', 'noopener,noreferrer');
        notify(`${platform.toUpperCase()} resmî yetkilendirme ekranı tarayıcıda açıldı.`, 'info');
        await loadAll();
      } else {
        notify(res.message || 'OAuth kurulumu eksik — lütfen önce kurulum sihirbazını tamamlayın.', 'error');
        openWizardFor(platform);
      }
    } catch (err: any) {
      notify(err?.message || 'OAuth akışı başlatılamadı', 'error');
    } finally {
      setBusyKey(null);
    }
  };

  const handleTestAccount = async (id: string) => {
    setBusyKey(`test:${id}`);
    try {
      const r = await api.testAccount(id);
      notify(
        r.healthy
          ? `${r.display_name} bağlantısı sağlıklı (${r.can_publish ? 'Yayımlayabilir' : 'İzin eksik'}).`
          : `${r.display_name} bağlantısı geçersiz veya süresi dolmuş — yeniden bağlanın.`,
        r.healthy ? 'ok' : 'error',
      );
      await loadAll();
    } catch (err: any) {
      notify(err?.message || 'Test başarısız', 'error');
    } finally {
      setBusyKey(null);
    }
  };

  const handleRefreshToken = async (id: string) => {
    setBusyKey(`refresh:${id}`);
    try {
      await api.refreshAccountToken(id);
      notify('Oturum belirteci yenilendi.', 'ok');
      await loadAll();
    } catch (err: any) {
      notify(err?.message || 'Belirteç yenilenemedi', 'error');
    } finally {
      setBusyKey(null);
    }
  };

  const handleToggleAutoPublish = async (acc: any) => {
    setBusyKey(`perm:${acc.id}`);
    try {
      await api.updateAccountPermissions(acc.id, { auto_publish_allowed: !acc.auto_publish_allowed });
      notify('Otomatik yayın izni güncellendi.', 'ok');
      await loadAll();
    } catch (err: any) {
      notify(err?.message || 'İzin güncellenemedi', 'error');
    } finally {
      setBusyKey(null);
    }
  };

  const handleDisconnect = async (id: string) => {
    setBusyKey(`disc:${id}`);
    try {
      await api.disconnectAccount(id);
      notify('Hesap bağlantısı kesildi ve yerel belirteç temizlendi.', 'info');
      await loadAll();
    } catch (err: any) {
      notify(err?.message || 'Bağlantı kesilemedi', 'error');
    } finally {
      setBusyKey(null);
    }
  };

  const copyText = async (txt: string, label: string) => {
    try {
      await navigator.clipboard.writeText(txt);
      notify(`${label} panoya kopyalandı.`, 'ok');
    } catch {
      notify('Panoya kopyalanamadı', 'error');
    }
  };

  const activeDiag = diag?.platforms?.[wizardPlat];
  const realConnectedCount = accounts.filter((a) => a.connected).length;

  return (
    <section className="vf4-page" data-testid="page-accounts">
      <div className="vf4-page-header">
        <div>
          <div className="vf4-eyebrow">RESMÎ OAUTH 2.0 + PKCE · WINDOWS DPAPI ŞİFRELİ KASA</div>
          <h1 className="vf4-page-title">Sosyal Medya Hesapları & Kurulum</h1>
          <p className="vf4-page-sub">
            Gerçek bağlı hesaplar: <strong>{realConnectedCount}</strong>. OAuth istemcisi yapılandırılmadan hiçbir hesap sahte olarak &quot;Bağlı&quot; gösterilmez.
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button
            type="button"
            className="vf4-btn-secondary"
            data-testid="btn-toggle-oauth-wizard"
            onClick={() => setWizardOpen((v) => !v)}
          >
            <Wrench size={15} /> {wizardOpen ? 'Kurulum Sihirbazını Gizle' : 'OAuth Kurulum Sihirbazı'}
          </button>
          <button type="button" className="vf4-btn-ghost" onClick={loadAll} aria-label="Yenile"><RefreshCw size={15} /></button>
        </div>
      </div>

      {/* 3 PLATFORM CONNECTION CARDS */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(290px, 1fr))', gap: 14, marginBottom: 18 }}>
        {(['youtube', 'instagram', 'tiktok'] as PlatKey[]).map((pkey) => {
          const card = platformCards[pkey] || {};
          const pDiag = diag?.platforms?.[pkey];
          const st = STATE_STYLES[card.state || 'setup_missing'] || { label: card.status_label_tr || 'Bilinmiyor', cls: 'muted' };
          return (
            <div key={pkey} className="vf4-surface-card" data-testid={`platform-card-${pkey}`}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                <strong style={{ fontSize: '1.05rem', textTransform: 'capitalize' }}>{pkey}</strong>
                <span className={`vf4-status-dot ${st.cls}`}>{card.status_label_tr || st.label}</span>
              </div>
              <p className="vf4-muted" style={{ fontSize: '0.82rem', minHeight: 38, margin: '0 0 10px 0' }}>
                {card.reason_tr || 'Durum doğrulanıyor...'}
              </p>

              {/* 3 STRICTLY SEPARATED CAPABILITY PILLS */}
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 12 }}>
                <span className={`vf4-badge ${card.connected ? 'ok' : ''}`}>Bağlı: {card.connected ? 'Evet' : 'Hayır'}</span>
                <span className={`vf4-badge ${card.can_publish ? 'ok' : ''}`}>Yayımlayabilir: {card.can_publish ? 'Evet' : 'Hayır'}</span>
                <span className={`vf4-badge ${card.can_auto_publish ? 'ok' : ''}`}>Otomatik: {card.can_auto_publish ? 'Açık' : 'Kapalı'}</span>
              </div>

              {pkey === 'instagram' && (
                <div style={{ marginBottom: 10 }}>
                  <label className="vf4-label" style={{ fontSize: '0.76rem' }}>Instagram Giriş Yöntemi</label>
                  <select
                    className="vf4-input"
                    style={{ padding: '6px 10px', fontSize: '0.82rem' }}
                    data-testid="ig-login-method-select"
                    value={igMethod}
                    onChange={(e) => setIgMethod(e.target.value as any)}
                  >
                    <option value="instagram_login">Instagram Login (Facebook Sayfası gerekmez)</option>
                    <option value="facebook_login">Facebook Login (Bağlı Sayfa gerektirir)</option>
                  </select>
                </div>
              )}

              {pDiag && !pDiag.redirect_uri_match && (
                <div className="vf4-alert danger" style={{ marginBottom: 10, fontSize: '0.78rem', padding: '8px 10px' }}>
                  <AlertTriangle size={14} /> Redirect URI uyuşmazlığı tespit edildi!
                </div>
              )}

              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <button
                  type="button"
                  className="vf4-btn-primary"
                  style={{ padding: '7px 14px', fontSize: '0.82rem' }}
                  data-testid={`btn-connect-${pkey}`}
                  disabled={busyKey === `connect:${pkey}`}
                  onClick={() => handleStartOAuth(pkey)}
                >
                  <Link2 size={14} /> Resmî OAuth ile Bağlan
                </button>
                <button
                  type="button"
                  className="vf4-btn-ghost"
                  style={{ padding: '7px 12px', fontSize: '0.82rem' }}
                  data-testid={`btn-wizard-${pkey}`}
                  onClick={() => openWizardFor(pkey)}
                >
                  <KeyRound size={14} /> Kurulum
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {/* PLATFORM OAUTH SETUP WIZARD & REDIRECT URI DIAGNOSTICS */}
      {wizardOpen && (
        <div className="vf4-surface-card" style={{ marginBottom: 18 }} data-testid="oauth-setup-wizard">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 12 }}>
            <div>
              <strong>Platform OAuth Kurulum Sihirbazı & Redirect URI Tanısı</strong>
              <div className="vf4-muted" style={{ fontSize: '0.78rem' }}>
                {diag?.precedence_note_tr}
              </div>
            </div>
            <div style={{ display: 'flex', gap: 6 }}>
              {(['youtube', 'instagram', 'tiktok'] as PlatKey[]).map((p) => (
                <button
                  key={p}
                  type="button"
                  className={`vf4-pill ${wizardPlat === p ? 'active' : ''}`}
                  onClick={() => openWizardFor(p)}
                >
                  {p.toUpperCase()}
                </button>
              ))}
            </div>
          </div>

          {activeDiag && (
            <div className="vf4-two-col" style={{ gap: 16 }}>
              <form onSubmit={handleSaveWizard} className="vf4-form-grid" style={{ gap: 10 }}>
                <div className="vf4-mini-card">
                  <div style={{ fontSize: '0.78rem', color: 'var(--vf4-ink-2)', marginBottom: 4 }}>
                    Geliştirici Portalına Birebir Kopyalanacak Redirect URI:
                  </div>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <code style={{ fontSize: '0.78rem', wordBreak: 'break-all', flex: 1 }}>{activeDiag.expected_redirect_uri}</code>
                    <button
                      type="button"
                      className="vf4-chip-mini"
                      onClick={() => copyText(activeDiag.expected_redirect_uri, 'Redirect URI')}
                    >
                      <Copy size={12} /> Kopyala
                    </button>
                  </div>
                </div>

                <div>
                  <label className="vf4-label">
                    {wizardPlat === 'youtube' ? 'Google Client ID' : wizardPlat === 'instagram' ? 'Meta App ID' : 'TikTok Client Key'}
                    {' '}
                    <span className="vf4-badge" style={{ marginLeft: 6 }}>Kaynak: {activeDiag.client_id_source}</span>
                  </label>
                  <input
                    type="text"
                    className="vf4-input"
                    data-testid="wizard-client-id"
                    placeholder={activeDiag.client_id_masked ? `Kayıtlı: ${activeDiag.client_id_masked}` : 'İstemci kimliğini yapıştırın'}
                    value={clientId}
                    onChange={(e) => setClientId(e.target.value)}
                  />
                </div>

                <div>
                  <label className="vf4-label">
                    Client Secret / App Secret (Şifreli DPAPI — asla geri gösterilmez)
                    {' '}
                    <span className="vf4-badge" style={{ marginLeft: 6 }}>
                      {activeDiag.client_secret_present ? `Kayıtlı (${activeDiag.client_secret_source})` : 'Eksik'}
                    </span>
                  </label>
                  <input
                    type="password"
                    autoComplete="new-password"
                    className="vf4-input"
                    data-testid="wizard-client-secret"
                    placeholder={activeDiag.client_secret_present ? '•••••••••••• (değiştirmek için yeni değer girin)' : 'Gizli anahtarı girin'}
                    value={clientSecret}
                    onChange={(e) => setClientSecret(e.target.value)}
                  />
                </div>

                <div>
                  <label className="vf4-label">Redirect URI (Varsayılan otomatik doğru ayarlanır)</label>
                  <input
                    type="text"
                    className="vf4-input"
                    data-testid="wizard-redirect-uri"
                    value={redirectUri}
                    onChange={(e) => setRedirectUri(e.target.value)}
                  />
                </div>

                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <button type="submit" className="vf4-btn-primary" data-testid="btn-save-oauth-wizard" disabled={busyKey === 'save_wizard'}>
                    <ShieldCheck size={15} /> DPAPI Kasaya Kaydet & Doğrula
                  </button>
                  <button
                    type="button"
                    className="vf4-btn-ghost"
                    onClick={() => setRedirectUri(activeDiag.expected_redirect_uri)}
                  >
                    Beklenen URI&apos;ye Sıfırla
                  </button>
                </div>
              </form>

              <div className="vf4-mini-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <strong>Canlı Tanılama · {activeDiag.title}</strong>
                  <span className={`vf4-badge ${activeDiag.ready_for_oauth ? 'ok' : 'warn'}`}>
                    {activeDiag.ready_for_oauth ? 'OAuth Hazır' : 'Eksik Adım Var'}
                  </span>
                </div>

                {activeDiag.redirect_uri_match ? (
                  <div style={{ color: 'var(--vf4-ok)', fontSize: '0.82rem', display: 'flex', alignItems: 'center', gap: 6 }}>
                    <CheckCircle2 size={14} /> Redirect URI port, yol ve protokol birebir eşleşiyor.
                  </div>
                ) : (
                  <div className="vf4-alert danger" style={{ fontSize: '0.8rem' }}>
                    <div>
                      <strong>Redirect URI Uyuşmazlığı:</strong>
                      <ul style={{ margin: '4px 0 0 16px', padding: 0 }}>
                        {(activeDiag.redirect_uri_mismatches || []).map((m: string, i: number) => <li key={i}>{m}</li>)}
                      </ul>
                    </div>
                  </div>
                )}

                <div>
                  <div className="vf4-label">Adım Adım Kurulum</div>
                  <ol style={{ margin: 0, paddingLeft: 18, fontSize: '0.8rem', color: 'var(--vf4-ink-2)', display: 'flex', flexDirection: 'column', gap: 5 }}>
                    {(activeDiag.setup_steps_tr || []).map((s: string, i: number) => <li key={i}>{s}</li>)}
                  </ol>
                </div>

                <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 4 }}>
                  <a href={activeDiag.portal_url} target="_blank" rel="noreferrer" className="vf4-chip-mini">
                    Geliştirici Portalı <ExternalLink size={12} />
                  </a>
                  <a href={activeDiag.official_docs_url} target="_blank" rel="noreferrer" className="vf4-chip-mini">
                    Resmî Dokümantasyon <ExternalLink size={12} />
                  </a>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* REGISTERED ACCOUNTS TABLE */}
      <div className="vf4-surface-card">
        <strong style={{ display: 'block', marginBottom: 12 }}>Kayıtlı Platform Hesapları ({accounts.length})</strong>
        {accounts.length === 0 ? (
          <div className="vf4-muted">Henüz bağlanmış sosyal medya hesabı yok. Yukarıdan kurulum tamamlayıp Resmî OAuth ile bağlayabilirsiniz.</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {accounts.map((acc) => (
              <div key={acc.id} className="vf4-mini-card" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                <div>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                    <strong style={{ textTransform: 'uppercase', fontSize: '0.78rem', color: 'var(--vf4-amber)' }}>{acc.platform}</strong>
                    <strong>{acc.display_name}</strong>
                    <span className="vf4-badge">{acc.login_method}</span>
                  </div>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 6 }}>
                    <span className={`vf4-badge ${acc.connected ? 'ok' : ''}`}>Bağlı: {acc.connected ? 'Evet' : 'Hayır'}</span>
                    <span className={`vf4-badge ${acc.can_publish ? 'ok' : ''}`}>Yayımlayabilir: {acc.can_publish ? 'Evet' : 'Hayır'}</span>
                    <span className={`vf4-badge ${acc.can_auto_publish ? 'ok' : ''}`}>Otomatik: {acc.can_auto_publish ? 'Açık' : 'Kapalı'}</span>
                    {acc.last_verified_at && <span className="vf4-muted" style={{ fontSize: '0.74rem' }}>Son doğrulama: {new Date(acc.last_verified_at).toLocaleString('tr-TR')}</span>}
                  </div>
                </div>

                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  <button type="button" className="vf4-chip-mini" disabled={busyKey === `test:${acc.id}`} onClick={() => handleTestAccount(acc.id)}>Test Et</button>
                  <button type="button" className="vf4-chip-mini" disabled={busyKey === `refresh:${acc.id}`} onClick={() => handleRefreshToken(acc.id)}>Yenile</button>
                  {acc.platform !== 'tiktok' && (
                    <button type="button" className="vf4-chip-mini" disabled={busyKey === `perm:${acc.id}`} onClick={() => handleToggleAutoPublish(acc)}>
                      Otomatik Yayın: {acc.auto_publish_allowed ? 'Kapat' : 'Aç'}
                    </button>
                  )}
                  <button type="button" className="vf4-chip-mini danger" disabled={busyKey === `disc:${acc.id}`} onClick={() => handleDisconnect(acc.id)}>
                    <Unplug size={12} /> Bağlantıyı Kes
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
};
