/**
 * Explicit Async State Machine for Viral Factory AI Studio 3.1.
 *
 * Strictly distinguishes:
 * - loading       : initial fetch in flight, no verified snapshot yet
 * - fresh         : verified HTTP 200 snapshot with non-empty data
 * - empty         : verified HTTP 200 snapshot explicitly returning 0 items
 * - stale         : transient error after an earlier verified snapshot (preserves last-known data!)
 * - offline       : 5xx / network error / malformed JSON with no verified snapshot
 * - unauthorized  : 401 / 403 session rejected
 */

export type LoadStatus = 'loading' | 'fresh' | 'stale' | 'offline' | 'unauthorized' | 'empty';

export interface ResourceSlice<T> {
  status: LoadStatus;
  data: T | null;
  lastVerifiedAt: string | null;
  errorCode: string | null;
  errorMessage: string | null;
  seq: number;
}

export function createInitialSlice<T>(): ResourceSlice<T> {
  return {
    status: 'loading',
    data: null,
    lastVerifiedAt: null,
    errorCode: null,
    errorMessage: null,
    seq: 0,
  };
}

export function classifyErrorStatus(err: any): 'unauthorized' | 'offline' {
  const status = Number(err?.status || 0);
  const code = String(err?.code || '');
  if (status === 401 || status === 403 || code === 'HTTP_401' || code === 'UNAUTHORIZED') {
    return 'unauthorized';
  }
  return 'offline';
}

export function applySliceSuccess<T>(
  prev: ResourceSlice<T>,
  seq: number,
  data: T,
  isEmpty?: (val: T) => boolean,
  verifiedAt?: string,
): ResourceSlice<T> {
  // Never allow an older out-of-order response to overwrite newer state!
  if (seq < prev.seq) return prev;
  const empty = isEmpty ? isEmpty(data) : false;
  return {
    status: empty ? 'empty' : 'fresh',
    data,
    lastVerifiedAt: verifiedAt || new Date().toISOString(),
    errorCode: null,
    errorMessage: null,
    seq,
  };
}

export function applySliceError<T>(
  prev: ResourceSlice<T>,
  seq: number,
  err: any,
): ResourceSlice<T> {
  if (seq < prev.seq) return prev;
  const kind = classifyErrorStatus(err);
  const code = String(err?.code || (err?.status ? `HTTP_${err.status}` : 'NETWORK_ERROR'));
  const msg = String(err?.message || 'Sunucuya ulaşılamadı');
  // Preserve last-known verified data on transient outage as 'stale' (never wipe 5 bundles to 0!)
  if (prev.data !== null && prev.lastVerifiedAt !== null && kind !== 'unauthorized') {
    return {
      status: 'stale',
      data: prev.data,
      lastVerifiedAt: prev.lastVerifiedAt,
      errorCode: code,
      errorMessage: msg,
      seq,
    };
  }
  return {
    status: kind,
    data: null,
    lastVerifiedAt: prev.lastVerifiedAt,
    errorCode: code,
    errorMessage: msg,
    seq,
  };
}

export function formatShortTime(iso: string | null): string {
  if (!iso) return 'Doğrulanmadı';
  try {
    return new Date(iso).toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  } catch {
    return iso.slice(11, 19);
  }
}

export function statusBadgeLabel(status: LoadStatus): string {
  switch (status) {
    case 'loading':
      return 'Yükleniyor...';
    case 'fresh':
      return 'Güncel';
    case 'empty':
      return 'Boş (Doğrulandı)';
    case 'stale':
      return 'Eski Veri (Çevrimdışı)';
    case 'unauthorized':
      return 'Yetkisiz (401)';
    case 'offline':
      return 'Çevrimdışı';
  }
}
