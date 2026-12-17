import React, { useRef, useState } from 'react';
import { Download, Eye, EyeOff, Pause, Play, Volume2, VolumeX } from 'lucide-react';

interface VideoPlayer916Props {
  src: string;
  poster?: string;
  downloadUrl?: string;
  title: string;
}

export const VideoPlayer916: React.FC<VideoPlayer916Props> = ({ src, poster, downloadUrl, title }) => {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(false);
  const [rate, setRate] = useState(1);
  const [showSafeZone, setShowSafeZone] = useState(true);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);

  const togglePlay = () => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) {
      void v.play();
      setPlaying(true);
    } else {
      v.pause();
      setPlaying(false);
    }
  };

  const cycleRate = () => {
    const rates = [0.5, 1, 1.5, 2];
    const next = rates[(rates.indexOf(rate) + 1) % rates.length];
    setRate(next);
    if (videoRef.current) videoRef.current.playbackRate = next;
  };

  const onSeek = (e: React.ChangeEvent<HTMLInputElement>) => {
    const val = Number(e.target.value);
    if (videoRef.current) {
      videoRef.current.currentTime = val;
      setCurrentTime(val);
    }
  };

  return (
    <div className="stack-sm">
      <div className="video-stage">
        <video
          ref={videoRef}
          src={src}
          poster={poster}
          muted={muted}
          playsInline
          preload="metadata"
          aria-label={title}
          onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
          onLoadedMetadata={(e) => setDuration(e.currentTarget.duration || 0)}
          onEnded={() => setPlaying(false)}
          onClick={togglePlay}
        />
        {showSafeZone && (
          <div className="safe-zone-overlay" aria-hidden="true">
            <div className="safe-zone-top">Üst UI Güvenli Alan (%14)</div>
            <div className="safe-zone-right" />
            <div className="safe-zone-bottom">Alt Başlık / Açıklama UI Alanı (%22)</div>
          </div>
        )}
      </div>

      <div className="stack-sm" style={{ maxWidth: 340, margin: '0 auto', width: '100%' }}>
        <input
          type="range"
          min={0}
          max={duration || 1}
          step={0.05}
          value={currentTime}
          onChange={onSeek}
          aria-label="Video zaman çizelgesi"
        />
        <div className="row-between">
          <div className="row">
            <button type="button" className="btn btn-sm" onClick={togglePlay} aria-label={playing ? 'Duraklat' : 'Oynat'}>
              {playing ? <Pause size={14} /> : <Play size={14} />}
            </button>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setMuted((m) => !m)}
              aria-label={muted ? 'Sesi aç' : 'Sesi kapat'}
            >
              {muted ? <VolumeX size={14} /> : <Volume2 size={14} />}
            </button>
            <button type="button" className="btn btn-sm mono" onClick={cycleRate} aria-label="Oynatma hızı">
              {rate}x
            </button>
            <span className="mono" style={{ color: 'var(--text-muted)' }}>
              {currentTime.toFixed(1)}s / {duration.toFixed(1)}s
            </span>
          </div>
          <div className="row">
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setShowSafeZone((s) => !s)}
              title="9:16 Platform Güvenli Alan Kılavuzları"
            >
              {showSafeZone ? <Eye size={14} /> : <EyeOff size={14} />}
            </button>
            {downloadUrl && (
              <a className="btn btn-sm" href={downloadUrl} download title="MP4 İndir">
                <Download size={14} />
              </a>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
