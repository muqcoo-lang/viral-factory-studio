import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  Archive,
  ArchiveRestore,
  CheckSquare,
  Copy,
  Edit3,
  FolderOpen,
  Grid,
  List,
  MoreHorizontal,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  Square,
  Star,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { api } from '../lib/api';

type LibView = 'all' | 'drafts' | 'ready' | 'favorites' | 'archived' | 'trash';

function formatBytes(n: number): string {
  if (!n || n <= 0) return '0 B';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(2)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

const STATUS_LABELS: Record<string, string> = {
  draft: 'Taslak',
  ready: 'Hazır',
  scheduled: 'Planlandı',
  published: 'Yayınlandı',
};

export const LibraryManagerPage: React.FC<{
  onOpenEditor: (bundleId: string) => void;
  onOpenUpload: () => void;
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}> = ({ onOpenEditor, onOpenUpload, notify }) => {
  const [view, setView] = useState<LibView>('all');
  const [layout, setLayout] = useState<'grid' | 'list'>('grid');
  const [searchQ, setSearchQ] = useState('');
  const [contentType, setContentType] = useState('ALL');
  const [sortBy, setSortBy] = useState<'newest' | 'oldest' | 'title' | 'duration' | 'size'>('newest');

  const [bundles, setBundles] = useState<any[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({
    all: 0,
    drafts: 0,
    ready: 0,
    favorites: 0,
    archived: 0,
    trash: 0,
    missing_files: 0,
  });
  const [autoPurge, setAutoPurge] = useState<{ enabled: boolean; days: number }>({ enabled: false, days: 30 });
  const [loading, setLoading] = useState(false);

  // Selection & Menus
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [drawerItem, setDrawerItem] = useState<any | null>(null);
  const [editTitle, setEditTitle] = useState('');
  const [editCollection, setEditCollection] = useState('');
  const [editTags, setEditTags] = useState('');
  const [editNotes, setEditNotes] = useState('');

  // Undo Trash Toast
  const [undoTrashItem, setUndoTrashItem] = useState<{ id: string; title: string } | null>(null);

  // Permanent Delete Impact Modal (ONLY in Trash!)
  const [permModal, setPermModal] = useState<{ item: any; impact: any; busy: boolean } | null>(null);
  const [bulkPermConfirm, setBulkPermConfirm] = useState<string[] | null>(null);

  const loadBundles = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.listBundlesFiltered({
        view,
        content_type: contentType,
        q: searchQ.trim() || undefined,
        sort: sortBy,
      });
      setBundles(res.bundles || []);
      if (res.counts) setCounts(res.counts);
      if (res.auto_purge) setAutoPurge(res.auto_purge);
    } catch (err: any) {
      notify(err?.message || 'Kütüphane yüklenemedi', 'error');
    } finally {
      setLoading(false);
    }
  }, [view, contentType, searchQ, sortBy, notify]);

  useEffect(() => {
    loadBundles();
    setSelectedIds([]);
    setOpenMenuId(null);
  }, [loadBundles]);

  const openDrawer = (item: any) => {
    setDrawerItem(item);
    setEditTitle(item.title || '');
    setEditCollection(item.collection_name || '');
    setEditTags((item.tags || []).join(', '));
    setEditNotes(item.notes || '');
    setOpenMenuId(null);
  };

  const handleSaveMeta = async () => {
    if (!drawerItem) return;
    try {
      const updated = await api.updateBundle(drawerItem.id, {
        title: editTitle.trim() || drawerItem.title,
        collection_name: editCollection.trim(),
        tags: editTags
          .split(',')
          .map((t) => t.trim())
          .filter(Boolean),
        notes: editNotes,
      });
      setDrawerItem(updated);
      notify('Kütüphane bilgileri kaydedildi.', 'ok');
      await loadBundles();
    } catch (err: any) {
      notify(err?.message || 'Güncelleme başarısız', 'error');
    }
  };

  const handleArchiveToggle = async (item: any) => {
    setOpenMenuId(null);
    try {
      if (item.is_archived) {
        await api.unarchiveBundle(item.id);
        notify(`"${item.title}" arşivden çıkarıldı (önceki durum korundu).`, 'ok');
      } else {
        await api.archiveBundle(item.id);
        notify(`"${item.title}" arşivlendi (durum ve yayın geçmişi korundu).`, 'ok');
      }
      if (drawerItem?.id === item.id) setDrawerItem(null);
      await loadBundles();
    } catch (err: any) {
      notify(err?.message || 'Arşivleme başarısız', 'error');
    }
  };

  const handleFavoriteToggle = async (item: any) => {
    setOpenMenuId(null);
    try {
      const updated = await api.favoriteBundle(item.id, !item.is_favorite);
      if (drawerItem?.id === item.id) setDrawerItem(updated);
      await loadBundles();
    } catch (err: any) {
      notify(err?.message || 'Favori güncellenemedi', 'error');
    }
  };

  const handleMoveToTrash = async (item: any) => {
    setOpenMenuId(null);
    try {
      await api.trashBundle(item.id);
      setUndoTrashItem({ id: item.id, title: item.title });
      if (drawerItem?.id === item.id) setDrawerItem(null);
      notify(`"${item.title}" çöp kutusuna taşındı (dosyalar korundu).`, 'info');
      await loadBundles();
    } catch (err: any) {
      notify(err?.message || 'Çöp kutusuna taşınamadı', 'error');
    }
  };

  const handleRestoreFromTrash = async (id: string, title?: string) => {
    setOpenMenuId(null);
    try {
      await api.restoreBundle(id);
      if (undoTrashItem?.id === id) setUndoTrashItem(null);
      if (drawerItem?.id === id) setDrawerItem(null);
      notify(`"${title || 'Öğe'}" çöp kutusundan geri yüklendi.`, 'ok');
      await loadBundles();
    } catch (err: any) {
      notify(err?.message || 'Geri yüklenemedi', 'error');
    }
  };

  const handleDuplicate = async (item: any) => {
    setOpenMenuId(null);
    try {
      await api.duplicateBundle(item.id);
      notify(`"${item.title}" kopyalandı.`, 'ok');
      await loadBundles();
    } catch (err: any) {
      notify(err?.message || 'Kopyalanamadı', 'error');
    }
  };

  const handleOpenFolder = async (item: any) => {
    setOpenMenuId(null);
    try {
      const r = await api.openBundleFolder(item.id);
      notify(`Klasör açıldı: ${r.folder}`, 'info');
    } catch (err: any) {
      notify(err?.message || 'Klasör açılamadı', 'error');
    }
  };

  const openPermanentDeletePreview = async (item: any) => {
    setOpenMenuId(null);
    try {
      const impact = await api.getBundleDeleteImpact(item.id);
      setPermModal({ item, impact, busy: false });
    } catch (err: any) {
      notify(err?.message || 'Silme etki analizi alınamadı', 'error');
    }
  };

  const executePermanentDelete = async () => {
    if (!permModal || permModal.busy) return;
    setPermModal((p) => (p ? { ...p, busy: true } : null));
    try {
      const res = await api.permanentDeleteBundle(permModal.item.id, true);
      notify(
        `Kalıcı olarak silindi · ${formatBytes(res.reclaimed_bytes || 0)} alan boşaltıldı (${(res.protected_files || []).length} harici/ortak dosya korundu).`,
        'ok',
      );
      if (drawerItem?.id === permModal.item.id) setDrawerItem(null);
      setPermModal(null);
      await loadBundles();
    } catch (err: any) {
      notify(err?.message || 'Kalıcı silme engellendi', 'error');
      setPermModal((p) => (p ? { ...p, busy: false } : null));
    }
  };

  const handleBulkAction = async (
    action: 'archive' | 'unarchive' | 'favorite' | 'trash' | 'restore' | 'permanent_delete',
  ) => {
    if (selectedIds.length === 0) return;
    if (action === 'permanent_delete') {
      setBulkPermConfirm([...selectedIds]);
      return;
    }
    try {
      const res = await api.bulkBundlesAction(selectedIds, action, false);
      notify(
        `Toplu işlem tamamlandı: ${res.succeeded_ids?.length || 0} başarılı` +
          (res.failed?.length ? `, ${res.failed.length} başarısız` : ''),
        res.failed?.length ? 'info' : 'ok',
      );
      setSelectedIds([]);
      await loadBundles();
    } catch (err: any) {
      notify(err?.message || 'Toplu işlem başarısız', 'error');
    }
  };

  const executeBulkPermanentDelete = async () => {
    if (!bulkPermConfirm) return;
    try {
      const res = await api.bulkBundlesAction(bulkPermConfirm, 'permanent_delete', true);
      notify(
        `Toplu kalıcı silme: ${res.succeeded_ids?.length || 0} silindi (${formatBytes(res.reclaimed_bytes || 0)}), ${res.failed?.length || 0} korundu/engellendi.`,
        res.failed?.length ? 'info' : 'ok',
      );
      setBulkPermConfirm(null);
      setSelectedIds([]);
      await loadBundles();
    } catch (err: any) {
      notify(err?.message || 'Toplu kalıcı silme başarısız', 'error');
    }
  };

  const handleReconcileFiles = async () => {
    try {
      const r = await api.reconcileBundleFiles();
      notify(`Dosya doğrulaması: ${r.present_count} mevcut, ${r.missing_count} eksik dosya.`, r.missing_count > 0 ? 'info' : 'ok');
      await loadBundles();
    } catch (err: any) {
      notify(err?.message || 'Doğrulama başarısız', 'error');
    }
  };

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const tabs: Array<{ id: LibView; label: string; count: number }> = [
    { id: 'all', label: 'Tümü', count: counts.all || 0 },
    { id: 'drafts', label: 'Taslaklar', count: counts.drafts || 0 },
    { id: 'ready', label: 'Hazır', count: counts.ready || 0 },
    { id: 'favorites', label: 'Favoriler', count: counts.favorites || 0 },
    { id: 'archived', label: 'Arşiv', count: counts.archived || 0 },
    { id: 'trash', label: 'Çöp kutusu', count: counts.trash || 0 },
  ];

  return (
    <section className="vf4-page" data-testid="page-library">
      <div className="vf4-page-header">
        <div>
          <div className="vf4-eyebrow">GÜVENLİ MEDYA KÜTÜPHANESİ · ARŞİV & ÇÖP KUTUSU</div>
          <h1 className="vf4-page-title">Kütüphane</h1>
          <p className="vf4-page-sub">
            Arşivleme video durumunu ve yayın geçmişini bozmaz. Varsayılan silme işlemi Çöp kutusuna taşır; kalıcı silme yalnızca Çöp kutusundan onaylı yapılır.
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button type="button" className="vf4-btn-secondary" onClick={onOpenUpload}>
            <Upload size={15} /> Video Yükle
          </button>
          <button type="button" className="vf4-btn-ghost" onClick={handleReconcileFiles} title="Diskteki eksik dosyaları tara">
            <RefreshCw size={15} /> Dosyaları Doğrula
          </button>
        </div>
      </div>

      {/* UNDO SOFT TRASH BANNER */}
      {undoTrashItem && (
        <div className="vf4-alert info" role="status" style={{ marginBottom: 14 }} data-testid="undo-trash-banner">
          <span><strong>{undoTrashItem.title}</strong> çöp kutusuna taşındı. Dosyalar diskte korunuyor.</span>
          <div style={{ display: 'flex', gap: 8 }}>
            <button
              type="button"
              className="vf4-btn-primary"
              style={{ padding: '5px 12px', fontSize: '0.8rem' }}
              data-testid="btn-undo-trash"
              onClick={() => handleRestoreFromTrash(undoTrashItem.id, undoTrashItem.title)}
            >
              <RotateCcw size={13} /> Geri Al
            </button>
            <button type="button" className="vf4-chip-mini" onClick={() => setUndoTrashItem(null)} aria-label="Kapat"><X size={13} /></button>
          </div>
        </div>
      )}

      {/* VIEW TABS */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 14 }}>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }} role="tablist" aria-label="Kütüphane Görünümleri">
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={view === t.id}
              data-testid={`lib-tab-${t.id}`}
              className={`vf4-pill ${view === t.id ? 'active' : ''}`}
              onClick={() => setView(t.id)}
            >
              <span>{t.label}</span>
              <span className="vf4-tab-count">{t.count}</span>
            </button>
          ))}
        </div>

        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <div className="vf4-search-inline">
            <Search size={14} />
            <input
              type="search"
              placeholder="Başlık, etiket, koleksiyon ara..."
              value={searchQ}
              onChange={(e) => setSearchQ(e.target.value)}
            />
          </div>
          <select className="vf4-input" style={{ width: 'auto', padding: '7px 10px' }} value={contentType} onChange={(e) => setContentType(e.target.value)} aria-label="Tür filtresi">
            <option value="ALL">Tüm Türler</option>
            <option value="SINGLE">Tekli Video</option>
            <option value="HYBRID_PRO">Hibrit 2D+3D</option>
            <option value="STORY_EPISODE">Hikâye Bölümü</option>
            <option value="MANUAL_UPLOAD">Manuel Yükleme</option>
          </select>
          <select className="vf4-input" style={{ width: 'auto', padding: '7px 10px' }} value={sortBy} onChange={(e) => setSortBy(e.target.value as any)} aria-label="Sıralama">
            <option value="newest">En Yeni</option>
            <option value="oldest">En Eski</option>
            <option value="title">Başlık (A-Z)</option>
            <option value="duration">Süre (Uzun)</option>
            <option value="size">Boyut (Büyük)</option>
          </select>
          <div style={{ display: 'flex', gap: 4 }}>
            <button type="button" className={`vf4-chip-mini ${layout === 'grid' ? 'locked' : ''}`} onClick={() => setLayout('grid')} aria-label="Kart görünümü"><Grid size={14} /></button>
            <button type="button" className={`vf4-chip-mini ${layout === 'list' ? 'locked' : ''}`} onClick={() => setLayout('list')} aria-label="Liste görünümü"><List size={14} /></button>
          </div>
        </div>
      </div>

      {/* TRASH POLICY INFO BAR */}
      {view === 'trash' && (
        <div className="vf4-surface-card" style={{ marginBottom: 14, display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <div style={{ fontSize: '0.84rem' }}>
            <strong>Çöp Kutusu Güvenlik Politikası:</strong> Otomatik temizleme varsayılan olarak <strong>{autoPurge.enabled ? `Açık (${autoPurge.days} gün)` : 'Kapalı'}</strong>. Kalıcı silme yalnızca bu sekmeden, dosya etki önizlemesi ve açık onayla yapılır.
          </div>
          <button
            type="button"
            className="vf4-chip-mini"
            onClick={async () => {
              const next = !autoPurge.enabled;
              await api.setTrashAutoPurge(next, autoPurge.days || 30);
              setAutoPurge({ enabled: next, days: autoPurge.days || 30 });
              notify(`Çöp kutusu otomatik temizleme: ${next ? 'Açık' : 'Kapalı'}.`, 'info');
            }}
          >
            Otomatik Temizleme: {autoPurge.enabled ? 'Kapat' : 'Aç'}
          </button>
        </div>
      )}

      {/* MULTI-SELECT BULK ACTION BAR */}
      {selectedIds.length > 0 && (
        <div className="vf4-bulk-bar" data-testid="library-bulk-bar">
          <strong>{selectedIds.length} öğe seçildi</strong>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {view !== 'trash' && view !== 'archived' && (
              <button type="button" className="vf4-chip-mini" onClick={() => handleBulkAction('archive')}><Archive size={13} /> Arşivle</button>
            )}
            {view === 'archived' && (
              <button type="button" className="vf4-chip-mini" onClick={() => handleBulkAction('unarchive')}><ArchiveRestore size={13} /> Arşivden Çıkar</button>
            )}
            {view !== 'trash' && (
              <>
                <button type="button" className="vf4-chip-mini" onClick={() => handleBulkAction('favorite')}><Star size={13} /> Favorile</button>
                <button type="button" className="vf4-chip-mini danger" onClick={() => handleBulkAction('trash')}><Trash2 size={13} /> Çöp Kutusuna Taşı</button>
              </>
            )}
            {view === 'trash' && (
              <>
                <button type="button" className="vf4-chip-mini" onClick={() => handleBulkAction('restore')}><RotateCcw size={13} /> Geri Yükle</button>
                <button type="button" className="vf4-chip-mini danger" onClick={() => handleBulkAction('permanent_delete')}><Trash2 size={13} /> Kalıcı Sil</button>
              </>
            )}
            <button type="button" className="vf4-chip-mini" onClick={() => setSelectedIds([])}>Seçimi Temizle</button>
          </div>
        </div>
      )}

      {/* CONTENT GRID OR LIST */}
      {loading && bundles.length === 0 ? (
        <div className="vf4-surface-card vf4-muted">Kütüphane yükleniyor...</div>
      ) : bundles.length === 0 ? (
        <div className="vf4-surface-card vf4-muted">
          Bu görünümde video bulunmuyor.
        </div>
      ) : layout === 'grid' ? (
        <div className="vf4-lib-grid">
          {bundles.map((b) => {
            const isSel = selectedIds.includes(b.id);
            const menuOpen = openMenuId === b.id;
            return (
              <article key={b.id} className={`vf4-lib-card ${isSel ? 'selected' : ''}`} data-testid={`bundle-card-${b.id}`}>
                <div className="vf4-lib-thumb" onClick={() => openDrawer(b)}>
                  {b.selected_cover_url ? (
                    <img src={b.selected_cover_url} alt={b.title} loading="lazy" onError={(e) => ((e.target as HTMLImageElement).style.display = 'none')} />
                  ) : null}
                  <div className="vf4-lib-thumb-overlay">
                    <button
                      type="button"
                      className="vf4-icon-pill-sm"
                      onClick={(e) => {
                        e.stopPropagation();
                        toggleSelect(b.id);
                      }}
                      aria-label="Seç"
                    >
                      {isSel ? <CheckSquare size={15} /> : <Square size={15} />}
                    </button>
                    <button
                      type="button"
                      className={`vf4-icon-pill-sm ${b.is_favorite ? 'star-on' : ''}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        handleFavoriteToggle(b);
                      }}
                      aria-label="Favori"
                    >
                      <Star size={15} fill={b.is_favorite ? 'currentColor' : 'none'} />
                    </button>
                  </div>
                  <span className="vf4-duration-chip">{Math.round(b.duration_sec || 0)} sn</span>
                </div>

                <div className="vf4-lib-body">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 6 }}>
                    <button type="button" className="vf4-title-link" onClick={() => openDrawer(b)}>
                      {b.title}
                    </button>
                    <div style={{ position: 'relative' }}>
                      <button
                        type="button"
                        className="vf4-chip-mini"
                        data-testid={`bundle-menu-btn-${b.id}`}
                        aria-label="İşlem menüsü"
                        onClick={() => setOpenMenuId(menuOpen ? null : b.id)}
                      >
                        <MoreHorizontal size={15} />
                      </button>
                      {menuOpen && (
                        <div className="vf4-dropdown-menu" role="menu">
                          <button type="button" role="menuitem" onClick={() => openDrawer(b)}><Edit3 size={13} /> Detay / Düzenle</button>
                          <button type="button" role="menuitem" onClick={() => { setOpenMenuId(null); onOpenEditor(b.id); }}>Sahne Editöründe Aç</button>
                          <button type="button" role="menuitem" onClick={() => handleOpenFolder(b)}><FolderOpen size={13} /> Klasörü Aç</button>
                          <button type="button" role="menuitem" onClick={() => handleDuplicate(b)}><Copy size={13} /> Kopyala</button>
                          {!b.is_trashed && (
                            <button type="button" role="menuitem" onClick={() => handleArchiveToggle(b)}>
                              {b.is_archived ? <ArchiveRestore size={13} /> : <Archive size={13} />}
                              {b.is_archived ? 'Arşivden Çıkar' : 'Arşivle'}
                            </button>
                          )}
                          {!b.is_trashed ? (
                            <button type="button" role="menuitem" className="danger" onClick={() => handleMoveToTrash(b)}>
                              <Trash2 size={13} /> Çöp Kutusuna Taşı
                            </button>
                          ) : (
                            <>
                              <button type="button" role="menuitem" onClick={() => handleRestoreFromTrash(b.id, b.title)}>
                                <RotateCcw size={13} /> Geri Yükle
                              </button>
                              <button type="button" role="menuitem" className="danger" onClick={() => openPermanentDeletePreview(b)}>
                                <Trash2 size={13} /> Kalıcı Sil...
                              </button>
                            </>
                          )}
                        </div>
                      )}
                    </div>
                  </div>

                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 8 }}>
                    <span className="vf4-badge">{STATUS_LABELS[b.status] || b.status}</span>
                    {b.is_archived && <span className="vf4-badge warn">Arşivli</span>}
                    {b.is_trashed && <span className="vf4-badge danger">Çöpte</span>}
                    {b.missing_file && <span className="vf4-badge danger">Dosya eksik</span>}
                    <span className="vf4-muted" style={{ fontSize: '0.75rem' }}>{formatBytes(b.file_size_bytes)}</span>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      ) : (
        <div className="vf4-surface-card" style={{ padding: 0, overflowX: 'auto' }}>
          <table className="vf4-table">
            <thead>
              <tr>
                <th style={{ width: 34 }} />
                <th>Başlık</th>
                <th>Durum</th>
                <th>Süre</th>
                <th>Boyut</th>
                <th>İşlemler</th>
              </tr>
            </thead>
            <tbody>
              {bundles.map((b) => (
                <tr key={b.id}>
                  <td>
                    <input type="checkbox" checked={selectedIds.includes(b.id)} onChange={() => toggleSelect(b.id)} aria-label={`Seç ${b.title}`} />
                  </td>
                  <td>
                    <button type="button" className="vf4-title-link" onClick={() => openDrawer(b)}>{b.title}</button>
                    {b.missing_file && <span className="vf4-badge danger" style={{ marginLeft: 8 }}>Dosya eksik</span>}
                  </td>
                  <td>
                    <span className="vf4-badge">{STATUS_LABELS[b.status] || b.status}</span>
                    {b.is_archived && <span className="vf4-badge warn" style={{ marginLeft: 4 }}>Arşiv</span>}
                  </td>
                  <td>{Math.round(b.duration_sec || 0)} sn</td>
                  <td>{formatBytes(b.file_size_bytes)}</td>
                  <td>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      <button type="button" className="vf4-chip-mini" onClick={() => openDrawer(b)}>Detay</button>
                      {!b.is_trashed ? (
                        <>
                          <button type="button" className="vf4-chip-mini" onClick={() => handleArchiveToggle(b)}>
                            {b.is_archived ? 'Arşivden Çıkar' : 'Arşivle'}
                          </button>
                          <button type="button" className="vf4-chip-mini danger" onClick={() => handleMoveToTrash(b)}>Sil (Çöpe)</button>
                        </>
                      ) : (
                        <>
                          <button type="button" className="vf4-chip-mini" onClick={() => handleRestoreFromTrash(b.id, b.title)}>Geri Yükle</button>
                          <button type="button" className="vf4-chip-mini danger" onClick={() => openPermanentDeletePreview(b)}>Kalıcı Sil</button>
                        </>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* DETAIL DRAWER (IDENTICAL ACTIONS TO CARD MENU) */}
      {drawerItem && (
        <div className="vf4-modal-backdrop" onClick={() => setDrawerItem(null)}>
          <aside className="vf4-drawer" role="dialog" aria-modal="true" aria-label="Video Detayı" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}>
              <strong>Video Detayı</strong>
              <button type="button" className="vf4-chip-mini" onClick={() => setDrawerItem(null)} aria-label="Kapat"><X size={15} /></button>
            </div>
            {drawerItem.video_url ? (
              <video controls src={drawerItem.video_url} style={{ width: '100%', borderRadius: 12, maxHeight: 300, background: '#000', marginBottom: 14 }} />
            ) : (
              <div className="vf4-alert danger" style={{ marginBottom: 14 }}>
                <AlertTriangle size={15} /> Video dosyası diskte bulunamadı ({drawerItem.video_path}).
              </div>
            )}

            <div className="vf4-form-grid" style={{ gap: 10 }}>
              <div>
                <label className="vf4-label">Başlık</label>
                <input className="vf4-input" value={editTitle} onChange={(e) => setEditTitle(e.target.value)} />
              </div>
              <div className="vf4-two-col">
                <div>
                  <label className="vf4-label">Koleksiyon</label>
                  <input className="vf4-input" placeholder="Örn: Uzay Serisi" value={editCollection} onChange={(e) => setEditCollection(e.target.value)} />
                </div>
                <div>
                  <label className="vf4-label">Etiketler (virgülle)</label>
                  <input className="vf4-input" placeholder="bilim, shorts, 3d" value={editTags} onChange={(e) => setEditTags(e.target.value)} />
                </div>
              </div>
              <div>
                <label className="vf4-label">Notlar</label>
                <textarea rows={2} className="vf4-input" value={editNotes} onChange={(e) => setEditNotes(e.target.value)} />
              </div>
              <button type="button" className="vf4-btn-primary" onClick={handleSaveMeta}>Bilgileri Kaydet</button>
            </div>

            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 16, paddingTop: 14, borderTop: '1px solid var(--vf4-border)' }}>
              <button type="button" className="vf4-chip-mini" onClick={() => onOpenEditor(drawerItem.id)}>Editörde Aç</button>
              <button type="button" className="vf4-chip-mini" onClick={() => handleOpenFolder(drawerItem)}><FolderOpen size={13} /> Klasörü Aç</button>
              <button type="button" className="vf4-chip-mini" onClick={() => handleDuplicate(drawerItem)}><Copy size={13} /> Kopyala</button>
              <button type="button" className="vf4-chip-mini" onClick={() => handleFavoriteToggle(drawerItem)}>
                <Star size={13} /> {drawerItem.is_favorite ? 'Favoriden Çıkar' : 'Favorile'}
              </button>
              {!drawerItem.is_trashed && (
                <button type="button" className="vf4-chip-mini" onClick={() => handleArchiveToggle(drawerItem)}>
                  {drawerItem.is_archived ? 'Arşivden Çıkar' : 'Arşivle'}
                </button>
              )}
              {!drawerItem.is_trashed ? (
                <button type="button" className="vf4-chip-mini danger" onClick={() => handleMoveToTrash(drawerItem)}>Çöp Kutusuna Taşı</button>
              ) : (
                <>
                  <button type="button" className="vf4-chip-mini" onClick={() => handleRestoreFromTrash(drawerItem.id, drawerItem.title)}>Geri Yükle</button>
                  <button type="button" className="vf4-chip-mini danger" onClick={() => openPermanentDeletePreview(drawerItem)}>Kalıcı Sil...</button>
                </>
              )}
            </div>
          </aside>
        </div>
      )}

      {/* SAFE PERMANENT DELETE IMPACT MODAL */}
      {permModal && (
        <div className="vf4-modal-backdrop" onClick={() => !permModal.busy && setPermModal(null)}>
          <div className="vf4-modal" role="dialog" aria-modal="true" aria-label="Kalıcı Silme Onayı" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
              <ShieldAlert size={20} style={{ color: 'var(--vf4-danger)' }} />
              <strong>Kalıcı Silme Etki Önizlemesi</strong>
            </div>
            <p style={{ fontSize: '0.88rem', color: 'var(--vf4-ink-2)' }}>
              <strong>{permModal.item.title}</strong> için geri alınamaz silme özeti:
            </p>
            {!permModal.impact.can_permanent_delete ? (
              <div className="vf4-alert danger" style={{ marginBottom: 12 }}>
                <div>
                  <strong>Kalıcı silme güvenlik engeline takıldı:</strong>
                  <ul style={{ margin: '6px 0 0 18px', padding: 0 }}>
                    {(permModal.impact.blocking_reasons_tr || []).map((r: string, i: number) => (
                      <li key={i}>{r}</li>
                    ))}
                  </ul>
                </div>
              </div>
            ) : (
              <div className="vf4-mini-card" style={{ marginBottom: 12, fontSize: '0.82rem' }}>
                <div>Diskten silinecek uygulama dosyası: <strong>{(permModal.impact.files_to_delete || []).length}</strong> ({formatBytes(permModal.impact.reclaimable_bytes)})</div>
                <div style={{ marginTop: 4 }}>Korunacak harici / ortak / symlink dosya: <strong>{(permModal.impact.protected_files || []).length}</strong></div>
              </div>
            )}
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button type="button" className="vf4-btn-ghost" disabled={permModal.busy} onClick={() => setPermModal(null)}>Vazgeç</button>
              <button
                type="button"
                className="vf4-btn-danger"
                data-testid="btn-confirm-permanent-delete"
                disabled={!permModal.impact.can_permanent_delete || permModal.busy}
                onClick={executePermanentDelete}
              >
                {permModal.busy ? 'Siliniyor...' : 'Kalıcı Olarak Sil'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* SECOND CONFIRMATION MODAL FOR BULK PERMANENT DELETE */}
      {bulkPermConfirm && (
        <div className="vf4-modal-backdrop" onClick={() => setBulkPermConfirm(null)}>
          <div className="vf4-modal" role="dialog" aria-modal="true" aria-label="Toplu Kalıcı Silme Onayı" onClick={(e) => e.stopPropagation()}>
            <strong style={{ display: 'block', marginBottom: 8 }}>Toplu Kalıcı Silme (İkinci Onay)</strong>
            <p style={{ fontSize: '0.88rem', color: 'var(--vf4-ink-2)' }}>
              Seçili <strong>{bulkPermConfirm.length}</strong> öğe kalıcı olarak silinecek. Aktif iş/yayın bağlantılı, harici veya ortak kullanılan dosyalar otomatik korunacaktır. Onaylıyor musunuz?
            </p>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button type="button" className="vf4-btn-ghost" onClick={() => setBulkPermConfirm(null)}>Vazgeç</button>
              <button type="button" className="vf4-btn-danger" onClick={executeBulkPermanentDelete}>Evet, Kalıcı Sil</button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
};
