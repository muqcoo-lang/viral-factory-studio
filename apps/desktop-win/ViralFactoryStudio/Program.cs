using System.Diagnostics;
using System.Net;
using System.Net.Http;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text.Json;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using Microsoft.Win32;

namespace ViralFactoryStudio;

internal sealed class InstallConfig
{
    public string Version { get; set; } = "7.0.0";
    public string InstallDir { get; set; } = "";
    public string RuntimeRoot { get; set; } = "";
    public string MediaDir { get; set; } = "";
    public int ApiPort { get; set; } = 8787;
}

internal enum HealthCheckState
{
    HealthyExpectedVersion,
    PortBusyForeignService,
    OfflineOrTimeout,
}

internal sealed record HealthCheckOutcome(
    HealthCheckState State,
    string ObservedStatus,
    string ObservedVersion,
    string Detail
);

[ComImport]
[Guid("EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF")]
[InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
internal interface ITaskbarList3
{
    // ITaskbarList
    [PreserveSig] void HrInit();
    [PreserveSig] void AddTab(IntPtr hwnd);
    [PreserveSig] void DeleteTab(IntPtr hwnd);
    [PreserveSig] void ActivateTab(IntPtr hwnd);
    [PreserveSig] void SetActiveAlt(IntPtr hwnd);
    // ITaskbarList2
    [PreserveSig] void MarkFullscreenWindow(IntPtr hwnd, [MarshalAs(UnmanagedType.Bool)] bool fFullscreen);
    // ITaskbarList3
    [PreserveSig] void SetProgressValue(IntPtr hwnd, ulong ullCompleted, ulong ullTotal);
    [PreserveSig] void SetProgressState(IntPtr hwnd, int tbpFlags);
}

internal static class Program
{
    internal const string ExpectedApiVersion = "7.0.0";

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

    private static readonly List<Process> SpawnedChildren = new();
    private static readonly HttpClient HealthHttp = new() { Timeout = TimeSpan.FromSeconds(2) };

    [STAThread]
    private static int Main(string[] args)
    {
        bool smokeTest = args.Any(a => a.Equals("--smoke-test", StringComparison.OrdinalIgnoreCase));
        bool checkHealthOnly = args.Any(a => a.Equals("--check-health-only", StringComparison.OrdinalIgnoreCase));

        int? portOverride = ParseIntArg(args, "--port");
        string expectedVer = ParseStringArg(args, "--expected-version") ?? ExpectedApiVersion;
        string mutexName = ParseStringArg(args, "--mutex-name") ?? @"Local\ViralFactoryAIStudio7_Singleton";

        if (checkHealthOnly)
        {
            var (_, _, _, cfgPort) = ResolvePaths();
            int targetPort = portOverride ?? cfgPort;
            var outcome = CheckApiHealthSync(targetPort, expectedVer);
            Console.WriteLine(JsonSerializer.Serialize(new
            {
                state = outcome.State.ToString(),
                expected_version = expectedVer,
                observed_status = outcome.ObservedStatus,
                observed_version = outcome.ObservedVersion,
                detail = outcome.Detail,
                port = targetPort,
            }));
            return outcome.State switch
            {
                HealthCheckState.HealthyExpectedVersion => 0,
                HealthCheckState.PortBusyForeignService => 3,
                _ => 2,
            };
        }

        using var singleMutex = new Mutex(true, mutexName, out bool isFirst);
        if (!smokeTest && !isFirst)
        {
            MessageBox.Show(
                "Viral Factory AI Studio 7.0 zaten açık. Görev çubuğundan mevcut pencereye dönebilirsiniz.",
                "Viral Factory AI Studio 7.0",
                MessageBoxButtons.OK,
                MessageBoxIcon.Information
            );
            return 10;
        }

        var (installDir, runtimeRoot, mediaDir, apiPort) = ResolvePaths();
        if (portOverride.HasValue) apiPort = portOverride.Value;

        var preCheck = CheckApiHealthSync(apiPort, expectedVer);
        if (preCheck.State == HealthCheckState.OfflineOrTimeout)
        {
            EnsureBackendStarted(installDir, runtimeRoot, mediaDir, apiPort, expectedVer);
        }

        var finalCheck = CheckApiHealthSync(apiPort, expectedVer);
        if (smokeTest)
        {
            CleanupChildren();
            return finalCheck.State switch
            {
                HealthCheckState.HealthyExpectedVersion => 0,
                HealthCheckState.PortBusyForeignService => 3,
                _ => 2,
            };
        }

        ApplicationConfiguration.Initialize();
        var form = new StudioMainForm(runtimeRoot, apiPort, expectedVer, finalCheck);
        form.FormClosed += (_, _) => CleanupChildren();
        Application.Run(form);
        return 0;
    }

    private static int? ParseIntArg(string[] args, string flag)
    {
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (args[i].Equals(flag, StringComparison.OrdinalIgnoreCase) && int.TryParse(args[i + 1], out int v))
                return v;
        }
        return null;
    }

    private static string? ParseStringArg(string[] args, string flag)
    {
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (args[i].Equals(flag, StringComparison.OrdinalIgnoreCase))
                return args[i + 1];
        }
        return null;
    }

    internal static bool IsWindowsLightTheme()
    {
        try
        {
            using var key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize");
            object? val = key?.GetValue("AppsUseLightTheme");
            return val is int i && i == 1;
        }
        catch
        {
            return false;
        }
    }

    private static (string InstallDir, string RuntimeRoot, string MediaDir, int ApiPort) ResolvePaths()
    {
        string exeDir = AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        string defaultRuntime = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "ViralFactoryAI");
        string installDir = Directory.Exists(Path.Combine(exeDir, "apps", "control-api")) ? exeDir : defaultRuntime;
        string runtimeRoot = Directory.Exists(Path.Combine(exeDir, "runtime")) ? exeDir : defaultRuntime;
        string mediaDir = "";
        int port = 8787;

        string cfgPath = Path.Combine(exeDir, "vf_install_config.json");
        if (File.Exists(cfgPath))
        {
            try
            {
                var cfg = JsonSerializer.Deserialize<InstallConfig>(
                    File.ReadAllText(cfgPath),
                    new JsonSerializerOptions { PropertyNameCaseInsensitive = true, PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower }
                );
                if (cfg != null)
                {
                    if (cfg.ApiPort > 0) port = cfg.ApiPort;
                    if (!string.IsNullOrWhiteSpace(cfg.InstallDir) && Directory.Exists(Path.Combine(cfg.InstallDir, "apps", "control-api")))
                        installDir = cfg.InstallDir;
                    if (!string.IsNullOrWhiteSpace(cfg.RuntimeRoot) && Directory.Exists(Path.Combine(cfg.RuntimeRoot, "runtime")))
                        runtimeRoot = cfg.RuntimeRoot;
                    else if (!string.IsNullOrWhiteSpace(cfg.InstallDir) && Directory.Exists(Path.Combine(cfg.InstallDir, "runtime")))
                        runtimeRoot = cfg.InstallDir;
                    if (!string.IsNullOrWhiteSpace(cfg.MediaDir))
                        mediaDir = cfg.MediaDir.Trim();
                }
            }
            catch { }
        }

        return (installDir, runtimeRoot, mediaDir, port);
    }

    internal static bool IsPortOpen(int port)
    {
        try
        {
            using var tcp = new TcpClient();
            var task = tcp.ConnectAsync("127.0.0.1", port);
            return task.Wait(250) && tcp.Connected;
        }
        catch
        {
            return false;
        }
    }

    internal static HealthCheckOutcome CheckApiHealthSync(int port, string expectedVersion = ExpectedApiVersion)
    {
        try
        {
            return CheckApiHealthAsync(port, expectedVersion).GetAwaiter().GetResult();
        }
        catch (Exception ex)
        {
            return new HealthCheckOutcome(HealthCheckState.OfflineOrTimeout, "", "", ex.Message);
        }
    }

    internal static async Task<HealthCheckOutcome> CheckApiHealthAsync(int port, string expectedVersion = ExpectedApiVersion)
    {
        try
        {
            using var resp = await HealthHttp.GetAsync($"http://127.0.0.1:{port}/api/v1/health");
            string body = await resp.Content.ReadAsStringAsync();
            if (!resp.IsSuccessStatusCode)
            {
                return new HealthCheckOutcome(
                    HealthCheckState.PortBusyForeignService,
                    $"http_{(int)resp.StatusCode}",
                    "",
                    $"Port {port} HTTP {(int)resp.StatusCode} döndürdü (beklenen Viral Factory AI {expectedVersion} değil)."
                );
            }
            using var doc = JsonDocument.Parse(body);
            string status = doc.RootElement.TryGetProperty("status", out var sEl) ? (sEl.GetString() ?? "") : "";
            string version = doc.RootElement.TryGetProperty("version", out var vEl) ? (vEl.GetString() ?? "") : "";
            if (status == "healthy" && (
                    version == expectedVersion
                    || version.StartsWith("7.", StringComparison.Ordinal)
                    || version.StartsWith("6.", StringComparison.Ordinal)
                    || version.StartsWith("5.", StringComparison.Ordinal)
                    || version.StartsWith("4.", StringComparison.Ordinal)))
            {
                return new HealthCheckOutcome(HealthCheckState.HealthyExpectedVersion, status, version, "Servis sağlıklı ve sürüm doğrulandı.");
            }
            return new HealthCheckOutcome(
                HealthCheckState.PortBusyForeignService,
                status,
                version,
                $"Port {port} uyumsuz yanıt döndürdü (status='{status}', version='{version}', beklenen='{expectedVersion}')."
            );
        }
        catch (Exception ex)
        {
            if (IsPortOpen(port))
            {
                return new HealthCheckOutcome(
                    HealthCheckState.PortBusyForeignService,
                    "tcp_occupied",
                    "",
                    $"Port {port} başka bir işlem tarafından kullanılıyor ({ex.Message})."
                );
            }
            return new HealthCheckOutcome(HealthCheckState.OfflineOrTimeout, "", "", $"Yerel API erişilemiyor: {ex.Message}");
        }
    }

    private static void EnsureBackendStarted(string installDir, string runtimeRoot, string mediaDir, int apiPort, string expectedVersion)
    {
        string pgExe = Path.Combine(runtimeRoot, "runtime", "pgsql", "bin", "postgres.exe");
        string pgData = Path.Combine(runtimeRoot, "data", "db", "pgdata");
        bool hasPostgres = false;
        if (!IsPortOpen(5435) && File.Exists(pgExe) && Directory.Exists(pgData))
        {
            var pg = StartHidden(pgExe, $"-D \"{pgData}\" -p 5435 -h 127.0.0.1", runtimeRoot, null);
            if (pg != null)
            {
                SpawnedChildren.Add(pg);
                WaitPort(5435, 10_000);
            }
        }
        hasPostgres = IsPortOpen(5435);

        string localApp = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string[] lemonadeCandidates =
        {
            Path.Combine(localApp, "Lemonade", "LemonadeServer.exe"),
            @"C:\Program Files\Lemonade\LemonadeServer.exe",
            @"F:\bin\LemonadeServer.exe",
        };
        string? lemonadeExe = lemonadeCandidates.FirstOrDefault(File.Exists);
        if (!IsPortOpen(13305) && !string.IsNullOrEmpty(lemonadeExe))
        {
            var lem = StartHidden(lemonadeExe, "", Path.GetDirectoryName(lemonadeExe)!, null);
            if (lem != null)
            {
                SpawnedChildren.Add(lem);
                WaitPort(13305, 12_000);
            }
        }

        string[] pyCandidates =
        {
            Path.Combine(installDir, "runtime", "venv", "Scripts", "python.exe"),
            Path.Combine(runtimeRoot, "runtime", "venv", "Scripts", "python.exe"),
        };
        string pyExe = pyCandidates.FirstOrDefault(File.Exists) ?? "python.exe";
        string codeRoot = Directory.Exists(Path.Combine(installDir, "apps", "control-api")) ? installDir : runtimeRoot;
        string apiDir = Path.Combine(codeRoot, "apps", "control-api");
        if (Directory.Exists(apiDir))
        {
            string logsDir = Path.Combine(runtimeRoot, "data", "logs");
            Directory.CreateDirectory(logsDir);
            var envVars = new Dictionary<string, string>
            {
                ["PYTHONPATH"] = $"{codeRoot};{apiDir}",
                ["VF_APP_ROOT"] = runtimeRoot,
                ["VF_API_PORT"] = apiPort.ToString(),
                ["VF_STUDIO_ORIGIN"] = $"http://127.0.0.1:{apiPort}",
                ["VF_TTS_ENVS_DIR"] = Path.Combine(runtimeRoot, "runtime", "tts_envs"),
                ["VF_MODELS_DIR"] = Path.Combine(runtimeRoot, "data", "models"),
                ["VF_HF_CACHE_DIR"] = Path.Combine(runtimeRoot, "data", "models", "hf_cache"),
                ["VF_THIRD_PARTY_DIR"] = Path.Combine(runtimeRoot, "third_party"),
            };
            if (!string.IsNullOrWhiteSpace(mediaDir))
            {
                Directory.CreateDirectory(mediaDir);
                envVars["VF_MEDIA_ROOT"] = mediaDir;
            }
            if (!hasPostgres)
            {
                string sqliteDb = Path.Combine(runtimeRoot, "data", "viralfactory_v7.db").Replace("\\", "/");
                envVars["VF_DATABASE_URL"] = $"sqlite:///{sqliteDb}";
            }
            if (Directory.Exists(@"E:\AI_Models\tts_envs"))
            {
                envVars["VF_EXTRA_TTS_ENVS_DIR"] = @"E:\AI_Models\tts_envs";
            }
            if (Directory.Exists(@"E:\AI_Models\huggingface"))
            {
                envVars["VF_VOXCPM_HF_HOME"] = @"E:\AI_Models\huggingface";
            }
            try
            {
                File.AppendAllText(
                    Path.Combine(logsDir, "launcher.log"),
                    $"[{DateTime.UtcNow:O}] Launching backend port={apiPort} postgres={hasPostgres}\r\n"
                );
            }
            catch { }
            var api = StartHidden(pyExe, $"-m uvicorn main:app --host 127.0.0.1 --port {apiPort} --app-dir \"{apiDir}\"", codeRoot, envVars);
            if (api != null)
            {
                SpawnedChildren.Add(api);
                WaitHealthy(apiPort, expectedVersion, 15_000);
            }
        }
    }

    private static Process? StartHidden(string fileName, string arguments, string workDir, Dictionary<string, string>? envVars)
    {
        try
        {
            var psi = new ProcessStartInfo
            {
                FileName = fileName,
                Arguments = arguments,
                WorkingDirectory = workDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden,
            };
            if (envVars != null)
            {
                foreach (var kv in envVars)
                {
                    psi.EnvironmentVariables[kv.Key] = kv.Value;
                }
            }
            return Process.Start(psi);
        }
        catch
        {
            return null;
        }
    }

    private static void WaitPort(int port, int maxMs)
    {
        var sw = Stopwatch.StartNew();
        while (sw.ElapsedMilliseconds < maxMs && !IsPortOpen(port))
            Thread.Sleep(220);
    }

    private static void WaitHealthy(int port, string expectedVersion, int maxMs)
    {
        var sw = Stopwatch.StartNew();
        while (sw.ElapsedMilliseconds < maxMs)
        {
            var res = CheckApiHealthSync(port, expectedVersion);
            if (res.State != HealthCheckState.OfflineOrTimeout)
                return;
            Thread.Sleep(280);
        }
    }

    private static void CleanupChildren()
    {
        foreach (var p in SpawnedChildren)
        {
            try { if (!p.HasExited) p.Kill(entireProcessTree: true); } catch { }
        }
        SpawnedChildren.Clear();
    }

    internal static void ApplySystemTitleBar(IntPtr hwnd, bool lightTheme)
    {
        try
        {
            int val = lightTheme ? 0 : 1;
            DwmSetWindowAttribute(hwnd, 20, ref val, sizeof(int));
        }
        catch { }
    }
}

internal sealed class StudioMainForm : Form
{
    private readonly WebView2 _webView = new();
    private readonly string _runtimeRoot;
    private readonly int _apiPort;
    private readonly string _expectedVersion;
    private readonly NotifyIcon _trayIcon;
    private ITaskbarList3? _taskbar;

    public StudioMainForm(string runtimeRoot, int apiPort, string expectedVersion, HealthCheckOutcome initialOutcome)
    {
        _runtimeRoot = runtimeRoot;
        _apiPort = apiPort;
        _expectedVersion = expectedVersion;

        bool isLight = Program.IsWindowsLightTheme();
        Text = "Viral Factory AI Studio 7.0";
        Width = 1440;
        Height = 900;
        MinimumSize = new Size(1024, 700);
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = isLight ? Color.FromArgb(255, 255, 255) : Color.FromArgb(22, 22, 24);
        Icon? exeIcon = null;
        try { exeIcon = Icon.ExtractAssociatedIcon(Environment.ProcessPath!); } catch { }
        if (exeIcon != null) Icon = exeIcon;

        _trayIcon = new NotifyIcon
        {
            Icon = exeIcon ?? SystemIcons.Application,
            Text = "Viral Factory AI Studio 7.0",
            Visible = true,
        };

        _webView.Dock = DockStyle.Fill;
        _webView.DefaultBackgroundColor = BackColor;
        Controls.Add(_webView);

        HandleCreated += (_, _) =>
        {
            Program.ApplySystemTitleBar(Handle, isLight);
            InitTaskbarCom();
        };
        Load += async (_, _) => await InitWebViewAsync();
        FormClosed += (_, _) =>
        {
            try
            {
                _trayIcon.Visible = false;
                _trayIcon.Dispose();
            }
            catch { }
        };
    }

    private void InitTaskbarCom()
    {
        try
        {
            var clsid = new Guid("56FDF344-FD6D-11d0-958A-006097C9A090");
            Type? t = Type.GetTypeFromCLSID(clsid);
            if (t != null)
            {
                _taskbar = Activator.CreateInstance(t) as ITaskbarList3;
                _taskbar?.HrInit();
            }
        }
        catch
        {
            _taskbar = null;
        }
    }

    private void HandleWebMessage(string json)
    {
        try
        {
            using var doc = JsonDocument.Parse(json);
            string type = doc.RootElement.TryGetProperty("type", out var tEl) ? (tEl.GetString() ?? "") : "";
            if (type == "taskbar-progress" && _taskbar != null && IsHandleCreated)
            {
                string state = doc.RootElement.TryGetProperty("state", out var sEl) ? (sEl.GetString() ?? "none") : "none";
                int pct = doc.RootElement.TryGetProperty("progressPct", out var pEl) && pEl.TryGetInt32(out int v) ? v : 0;
                if (state == "none")
                {
                    _taskbar.SetProgressState(Handle, 0); // TBPF_NOPROGRESS
                }
                else
                {
                    _taskbar.SetProgressState(Handle, 2); // TBPF_NORMAL
                    _taskbar.SetProgressValue(Handle, (ulong)Math.Clamp(pct, 0, 100), 100);
                }
            }
            else if (type == "notify")
            {
                string title = doc.RootElement.TryGetProperty("title", out var ttEl) ? (ttEl.GetString() ?? "Viral Factory AI Studio 7.0") : "Viral Factory AI Studio 7.0";
                string msg = doc.RootElement.TryGetProperty("message", out var mEl) ? (mEl.GetString() ?? "") : "";
                if (!string.IsNullOrWhiteSpace(msg))
                {
                    _trayIcon.ShowBalloonTip(4000, title, msg, ToolTipIcon.Info);
                }
            }
        }
        catch { }
    }

    private async Task InitWebViewAsync()
    {
        try
        {
            string userData = Path.Combine(_runtimeRoot, "data", "webview2_profile");
            Directory.CreateDirectory(userData);
            var env = await CoreWebView2Environment.CreateAsync(null, userData);
            await _webView.EnsureCoreWebView2Async(env);
            _webView.CoreWebView2.Settings.AreDefaultContextMenusEnabled = true;
            _webView.CoreWebView2.Settings.IsStatusBarEnabled = false;
            _webView.CoreWebView2.WebMessageReceived += (_, args) => HandleWebMessage(args.WebMessageAsJson);

            var live = await Program.CheckApiHealthAsync(_apiPort, _expectedVersion);
            if (live.State == HealthCheckState.HealthyExpectedVersion)
            {
                _webView.Source = new Uri($"http://127.0.0.1:{_apiPort}/");
            }
            else
            {
                string code = live.State == HealthCheckState.PortBusyForeignService ? "PORT_BUSY_FOREIGN_SERVICE" : "STARTUP_TIMEOUT";
                string detail = WebUtility.HtmlEncode(live.Detail);
                string rootEnc = WebUtility.HtmlEncode(_runtimeRoot);
                string logsEnc = WebUtility.HtmlEncode(Path.Combine(_runtimeRoot, "data", "logs"));
                _webView.NavigateToString(
                    $@"<!doctype html><html lang='tr'><head><meta charset='utf-8'><style>
                    body{{margin:0;background:#161618;color:#FFFFFF;font-family:'Segoe UI Variable','Segoe UI',sans-serif;display:grid;place-items:center;min-height:100vh;padding:24px}}
                    .card{{max-width:560px;padding:26px 30px;border-radius:16px;background:#242426;border:0.5px solid rgba(84,84,88,.55)}}
                    .tag{{display:inline-block;padding:3px 10px;border-radius:999px;background:rgba(255,159,10,.18);color:#FF9F0A;font-size:12px;font-weight:600}}
                    h1{{margin:12px 0 10px;font-size:19px}} p{{color:rgba(235,235,245,.65);font-size:13.5px;line-height:1.55}}
                    pre{{background:#161618;border:0.5px solid rgba(84,84,88,.55);padding:12px;border-radius:10px;font-size:12px;color:#DCE4F5;overflow-x:auto}}
                    button{{margin-top:14px;padding:9px 20px;border:none;border-radius:8px;background:#0A84FF;color:#FFFFFF;font-weight:600;cursor:pointer}}
                    </style></head><body><main class='card'>
                    <span class='tag'>{code}</span>
                    <h1>Viral Factory AI Studio {_expectedVersion} — Çevrimdışı Tanı</h1>
                    <p>{detail}</p>
                    <pre>Beklenen Sürüm: {_expectedVersion}
Gözlenen Durum: {WebUtility.HtmlEncode(live.ObservedStatus)} (Sürüm: {WebUtility.HtmlEncode(live.ObservedVersion)})
Hedef Adres: http://127.0.0.1:{_apiPort}/api/v1/health
Çalışma Dizini: {rootEnc}
Günlükler: {logsEnc}</pre>
                    <button onclick=""window.location.href='http://127.0.0.1:{_apiPort}/'"">Yeniden Bağlan</button>
                    </main></body></html>"
                );
            }
        }
        catch (Exception ex)
        {
            MessageBox.Show($"WebView2 başlatılamadı: {ex.Message}", "Viral Factory AI Studio 7.0", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
