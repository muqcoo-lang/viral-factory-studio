using System.Diagnostics;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text.Json;
using Microsoft.Win32;

namespace SetupInstaller;

internal static class Program
{
    private const string RegSubKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\ViralFactoryAIStudio7";
    private const string OldRegSubKeyV5 = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\ViralFactoryAIStudio5";
    private const string OldRegSubKeyV4 = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\ViralFactoryAIStudio4";

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

    internal static string DefaultInstallDir =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "ViralFactoryStudio7");

    internal static string DefaultRuntimeRoot =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "ViralFactoryAI");

    internal static string DefaultMediaDir => Path.Combine(DefaultRuntimeRoot, "media");

    [STAThread]
    private static int Main(string[] args)
    {
        bool silent = args.Any(a => a.Equals("--silent", StringComparison.OrdinalIgnoreCase));
        bool noShortcuts = args.Any(a => a.Equals("--no-shortcuts", StringComparison.OrdinalIgnoreCase));
        bool noReg = args.Any(a => a.Equals("--no-reg", StringComparison.OrdinalIgnoreCase));

        string installDir = DefaultInstallDir;
        string mediaDir = DefaultMediaDir;
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (args[i].Equals("--install-dir", StringComparison.OrdinalIgnoreCase)) installDir = args[i + 1];
            else if (args[i].Equals("--media-dir", StringComparison.OrdinalIgnoreCase)) mediaDir = args[i + 1];
        }

        if (silent)
        {
            try
            {
                PerformInstall(installDir, mediaDir, !noShortcuts, !noShortcuts, !noReg, null);
                return 0;
            }
            catch
            {
                return 1;
            }
        }

        ApplicationConfiguration.Initialize();
        Application.Run(new SetupWizardForm(installDir, mediaDir));
        return 0;
    }

    internal static int PerformInstall(
        string installDir,
        string mediaDir,
        bool desktopShortcut,
        bool startMenuShortcut,
        bool registerUninstall,
        Action<int, string>? onProgress)
    {
        if (registerUninstall)
        {
            // Stop any open desktop launcher before upgrading shortcuts/registry (never touches user DB or models!)
            foreach (var proc in Process.GetProcessesByName("ViralFactoryStudio"))
            {
                try { proc.Kill(entireProcessTree: true); } catch { }
            }
        }

        Directory.CreateDirectory(installDir);
        Directory.CreateDirectory(mediaDir);

        onProgress?.Invoke(10, "Kurulum arşivi okunuyor...");
        using var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload_commercial.zip")
            ?? throw new InvalidOperationException("Gömülü ticari kurulum paketi bulunamadı.");

        int count = 0;
        using (var archive = new ZipArchive(stream, ZipArchiveMode.Read))
        {
            int total = Math.Max(1, archive.Entries.Count);
            string fullRoot = Path.GetFullPath(installDir);
            string fullRootWithSep = fullRoot.EndsWith(Path.DirectorySeparatorChar) ? fullRoot : fullRoot + Path.DirectorySeparatorChar;
            for (int idx = 0; idx < archive.Entries.Count; idx++)
            {
                var entry = archive.Entries[idx];
                string rel = entry.FullName.Replace('/', Path.DirectorySeparatorChar);
                if (string.IsNullOrEmpty(rel)) continue;
                string destPath = Path.GetFullPath(Path.Combine(fullRoot, rel));
                // Strict Zip-Slip prevention (with directory separator boundary!)
                if (!destPath.StartsWith(fullRootWithSep, StringComparison.OrdinalIgnoreCase) && !destPath.Equals(fullRoot, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidOperationException($"Güvenlik ihlali (Zip-Slip): {entry.FullName}");

                if (rel.EndsWith(Path.DirectorySeparatorChar))
                {
                    Directory.CreateDirectory(destPath);
                }
                else
                {
                    Directory.CreateDirectory(Path.GetDirectoryName(destPath)!);
                    entry.ExtractToFile(destPath, overwrite: true);
                    count++;
                }
                if (idx % 12 == 0)
                {
                    int pct = 10 + (int)(70.0 * idx / total);
                    onProgress?.Invoke(pct, $"Çıkarılıyor ({count}/{total})...");
                }
            }
        }

        onProgress?.Invoke(84, "Yapılandırma ve Python ortam bağlantıları güncelleniyor...");
        var cfgObj = new
        {
            version = "7.0.0",
            release_channel = "7.0.0-universal-factory",
            install_dir = installDir,
            runtime_root = DefaultRuntimeRoot,
            media_dir = mediaDir,
            api_port = 8787,
            installed_at_utc = DateTime.UtcNow.ToString("O"),
        };
        File.WriteAllText(
            Path.Combine(installDir, "vf_install_config.json"),
            JsonSerializer.Serialize(cfgObj, new JsonSerializerOptions { WriteIndented = true })
        );

        // Only update live runtime venv links & manifest when performing a normal (non-isolated) install
        if (registerUninstall)
        {
            SyncLiveRuntimePaths(installDir);
            CleanupLegacyV4InstallIfDifferent(installDir);
        }

        string mainExe = Path.Combine(installDir, "ViralFactoryStudio.exe");
        string uninstExe = Path.Combine(installDir, "Uninstall-ViralFactoryStudio.exe");
        string icoPath = Path.Combine(installDir, "assets", "studio_icon.ico");
        string iconLoc = File.Exists(icoPath) ? $"{icoPath},0" : $"{mainExe},0";

        onProgress?.Invoke(92, "Kısayollar ve Windows kaldırma kaydı oluşturuluyor...");
        if (desktopShortcut && File.Exists(mainExe))
        {
            string deskDir = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
            foreach (string old in new[] { "Viral Factory AI Studio 4.0.lnk", "Viral Factory Creator Studio 3.0.lnk" })
            {
                string oldLnk = Path.Combine(deskDir, old);
                if (File.Exists(oldLnk)) { try { File.Delete(oldLnk); } catch { } }
            }
            string deskLnk = Path.Combine(deskDir, "Viral Factory AI Studio.lnk");
            CreateShortcut(deskLnk, mainExe, installDir, "Viral Factory AI Studio 7.0", iconLoc);
        }

        if (startMenuShortcut && File.Exists(mainExe))
        {
            string smRoot = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
            foreach (string oldDir in new[] { "Viral Factory AI Studio 4.0", "Viral Factory Creator Studio" })
            {
                string oldPath = Path.Combine(smRoot, oldDir);
                if (Directory.Exists(oldPath)) { try { Directory.Delete(oldPath, true); } catch { } }
            }
            string smDir = Path.Combine(smRoot, "Viral Factory AI Studio");
            Directory.CreateDirectory(smDir);
            CreateShortcut(Path.Combine(smDir, "Viral Factory AI Studio.lnk"), mainExe, installDir, "Viral Factory AI Studio 7.0", iconLoc);
            if (File.Exists(uninstExe))
            {
                CreateShortcut(Path.Combine(smDir, "Kaldır — Viral Factory AI Studio.lnk"), uninstExe, installDir, "Viral Factory AI Studio 7.0 Kaldırıcı", $"{uninstExe},0", $"--install-dir \"{installDir}\"");
            }
        }

        if (registerUninstall && File.Exists(mainExe) && File.Exists(uninstExe))
        {
            try { Registry.CurrentUser.DeleteSubKeyTree(OldRegSubKeyV4, throwOnMissingSubKey: false); } catch { }
            try { Registry.CurrentUser.DeleteSubKeyTree(OldRegSubKeyV5, throwOnMissingSubKey: false); } catch { }
            using var key = Registry.CurrentUser.CreateSubKey(RegSubKey);
            key.SetValue("DisplayName", "Viral Factory AI Studio 7.0");
            key.SetValue("DisplayVersion", "7.0.0");
            key.SetValue("Publisher", "Viral Factory AI");
            key.SetValue("DisplayIcon", File.Exists(icoPath) ? icoPath : $"{mainExe},0");
            key.SetValue("InstallLocation", installDir);
            key.SetValue("UninstallString", $"\"{uninstExe}\" --install-dir \"{installDir}\"");
            key.SetValue("NoModify", 1, RegistryValueKind.DWord);
            key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }

        onProgress?.Invoke(100, $"Kurulum tamamlandı ({count} dosya).");
        return count;
    }

    private static void SyncLiveRuntimePaths(string installDir)
    {
        try
        {
            string sitePkg = Path.Combine(DefaultRuntimeRoot, "runtime", "venv", "Lib", "site-packages");
            if (Directory.Exists(sitePkg))
            {
                File.WriteAllText(
                    Path.Combine(sitePkg, "viralfactory.pth"),
                    $"{installDir}\r\n{Path.Combine(installDir, "apps", "control-api")}\r\n"
                );
                string finder = Path.Combine(sitePkg, "__editable___viral_factory_ai_1_0_0_finder.py");
                if (File.Exists(finder))
                {
                    string escaped = Path.Combine(installDir, "vf_core").Replace("\\", "\\\\");
                    string txt = File.ReadAllText(finder);
                    int mIdx = txt.IndexOf("MAPPING:", StringComparison.Ordinal);
                    if (mIdx >= 0)
                    {
                        int lineEnd = txt.IndexOf('\n', mIdx);
                        if (lineEnd > mIdx)
                        {
                            txt = txt[..mIdx] + $"MAPPING: dict[str, str] = {{'vf_core': '{escaped}'}}\r" + txt[lineEnd..];
                            File.WriteAllText(finder, txt);
                        }
                    }
                }
            }
            string srcManifest = Path.Combine(installDir, "manifests", "dependencies.json");
            string dstManifestDir = Path.Combine(DefaultRuntimeRoot, "manifests");
            if (File.Exists(srcManifest))
            {
                Directory.CreateDirectory(dstManifestDir);
                File.Copy(srcManifest, Path.Combine(dstManifestDir, "dependencies.json"), overwrite: true);
            }
        }
        catch { }
    }

    private static void CleanupLegacyV4InstallIfDifferent(string newInstallDir)
    {
        try
        {
            string oldV4Dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "ViralFactoryStudio4");
            if (!Path.GetFullPath(oldV4Dir).Equals(Path.GetFullPath(newInstallDir), StringComparison.OrdinalIgnoreCase) && Directory.Exists(oldV4Dir))
            {
                Directory.Delete(oldV4Dir, recursive: true);
            }
        }
        catch { }
    }

    private static void CreateShortcut(string lnkPath, string targetExe, string workDir, string desc, string iconLoc, string? args = null)
    {
        string esc(string s) => s.Replace("'", "''");
        string argsStmt = string.IsNullOrWhiteSpace(args) ? "" : $"$s.Arguments = '{esc(args)}'; ";
        string script =
            $"$ws = New-Object -ComObject WScript.Shell; " +
            $"$s = $ws.CreateShortcut('{esc(lnkPath)}'); " +
            $"$s.TargetPath = '{esc(targetExe)}'; " +
            argsStmt +
            $"$s.WorkingDirectory = '{esc(workDir)}'; " +
            $"$s.IconLocation = '{esc(iconLoc)}'; " +
            $"$s.Description = '{esc(desc)}'; $s.Save()";
        try
        {
            var p = Process.Start(new ProcessStartInfo
            {
                FileName = "powershell.exe",
                Arguments = $"-NoProfile -ExecutionPolicy Bypass -Command \"{script}\"",
                UseShellExecute = false,
                CreateNoWindow = true,
            });
            p?.WaitForExit(8000);
        }
        catch { }
    }

    internal static void ApplyDarkTitleBar(IntPtr hwnd)
    {
        try { int v = 1; DwmSetWindowAttribute(hwnd, 20, ref v, sizeof(int)); } catch { }
    }
}

internal sealed class SetupWizardForm : Form
{
    private readonly TextBox _txtInstall;
    private readonly TextBox _txtMedia;
    private readonly CheckBox _chkDesk;
    private readonly CheckBox _chkStart;
    private readonly CheckBox _chkLaunch;
    private readonly ProgressBar _bar;
    private readonly Label _lblStatus;
    private readonly Button _btnInstall;

    public SetupWizardForm(string initInstall, string initMedia)
    {
        Text = "Viral Factory AI Studio 7.0 — Kurulum";
        AutoScaleMode = AutoScaleMode.None;
        ClientSize = new Size(720, 500);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(22, 22, 24);
        ForeColor = Color.White;
        Font = new Font("Segoe UI", 9.5f);
        try { Icon = Icon.ExtractAssociatedIcon(Environment.ProcessPath!); } catch { }
        HandleCreated += (_, _) => Program.ApplyDarkTitleBar(Handle);

        var badge = new Panel { Left = 28, Top = 22, Width = 44, Height = 44, BackColor = Color.FromArgb(10, 132, 255) };
        badge.Controls.Add(new Label { Text = "V", ForeColor = Color.White, Font = new Font("Segoe UI", 16, FontStyle.Bold), Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter });
        var title = new Label { Text = "Viral Factory AI Studio 7.0", Font = new Font("Segoe UI", 15f, FontStyle.Bold), Left = 84, Top = 19, AutoSize = true, UseMnemonic = false };
        var sub = new Label { Text = "Evrensel Yerel/Bulut 3-Slot AI · Slaytsız Wan 2.2 · Telegram Onay Botu · Apple AP5", Font = new Font("Segoe UI", 9f), ForeColor = Color.FromArgb(168, 174, 188), Left = 86, Top = 48, AutoSize = true, UseMnemonic = false };

        var card = new Panel { Left = 28, Top = 84, Width = 664, Height = 266, BackColor = Color.FromArgb(36, 36, 38) };
        card.Controls.Add(new Label { Text = "Uygulama Kurulum Klasörü", ForeColor = Color.FromArgb(180, 186, 200), Left = 18, Top = 16, AutoSize = true, UseMnemonic = false });
        _txtInstall = new TextBox { Left = 18, Top = 38, Width = 528, BackColor = Color.FromArgb(24, 24, 26), ForeColor = Color.White, BorderStyle = BorderStyle.FixedSingle, Text = initInstall };
        var btnBrowseInst = MakeSecondaryBtn("Gözat...", 556, 37, 90, 28);
        btnBrowseInst.Click += (_, _) => { using var dlg = new FolderBrowserDialog { SelectedPath = _txtInstall.Text }; if (dlg.ShowDialog() == DialogResult.OK) _txtInstall.Text = dlg.SelectedPath; };

        card.Controls.Add(new Label { Text = "Video & Medya Depolama Klasörü", ForeColor = Color.FromArgb(180, 186, 200), Left = 18, Top = 78, AutoSize = true, UseMnemonic = false });
        _txtMedia = new TextBox { Left = 18, Top = 100, Width = 528, BackColor = Color.FromArgb(24, 24, 26), ForeColor = Color.White, BorderStyle = BorderStyle.FixedSingle, Text = initMedia };
        var btnBrowseMedia = MakeSecondaryBtn("Gözat...", 556, 99, 90, 28);
        btnBrowseMedia.Click += (_, _) => { using var dlg = new FolderBrowserDialog { SelectedPath = _txtMedia.Text }; if (dlg.ShowDialog() == DialogResult.OK) _txtMedia.Text = dlg.SelectedPath; };

        _chkDesk = new CheckBox { Text = "Masaüstü kısayolu oluştur", Left = 18, Top = 148, AutoSize = true, Checked = true, ForeColor = Color.FromArgb(235, 235, 245) };
        _chkStart = new CheckBox { Text = "Başlat Menüsü kısayolu ve Windows Kaldırma kaydı oluştur", Left = 18, Top = 180, AutoSize = true, Checked = true, ForeColor = Color.FromArgb(235, 235, 245) };
        _chkLaunch = new CheckBox { Text = "Kurulum tamamlanınca Viral Factory AI Studio 7.0'ı başlat", Left = 18, Top = 212, AutoSize = true, Checked = true, ForeColor = Color.FromArgb(235, 235, 245) };
        card.Controls.AddRange(new Control[] { _txtInstall, btnBrowseInst, _txtMedia, btnBrowseMedia, _chkDesk, _chkStart, _chkLaunch });

        var notice = new Label
        {
            Text = "Veri Güvencesi: Kurulum yalnızca uygulama dosyalarını günceller. Mevcut videolarınız, yapay zeka modelleriniz, ayarlarınız ve veritabanınız %100 korunur.",
            ForeColor = Color.FromArgb(164, 173, 192),
            Font = new Font("Segoe UI", 8.8f),
            Left = 28,
            Top = 362,
            Width = 664,
            Height = 36,
            UseMnemonic = false
        };

        _bar = new ProgressBar { Left = 28, Top = 406, Width = 664, Height = 10, Style = ProgressBarStyle.Continuous };
        _lblStatus = new Label { Text = "Kuruluma hazır · Yönetici izni (UAC) gerekmez.", ForeColor = Color.FromArgb(48, 209, 88), Left = 28, Top = 442, Width = 400, AutoSize = true, UseMnemonic = false };

        var btnCancel = MakeSecondaryBtn("Vazgeç", 448, 438, 102, 36);
        btnCancel.Click += (_, _) => Close();
        _btnInstall = new Button { Text = "Kurulumu Başlat", Left = 560, Top = 438, Width = 132, Height = 36, FlatStyle = FlatStyle.Flat, BackColor = Color.FromArgb(10, 132, 255), ForeColor = Color.White, Font = new Font("Segoe UI", 9.5f, FontStyle.Bold) };
        _btnInstall.FlatAppearance.BorderSize = 0;
        _btnInstall.Click += async (_, _) => await RunInstallAsync();

        Controls.AddRange(new Control[] { badge, title, sub, card, notice, _bar, _lblStatus, btnCancel, _btnInstall });
    }

    private static Button MakeSecondaryBtn(string text, int x, int y, int w, int h)
    {
        var b = new Button { Text = text, Left = x, Top = y, Width = w, Height = h, FlatStyle = FlatStyle.Flat, BackColor = Color.FromArgb(44, 44, 46), ForeColor = Color.White };
        b.FlatAppearance.BorderSize = 0;
        return b;
    }

    private async Task RunInstallAsync()
    {
        _btnInstall.Enabled = false;
        string inst = _txtInstall.Text.Trim();
        string med = _txtMedia.Text.Trim();
        if (string.IsNullOrWhiteSpace(inst) || string.IsNullOrWhiteSpace(med))
        {
            MessageBox.Show("Kurulum ve medya klasörü boş bırakılamaz.", "Viral Factory AI Studio 7.0", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            _btnInstall.Enabled = true;
            return;
        }
        bool desk = _chkDesk.Checked;
        bool sm = _chkStart.Checked;
        bool launch = _chkLaunch.Checked;

        try
        {
            await Task.Run(() => Program.PerformInstall(inst, med, desk, sm, true, (pct, msg) =>
            {
                BeginInvoke(() => { _bar.Value = Math.Clamp(pct, 0, 100); _lblStatus.Text = msg; });
            }));

            if (launch)
            {
                string exe = Path.Combine(inst, "ViralFactoryStudio.exe");
                if (File.Exists(exe))
                {
                    Process.Start(new ProcessStartInfo { FileName = exe, WorkingDirectory = inst, UseShellExecute = true });
                }
            }
            Close();
        }
        catch (Exception ex)
        {
            MessageBox.Show($"Kurulum hatası: {ex.Message}", "Viral Factory AI Studio 7.0", MessageBoxButtons.OK, MessageBoxIcon.Error);
            _btnInstall.Enabled = true;
        }
    }
}
