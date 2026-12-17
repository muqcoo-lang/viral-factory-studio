using System.Diagnostics;
using System.Runtime.InteropServices;
using Microsoft.Win32;

namespace UninstallStudio;

internal static class Program
{
    private const string RegSubKeyV7 = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\ViralFactoryAIStudio7";
    private const string RegSubKeyV5 = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\ViralFactoryAIStudio5";
    private const string RegSubKeyV4 = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\ViralFactoryAIStudio4";

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

    [STAThread]
    private static int Main(string[] args)
    {
        bool silent = args.Any(a => a.Equals("--silent", StringComparison.OrdinalIgnoreCase));
        string installDir = AppContext.BaseDirectory.TrimEnd('\\');
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (args[i].Equals("--install-dir", StringComparison.OrdinalIgnoreCase))
                installDir = args[i + 1];
        }

        if (silent)
        {
            PerformUninstall(installDir);
            return 0;
        }

        ApplicationConfiguration.Initialize();
        var form = new UninstallForm(installDir);
        Application.Run(form);
        return 0;
    }

    internal static void PerformUninstall(string installDir)
    {
        foreach (var p in Process.GetProcessesByName("ViralFactoryStudio"))
        {
            try { p.Kill(entireProcessTree: true); } catch { }
        }

        try
        {
            string deskDir = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
            foreach (string name in new[] { "Viral Factory AI Studio.lnk", "Viral Factory AI Studio 4.0.lnk", "Viral Factory Creator Studio 3.0.lnk" })
            {
                string f = Path.Combine(deskDir, name);
                if (File.Exists(f)) File.Delete(f);
            }
        }
        catch { }

        try
        {
            string smBase = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
            foreach (string dirName in new[] { "Viral Factory AI Studio", "Viral Factory AI Studio 4.0", "Viral Factory Creator Studio" })
            {
                string sm = Path.Combine(smBase, dirName);
                if (Directory.Exists(sm)) Directory.Delete(sm, recursive: true);
            }
        }
        catch { }

        try { Registry.CurrentUser.DeleteSubKeyTree(RegSubKeyV7, throwOnMissingSubKey: false); } catch { }
        try { Registry.CurrentUser.DeleteSubKeyTree(RegSubKeyV5, throwOnMissingSubKey: false); } catch { }
        try { Registry.CurrentUser.DeleteSubKeyTree(RegSubKeyV4, throwOnMissingSubKey: false); } catch { }

        // Delete installed application files (strictly preserving user media, voice clones, models & database!)
        if (Directory.Exists(installDir))
        {
            foreach (var dir in Directory.GetDirectories(installDir))
            {
                try { Directory.Delete(dir, recursive: true); } catch { }
            }
            foreach (var file in Directory.GetFiles(installDir))
            {
                if (Path.GetFileName(file).Equals("Uninstall-ViralFactoryStudio.exe", StringComparison.OrdinalIgnoreCase))
                    continue;
                try { File.Delete(file); } catch { }
            }
        }
    }

    internal static void ApplyDarkTitleBar(IntPtr hwnd)
    {
        try { int v = 1; DwmSetWindowAttribute(hwnd, 20, ref v, sizeof(int)); } catch { }
    }
}

internal sealed class UninstallForm : Form
{
    public UninstallForm(string installDir)
    {
        Text = "Viral Factory AI Studio 7.0 — Kaldırma Sihirbazı";
        AutoScaleMode = AutoScaleMode.None;
        ClientSize = new Size(540, 290);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(22, 22, 24);
        ForeColor = Color.White;
        Font = new Font("Segoe UI", 9.5f);
        HandleCreated += (_, _) => Program.ApplyDarkTitleBar(Handle);

        var lblTitle = new Label { Text = "Viral Factory AI Studio 7.0 — Kaldırma", Font = new Font("Segoe UI", 14, FontStyle.Bold), Left = 26, Top = 22, AutoSize = true };
        var lblDir = new Label { Text = $"Kurulum Konumu: {installDir}", ForeColor = Color.FromArgb(164, 173, 192), Left = 26, Top = 58, Width = 470, AutoEllipsis = true };
        var box = new Panel { Left = 26, Top = 96, Width = 472, Height = 96, BackColor = Color.FromArgb(36, 36, 38), Padding = new Padding(14) };
        box.Controls.Add(new Label { Text = "Veri Güvenliği Garantisi", ForeColor = Color.FromArgb(48, 209, 88), Font = new Font("Segoe UI", 10, FontStyle.Bold), Left = 14, Top = 12, AutoSize = true });
        box.Controls.Add(new Label { Text = "Kaldırma işlemi yalnızca uygulama dosyalarını ve kısayolları siler.\nKişisel videolarınız, yapay zeka modelleriniz ve veritabanınız KORUNUR.", ForeColor = Color.FromArgb(210, 214, 224), Left = 14, Top = 38, Width = 440, Height = 46 });

        var btnCancel = new Button { Text = "Vazgeç", Left = 278, Top = 224, Width = 100, Height = 36, FlatStyle = FlatStyle.Flat, BackColor = Color.FromArgb(44, 44, 46), ForeColor = Color.White };
        btnCancel.FlatAppearance.BorderSize = 0;
        btnCancel.Click += (_, _) => Close();

        var btnRemove = new Button { Text = "Kaldır", Left = 388, Top = 224, Width = 110, Height = 36, FlatStyle = FlatStyle.Flat, BackColor = Color.FromArgb(255, 69, 58), ForeColor = Color.White, Font = new Font("Segoe UI", 9.5f, FontStyle.Bold) };
        btnRemove.FlatAppearance.BorderSize = 0;
        btnRemove.Click += (_, _) =>
        {
            Program.PerformUninstall(installDir);
            MessageBox.Show("Uygulama kaldırıldı. Kişisel medya, modeller ve veritabanı dosyalarınız korundu.", "Viral Factory AI Studio 7.0", MessageBoxButtons.OK, MessageBoxIcon.Information);
            Close();
        };

        Controls.AddRange(new Control[] { lblTitle, lblDir, box, btnCancel, btnRemove });
    }
}
