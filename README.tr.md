# Viral Factory AI Studio

[English](README.md) · [Doğrulama kapsamı](docs/STATUS.md) · [Katkı](CONTRIBUTING.md) · [Güvenlik](SECURITY.md)

**7.0 kaynak önizlemesi** • Windows masaüstü, React, FastAPI ve .NET 8

Kısa videolar için fikir, senaryo, sahne düzenleme, seslendirme ve kalite kontrol araçlarını aynı çalışma alanında toplar. Taslağını elle düzenleyebilir, 2D, 3D ve gerçekçi görsel seçeneklerini inceleyebilirsin. Ağır model işleri için tek yuvalı kuyruk kullanılır. Ekran kartının gerçek bellek kullanımı, seçtiğin modele ve harici sunuculara bağlıdır.

## Yerel önizleme

Python 3.12, Node.js 24 ve npm kurulu olmalı. Çalışma sürücüsünde en az 10 GiB boş alan bırak. Proje klasöründe PowerShell aç.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
npm --prefix apps/studio ci
npm --prefix apps/studio run build
.\.venv\Scripts\python.exe scripts/dev_local.py
```

Tarayıcıdan [stüdyoya](http://127.0.0.1:8787/) gir. [API durumunu](http://127.0.0.1:8787/api/v1/health) kontrol et. İlk denemede örnek bir taslak oluştur ve sahne metnini düzenle. Durdurmak için Ctrl+C kullan. Arayüzü değiştirirsen yeniden derle.

Geliştirme başlatıcısı SQLite ve medya için `.dev-state/`, diğer çalışma verileri için `data/` kullanır. VF ortam değişkenlerini ve .env dosyasını yüklemez. Yayın gönderimi simülasyona ayarlıdır. Buluta otomatik geçiş kapalıdır. Trend kaynakları ve isteğe bağlı dış servisler internete bağlanabilir. İlk denemede gerçek hesap, ses örneği veya API anahtarı ekleme.

## Test

```powershell
.\.venv\Scripts\python.exe scripts/check_preview.py
npm --prefix apps/studio test -- --maxWorkers=2 --minWorkers=1
```

Gerçek video üretiminde FFmpeg, model ağırlıkları, uygun GPU sürücüsü ve seçilen akışa göre Blender veya yerel model sunucusu gerekebilir. Bunlar kaynak paketinde yok. Windows kurulumunu ve GPU ile uçtan uca üretimi kendi test ortamında ayrıca doğrula.

Kök dizindeki LICENSE dosyası varsa proje kodu için oradaki koşullar geçerlidir. Yoksa yeniden dağıtım için hak sahibinden izin al. Dış bileşenlerin koşulları ayrıca değerlendirilir.

## Kurulum Merkezi

**AI Motorları & Ayarlar → Kurulum Merkezi** ile yerel araçları ve modelleri kontrol et. [İndirme ve çalışma ortamı rehberi](docs/INSTALLER.md).
