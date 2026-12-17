import React, { useEffect, useState } from 'react';
import { Plus, Trash2, Users } from 'lucide-react';
import { api } from '../lib/api';

interface Props {
  notify: (msg: string, tone?: 'ok' | 'error' | 'info') => void;
}

export const CharacterLibraryPage: React.FC<Props> = ({ notify }) => {
  const [characters, setCharacters] = useState<any[]>([]);
  const [name, setName] = useState('');
  const [age, setAge] = useState('30lu yaşlar, kararlı ifade');
  const [face, setFace] = useState('keskin gözler, belirgin kaş yapısı');
  const [hair, setHair] = useState('koyu kısa saç');
  const [clothing, setClothing] = useState('koyu gri yün palto ve sade boğazlı kazak');
  const [palette, setPalette] = useState('antrasit, sıcak kehribar, gece mavisi');
  const [seed, setSeed] = useState('42000');

  const refresh = async () => {
    try {
      const res = await api.getV6Characters();
      setCharacters(res.characters || []);
    } catch {}
  };

  useEffect(() => {
    refresh();
  }, []);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) {
      notify('Karakter adı gerekli.', 'error');
      return;
    }
    try {
      await api.saveV6Character({
        name: name.trim(),
        age_appearance: age,
        face_features: face,
        hair,
        clothing,
        color_palette: palette,
        seed: Number(seed) || 42000,
      });
      setName('');
      notify('Character Bible kaydedildi.', 'ok');
      refresh();
    } catch (err: any) {
      notify(err?.message || 'Kaydedilemedi.', 'error');
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <form onSubmit={handleSave} className="ap5-card" style={{ padding: 20, display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
        <div style={{ gridColumn: '1 / -1', fontWeight: 600, fontSize: 15, display: 'flex', alignItems: 'center', gap: 8 }}>
          <Users size={16} /> Yeni Character Bible Profili
        </div>
        <input className="vf4-input" placeholder="Karakter Adı (ör. Kaan)" value={name} onChange={(e) => setName(e.target.value)} />
        <input className="vf4-input" placeholder="Yaş Görünümü" value={age} onChange={(e) => setAge(e.target.value)} />
        <input className="vf4-input" placeholder="Yüz Özellikleri" value={face} onChange={(e) => setFace(e.target.value)} />
        <input className="vf4-input" placeholder="Saç" value={hair} onChange={(e) => setHair(e.target.value)} />
        <input className="vf4-input" placeholder="Kıyafet" value={clothing} onChange={(e) => setClothing(e.target.value)} />
        <input className="vf4-input" placeholder="Renk Paleti" value={palette} onChange={(e) => setPalette(e.target.value)} />
        <input className="vf4-input" type="number" placeholder="Seed" value={seed} onChange={(e) => setSeed(e.target.value)} />
        <button type="submit" className="ap5-btn primary"><Plus size={14} /> Karakter Kaydet</button>
      </form>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))', gap: 12 }}>
        {characters.map((c) => (
          <div key={c.id} className="ap5-card" style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <strong>{c.name}</strong>
              <button
                type="button"
                className="ap5-icon-btn"
                onClick={async () => {
                  await api.deleteV6Character(c.id);
                  refresh();
                }}
              >
                <Trash2 size={14} />
              </button>
            </div>
            <div style={{ fontSize: 12, color: 'var(--ap5-label-2)' }}>Seed: {c.seed} · Ses: {c.voice_profile}</div>
            <div style={{ fontSize: 12.2 }}>{c.prompt_token}</div>
          </div>
        ))}
      </div>
    </div>
  );
};
