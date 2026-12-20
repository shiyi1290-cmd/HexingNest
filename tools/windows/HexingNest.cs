// Windows tray host. The Python workbench owns the HTTP service and exits on stdin EOF.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("合形排样 HexingNest")]
[assembly: AssemblyDescription("合形排样本机工作台启动器")]
[assembly: AssemblyVersion("0.6.0.0")]

internal sealed class Options
{
    internal readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    internal int Port = 8780;
    internal bool Background, Stop;
    internal string Data = Environment.GetEnvironmentVariable("HEXING_DATA");

    internal Options(string[] args)
    {
        for (int i = 0; i < args.Length; i++)
        {
            string arg = args[i];
            if (arg == "--background") Background = true;
            else if (arg == "--open") Background = false;
            else if (arg == "--stop") Stop = true;
            else if (arg == "--data" && i + 1 < args.Length) Data = args[++i];
            else if (arg == "--port" && i + 1 < args.Length)
            {
                if (!Int32.TryParse(args[++i], out Port) || Port < 1024 || Port > 65535)
                    throw new ArgumentException("端口应为 1024 至 65535。");
            }
            else throw new ArgumentException("请检查启动参数：" + arg);
        }
        Data = Path.GetFullPath(String.IsNullOrWhiteSpace(Data) ? Path.Combine(Root, "var") : Data);
    }

    internal string Url { get { return "http://127.0.0.1:" + Port + "/"; } }
    internal string LogPath { get { return Path.Combine(Data, "logs", "app.log"); } }

    internal string NodeArgs
    {
        get
        {
            // Double trailing backslashes before the closing quote (including drive roots).
            string tail = new string('\\', Data.Length - Data.TrimEnd('\\').Length);
            return "--port " + Port + " --data \"" + Data + tail + "\"";
        }
    }

    internal string Python()
    {
        string custom = Environment.GetEnvironmentVariable("HEXING_PYTHON");
        if (!String.IsNullOrWhiteSpace(custom)) return custom.Trim().Trim('"');
        string[] names = { "pythonw.exe", "python.exe" };
        foreach (string name in names)
        {
            string local = Path.Combine(Root, @".venv\Scripts", name);
            if (File.Exists(local)) return local;
        }
        string[] folders = (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';');
        foreach (string name in names)
        foreach (string folder in folders)
        {
            string dir = folder.Trim().Trim('"');
            if (dir.Length == 0 || dir.IndexOfAny(Path.GetInvalidPathChars()) >= 0) continue;
            string candidate = Path.Combine(dir, name);
            if (File.Exists(candidate)) return candidate;
        }
        throw new FileNotFoundException("未找到 Python。请创建 .venv 或设置 HEXING_PYTHON。");
    }

    internal string SignalName()
    {
        string id = (Root + "|" + Data.TrimEnd('\\') + "|" + Port).ToUpperInvariant();
        using (var hash = System.Security.Cryptography.SHA256.Create())
            return @"Local\HexingNest." + BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(id)));
    }
}

// Only the user's explicit menu action may change the Startup folder.
internal sealed class LogonShortcut
{
    private readonly string path, exe, args;

    internal LogonShortcut(string executable, string nodeArgs)
    {
        string folder = Environment.GetFolderPath(Environment.SpecialFolder.Startup,
            Environment.SpecialFolderOption.DoNotVerify);
        if (String.IsNullOrEmpty(folder)) throw new IOException("无法定位当前用户的启动目录。");
        path = Path.Combine(folder, "HexingNest.lnk");
        exe = executable;
        args = "--background " + nodeArgs;
    }

    internal bool Exists { get { return File.Exists(path); } }

    internal void SetEnabled(bool enabled)
    {
        if (!enabled && !Exists) return;
        if (enabled) Directory.CreateDirectory(Path.GetDirectoryName(path));
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell", true));
        dynamic link = shell.CreateShortcut(path);
        if (Exists && !String.Equals((string)link.TargetPath, exe, StringComparison.OrdinalIgnoreCase))
            throw new IOException("已存在另一份合形排样启动快捷方式，请先核对其路径。");
        if (!enabled) { File.Delete(path); return; }
        link.TargetPath = exe;
        link.WorkingDirectory = Path.GetDirectoryName(exe);
        link.Arguments = args;
        link.Description = "登录 Windows 后启动合形排样本机服务，不自动打开浏览器";
        link.Save();
        if (!Exists) throw new IOException("启动快捷方式未保存。");
    }
}

internal static class Program
{
    private const string Title = "合形排样 HexingNest";
    private static volatile bool listening;
    private static string lastError = "";

    [STAThread]
    private static int Main(string[] args)
    {
        Options opts = null;
        try
        {
            opts = new Options(args);
            string key = opts.SignalName();
            if (opts.Stop)
            {
                EventWaitHandle existing;
                if (!EventWaitHandle.TryOpenExisting(key + ".Stop", out existing)) return 3;
                using (existing) existing.Set();
                return 0;
            }
            bool first;
            using (var stop = new EventWaitHandle(false, EventResetMode.AutoReset, key + ".Stop"))
            using (var reopen = new EventWaitHandle(false, EventResetMode.AutoReset, key + ".Open", out first))
            {
                if (!first) { if (!opts.Background) reopen.Set(); return 0; }
                Application.EnableVisualStyles();
                return Serve(opts, reopen, stop);
            }
        }
        catch (Exception e)
        {
            string log = opts == null ? "" : "\n日志路径：" + opts.LogPath;
            MessageBox.Show(e.Message + log, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    private static int Serve(Options opts, EventWaitHandle reopen, EventWaitHandle stop)
    {
        string engine = Path.Combine(opts.Root, @"runtime\HexingEngine.exe");
        bool portable = File.Exists(engine);
        if (!portable && !File.Exists(Path.Combine(opts.Root, "run.py")))
            throw new FileNotFoundException("未找到排样引擎。请完整解压安装包后再运行。");

        string exe = Application.ExecutablePath;
        var shortcut = new LogonShortcut(exe, opts.NodeArgs);
        var start = new ProcessStartInfo(portable ? engine : opts.Python(),
            (portable ? "" : "-B -u run.py ") + "--tray " + opts.NodeArgs) {
            WorkingDirectory = opts.Root, UseShellExecute = false, CreateNoWindow = true,
            WindowStyle = ProcessWindowStyle.Hidden,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        start.EnvironmentVariables["PYTHONUTF8"] = "1";
        using (var node = new Process { StartInfo = start })
        using (var icon = Icon.ExtractAssociatedIcon(exe))
        using (var menu = new ContextMenuStrip())
        using (var bold = new Font(menu.Font, FontStyle.Bold))
        using (var tray = new NotifyIcon { Icon = icon, Text = "合形排样 · 正在启动", ContextMenuStrip = menu })
        using (var timer = new System.Windows.Forms.Timer { Interval = 200 })
        {
            bool openPage = !opts.Background, ready = false, closing = false;
            var show = menu.Items.Add("打开工作台");
            show.Font = bold;
            var logon = new ToolStripMenuItem("登录 Windows 后自动运行");
            menu.Items.Add(logon);
            menu.Items.Add(new ToolStripSeparator());
            var quit = menu.Items.Add("退出合形排样（停止服务）");
            menu.Opening += delegate { logon.Checked = shortcut.Exists; };
            logon.Click += delegate {
                try
                {
                    shortcut.SetEnabled(!shortcut.Exists);
                    tray.ShowBalloonTip(3000, Title, shortcut.Exists
                        ? "已启用。以后登录 Windows 后可直接在浏览器打开 " + opts.Url
                        : "已关闭自动运行。当前服务继续运行。", ToolTipIcon.Info);
                }
                catch (Exception e) { MessageBox.Show(e.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error); }
            };
            show.Click += delegate { openPage = true; };
            tray.DoubleClick += delegate { openPage = true; };
            quit.Click += delegate {
                if (MessageBox.Show("退出后将停止本机排样服务。确定退出合形排样？", Title,
                    MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2)
                    == DialogResult.Yes) stop.Set();
            };

            node.OutputDataReceived += (s, e) => { if (e.Data == "HEXING_LISTENING") listening = true; };
            node.ErrorDataReceived += (s, e) => {
                if (!String.IsNullOrWhiteSpace(e.Data)) lastError = e.Data;
            };
            timer.Tick += delegate {
                if (node.HasExited || stop.WaitOne(0))
                {
                    timer.Stop();
                    Application.ExitThread();
                    return;
                }
                if (!listening) return;
                if (!ready)
                {
                    ready = true;
                    tray.Text = "合形排样 · 运行中 (127.0.0.1:" + opts.Port + ")";
                }
                if (reopen.WaitOne(0)) openPage = true;
                if (!openPage) return;
                openPage = false;
                try { Process.Start(new ProcessStartInfo(opts.Url) { UseShellExecute = true }); }
                catch { MessageBox.Show("请在浏览器中打开 " + opts.Url, Title); }
            };

            node.Start();
            try
            {
                node.BeginOutputReadLine();
                node.BeginErrorReadLine();
                tray.Visible = true;
                timer.Start();
                Application.Run();
            }
            finally
            {
                timer.Stop();
                closing = !node.HasExited;
                if (closing)
                {
                    tray.Text = "合形排样 · 正在停止服务";
                    node.StandardInput.Close();
                    if (!node.WaitForExit(8000))
                    {
                        try { node.Kill(); }
                        catch (InvalidOperationException) { if (!node.HasExited) throw; }
                    }
                }
                tray.Visible = false;
            }
            if (closing) return 0;

            // Drain the asynchronous stderr reader before reporting an unexpected exit.
            node.WaitForExit();
            string detail = lastError.Length > 400 ? lastError.Substring(0, 400) : lastError;
            throw new InvalidOperationException("合形排样服务意外退出（退出码 " + node.ExitCode + "）。"
                + (detail.Length == 0 ? "" : "\n" + detail));
        }
    }
}
