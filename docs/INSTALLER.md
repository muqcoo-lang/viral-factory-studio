# Kurulum Merkezi • Windows x64 önizlemesi

İlk kurulum penceresinde Kurulum Merkezi’ni aç. Daha sonra AI Motorları & Ayarlar → Kurulum Merkezi veya yerel arayüzün /#/ayarlar/kurulum rotasından yeniden ulaşabilirsin. Taramada uygulamanın bildiği konumlar ve yerel sunucular kullanılır. Tüm diskteki dosyalar incelenmez.

1. Model & Disk sekmesinden konumu doğrula ve Kurulum Merkezi'nde Yeniden tara seçeneğini kullan.
2. Tek bir bileşen için Kur, toplu seçim için Önerilen eksikleri kur seçeneğini kullan. İndirme miktarı, hedef ve boş alanı incele. Onayla ve kur ile başlat. Durdur ile iptal et. Kaynak destekliyorsa sonraki denemede yarım indirme devam eder.
3. FFmpeg ve FFprobe ile Blender uygulamanın runtime klasöründe tutulur. Global PATH değiştirilmez. Programlar sürüm komutuyla kontrol edilir. Mevcut dosyaların üzerine yazılmaz.
4. Qwen3 4B ve 8B alternatif GGUF modelleridir. Kurulum sonrası Lemonade çalışıyorsa Lemonade’a ekle düğmesiyle doğrulanmış yerel modeli 127.0.0.1:13305 üzerindeki sunucuya kaydetmeyi dene. AI Router üzerinden seç. Gerçek Lemonade sürümüne göre uyumluluk değişebilir.
5. Wan 2.2 Q4 ve Q5 alternatiflerdir. Eksik UMT5 ve VAE dosyaları onaya eklenir. ComfyUI ve GGUF eklentisi ayrıca gerekir. Real-ESRGAN görüntü büyütme için isteğe bağlıdır. VoxCPM2 dosyalarını çalıştırmak için uyumlu ses ortamı ve PyTorch ayrıca gerekir.

Katalog services/system_center/packages.json içinde sabitlenmiştir. Yeni indirmeler SHA-256 ile doğrulanır. Mevcut model tespiti konum ve boyut kontrolüdür. Bu kontrol, gerçek çıkarım veya GPU uyumluluğu testi değildir. Eski kurulum sihirbazını aynı anda çalıştırma. Üçüncü taraf yazılım ve model koşullarını incele. Windows kurulumunu, gerçek modelleri ve bağlantıları temiz bir test makinesinde doğrula. Çalıştırılmış klasörü veya kişisel verileri dağıtma.
