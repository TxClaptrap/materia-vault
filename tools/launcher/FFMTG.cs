// Materia Vault - aplicacion de escritorio (Windows Forms + WebView2).
//
// Un solo .exe que lleva la app dentro:
//   - La primera vez extrae el paquete (ZIP pegado al final del exe) en una
//     carpeta "MateriaVault" junto al ejecutable, con una ventanita de progreso.
//   - Arranca el servidor local SIN consola.
//   - Abre una ventana de Windows con la app dentro (WebView2).
//   - Al cerrar la ventana, para el servidor.
//
// Las DLL de WebView2 van embebidas como recursos y se resuelven en caliente,
// para que el .exe sea un unico fichero.

using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

static class Program
{
    //: Puerto por defecto. Si esta ocupado por OTRA instalacion, se busca otro.
    public static int Port = 8765;
    const string AppFolder = "MateriaVault";
    //: Carpeta antigua (antes se llamaba FF-MTG): se renombra sin perder datos.
    const string LegacyFolder = "FF-MTG";

    //: Barra de titulo en modo oscuro (Windows 10 1809+ / 11).
    [DllImport("dwmapi.dll", PreserveSig = true)]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int value, int size);

    [DllImport("user32.dll")]
    static extern bool SetWindowPos(IntPtr hWnd, IntPtr after, int x, int y,
                                    int cx, int cy, uint flags);

    const uint SWP_NOSIZE = 0x0001;
    const uint SWP_NOMOVE = 0x0002;
    const uint SWP_NOZORDER = 0x0004;
    const uint SWP_FRAMECHANGED = 0x0020;

    //: DPI por monitor (respaldo si el manifiesto no se aplica).
    [DllImport("user32.dll", SetLastError = true)]
    static extern bool SetProcessDpiAwarenessContext(IntPtr value);

    // -- Job Object: si el lanzador muere, el servidor muere con el ----------
    // Sin esto, cerrar el .exe a la fuerza (o un cuelgue) dejaba el python
    // vivo, con la carpeta de datos bloqueada y el puerto ocupado.
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr CreateJobObject(IntPtr attributes, string name);

    [DllImport("kernel32.dll")]
    static extern bool SetInformationJobObject(IntPtr job, int infoClass,
                                               IntPtr info, uint infoLength);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);

    [StructLayout(LayoutKind.Sequential)]
    struct JOBOBJECT_BASIC_LIMIT_INFORMATION
    {
        public long PerProcessUserTimeLimit;
        public long PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize;
        public UIntPtr MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass;
        public uint SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct IO_COUNTERS
    {
        public ulong ReadOperationCount;
        public ulong WriteOperationCount;
        public ulong OtherOperationCount;
        public ulong ReadTransferCount;
        public ulong WriteTransferCount;
        public ulong OtherTransferCount;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    {
        public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
        public IO_COUNTERS IoInfo;
        public UIntPtr ProcessMemoryLimit;
        public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed;
        public UIntPtr PeakJobMemoryUsed;
    }

    const int JobObjectExtendedLimitInformation = 9;
    const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000;

    static IntPtr _job;

    //: Ata el proceso del servidor al lanzador: al cerrar este, Windows lo mata.
    static void AttachToLauncher(Process process)
    {
        try
        {
            if (_job == IntPtr.Zero)
            {
                _job = CreateJobObject(IntPtr.Zero, null);
                if (_job == IntPtr.Zero) return;
                var info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
                info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                int size = Marshal.SizeOf(info);
                IntPtr buffer = Marshal.AllocHGlobal(size);
                try
                {
                    Marshal.StructureToPtr(info, buffer, false);
                    SetInformationJobObject(_job, JobObjectExtendedLimitInformation,
                                            buffer, (uint)size);
                }
                finally
                {
                    Marshal.FreeHGlobal(buffer);
                }
            }
            AssignProcessToJobObject(_job, process.Handle);
        }
        catch { /* si el sistema no lo permite, queda el cierre normal */ }
    }

    public static void EnablePerMonitorDpi()
    {
        try
        {
            // DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
            SetProcessDpiAwarenessContext(new IntPtr(-4));
        }
        catch { }
    }

    static Icon _appIcon;

    //: Icono de la app (el .ico incrustado en el .exe): barra de tareas y ventana.
    public static Icon AppIcon()
    {
        if (_appIcon != null) return _appIcon;
        try { _appIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); }
        catch { }
        return _appIcon;
    }

    public static void UseDarkTitleBar(IntPtr handle)    {
        if (handle == IntPtr.Zero) return;
        int on = 1;
        // 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (20H1+), 19 en versiones previas.
        if (DwmSetWindowAttribute(handle, 20, ref on, sizeof(int)) != 0)
        {
            DwmSetWindowAttribute(handle, 19, ref on, sizeof(int));
        }
        // Windows no repinta el marco hasta que la ventana se activa: se fuerza
        // el redibujado del borde (SWP_FRAMECHANGED) para que se vea al momento.
        SetWindowPos(handle, IntPtr.Zero, 0, 0, 0, 0,
                     SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED);
    }

    static Program()
    {
        // Las DLL de WebView2 viajan dentro del .exe como recursos.
        AppDomain.CurrentDomain.AssemblyResolve += (sender, args) =>
        {
            string name = new AssemblyName(args.Name).Name;
            var asm = Assembly.GetExecutingAssembly();
            using (var stream = asm.GetManifestResourceStream(name + ".dll"))
            {
                if (stream == null) return null;
                var bytes = new byte[stream.Length];
                stream.Read(bytes, 0, bytes.Length);
                return Assembly.Load(bytes);
            }
        };
    }

    [STAThread]
    static void Main()
    {
        RunApp();
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static void RunApp()
    {
        // Nitidez: que Windows no escale la ventana como una imagen.
        EnablePerMonitorDpi();
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        // Si algo falla, avisar en vez de cerrarse en silencio.
        Application.ThreadException += (s, e) =>
            MessageBox.Show(e.Exception.ToString(), "Materia Vault",
                            MessageBoxButtons.OK, MessageBoxIcon.Error);

        string exePath = Process.GetCurrentProcess().MainModule.FileName;
        string baseDir = Path.GetDirectoryName(exePath);
        string target = Path.Combine(baseDir, AppFolder);
        string legacy = Path.Combine(baseDir, LegacyFolder);
        if (!Directory.Exists(target) && Directory.Exists(legacy))
        {
            // Migracion de nombre: la carpeta vieja pasa a ser la nueva.
            try { Directory.Move(legacy, target); }
            catch { target = legacy; }
        }

        using (var splash = new SplashForm())
        {
            splash.Show();
            Application.DoEvents();
            try
            {
                EnsurePayload(exePath, target, splash);
            }
            catch (Exception ex)
            {
                MessageBox.Show(
                    "No se pudo instalar Materia Vault:\n\n" + ex.Message +
                    "\n\nPrueba a mover el .exe a una carpeta con permisos " +
                    "(por ejemplo el Escritorio) y vuelve a abrirlo.",
                    "Materia Vault", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return;
            }
        }
        string python = Path.Combine(target, "runtime", "python.exe");

        // El cargador nativo de WebView2 se saca a una carpeta escribible.
        try
        {
            string loaderDir = Path.Combine(target, "data", "webview2");
            Directory.CreateDirectory(loaderDir);
            string loaderPath = Path.Combine(loaderDir, "WebView2Loader.dll");
            if (!File.Exists(loaderPath))
            {
                var asm = Assembly.GetExecutingAssembly();
                using (var stream = asm.GetManifestResourceStream("WebView2Loader.dll"))
                {
                    if (stream != null)
                    {
                        using (var outFs = File.Create(loaderPath))
                        {
                            stream.CopyTo(outFs);
                        }
                    }
                }
            }
            if (File.Exists(loaderPath))
            {
                CoreWebView2Environment.SetLoaderDllFolderPath(loaderDir);
            }
        }
        catch { }

        bool alreadyRunning = false;
        int port = 8765;
        if (PortOpen(port))
        {
            // Solo se reutiliza el servidor si es ESTA instalacion. Si en el
            // puerto hay otra copia de la app (u otro programa), se arranca
            // uno propio en otro puerto para no mezclar colecciones.
            string remote = ServerInstance(port);
            string local = LocalInstance(target);
            alreadyRunning = remote != null && remote == local;
        }
        if (!alreadyRunning)
        {
            port = FindFreePort(8765);
        }
        Port = port;

        Process server = null;
        if (!alreadyRunning)
        {
            var psi = new ProcessStartInfo(python, "-m app.cli serve --port " + port)
            {
                WorkingDirectory = target,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
            };
            try
            {
                server = Process.Start(psi);
                if (server != null) AttachToLauncher(server);
            }
            catch (Exception ex)
            {
                MessageBox.Show("No se pudo arrancar el servidor:\n\n" + ex.Message,
                    "Materia Vault", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return;
            }
            if (!WaitForPort(40000))
            {
                MessageBox.Show("El servidor no arranco a tiempo.",
                    "Materia Vault", MessageBoxButtons.OK, MessageBoxIcon.Error);
                try { server.Kill(); } catch { }
                return;
            }
        }

        Application.Run(new MainForm(alreadyRunning ? null : server, target));
    }

    //: Carpetas/ficheros de codigo que se actualizan sin tocar los datos.
    static readonly string[] CodeDirs = { "app", "web", "config", "fixtures", "docs", "runtime" };
    static readonly string[] CodeFiles = {
        "iniciar.bat", "iniciar.ps1", "README.md", ".gitignore",
        "VERSION", "LICENSE", "ATTRIBUTION.md", "CHANGELOG.md"
    };

    //: Instala la app o la actualiza si el .exe es mas nuevo, SIN tocar data/
    //: ni config/settings.json (los ajustes del usuario se conservan).
    static void EnsurePayload(string exePath, string target, SplashForm splash)
    {
        string python = Path.Combine(target, "runtime", "python.exe");
        string marker = Path.Combine(target, "payload.version");
        string version = File.GetLastWriteTimeUtc(exePath).Ticks.ToString();

        bool firstRun = !File.Exists(python);
        string installed = "";
        try { if (File.Exists(marker)) installed = File.ReadAllText(marker).Trim(); } catch { }
        if (!firstRun && installed == version) return;

        if (!firstRun)
        {
            splash.SetStatus("Actualizando Materia Vault...");
            Application.DoEvents();
        }

        Directory.CreateDirectory(target);
        string temp = Path.Combine(Path.GetTempPath(),
                                   "ffmtg-payload-" + Guid.NewGuid().ToString("N"));
        try
        {
            ExtractPayloadTo(exePath, temp, splash);
            splash.SetStatus(firstRun ? "Instalando..." : "Actualizando...");
            Application.DoEvents();

            if (firstRun)
            {
                CopyTree(temp, target);
            }
            else
            {
                // Solo el codigo: la base de datos, las imagenes y los ajustes
                // personales no se tocan.
                foreach (string dir in CodeDirs)
                {
                    string src = Path.Combine(temp, dir);
                    if (Directory.Exists(src))
                    {
                        CopyTree(src, Path.Combine(target, dir), dir == "config");
                    }
                }
                foreach (string file in CodeFiles)
                {
                    string src = Path.Combine(temp, file);
                    if (File.Exists(src))
                    {
                        File.Copy(src, Path.Combine(target, file), true);
                    }
                }
            }
            File.WriteAllText(marker, version);
        }
        finally
        {
            try { if (Directory.Exists(temp)) Directory.Delete(temp, true); } catch { }
        }
    }

    static void ExtractPayloadTo(string exePath, string destination, SplashForm splash)
    {
        using (var fs = File.OpenRead(exePath))
        {
            if (fs.Length < 8) throw new InvalidDataException("El ejecutable esta incompleto");
            fs.Seek(-8, SeekOrigin.End);
            var lenBuf = new byte[8];
            if (fs.Read(lenBuf, 0, 8) != 8) throw new InvalidDataException("Cabecera no valida");
            long len = BitConverter.ToInt64(lenBuf, 0);
            long start = fs.Length - 8 - len;
            if (len <= 0 || start < 0) throw new InvalidDataException("Paquete no valido");

            fs.Seek(start, SeekOrigin.Begin);
            string tmp = Path.Combine(Path.GetTempPath(),
                                      "ffmtg-" + Guid.NewGuid().ToString("N") + ".zip");
            try
            {
                using (var outFs = File.Create(tmp))
                {
                    var buf = new byte[1048576];
                    long left = len;
                    long done = 0;
                    while (left > 0)
                    {
                        int read = fs.Read(buf, 0, (int)Math.Min(buf.Length, left));
                        if (read <= 0) break;
                        outFs.Write(buf, 0, read);
                        left -= read;
                        done += read;
                        splash.SetProgress((int)(done * 100 / len));
                        Application.DoEvents();
                    }
                }
                splash.SetStatus("Descomprimiendo...");
                Application.DoEvents();
                ZipFile.ExtractToDirectory(tmp, destination);
            }
            finally
            {
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
            }
        }
    }

    static void CopyTree(string source, string destination, bool skipSettings = false)
    {
        Directory.CreateDirectory(destination);
        foreach (string file in Directory.GetFiles(source))
        {
            string name = Path.GetFileName(file);
            if (skipSettings && name == "settings.json") continue;
            File.Copy(file, Path.Combine(destination, name), true);
        }
        foreach (string dir in Directory.GetDirectories(source))
        {
            CopyTree(dir, Path.Combine(destination, Path.GetFileName(dir)), skipSettings);
        }
    }

    static bool PortOpen(int port)
    {
        try
        {
            using (var client = new TcpClient())
            {
                var task = client.ConnectAsync("127.0.0.1", port);
                if (!task.Wait(800)) return false;
                return client.Connected;
            }
        }
        catch
        {
            return false;
        }
    }

    //: Primer puerto libre a partir de `start` (para no pisar otra instalacion).
    static int FindFreePort(int start)
    {
        for (int port = start; port < start + 40; port++)
        {
            if (!PortOpen(port)) return port;
        }
        return start;
    }

    //: Identificador de la instalacion que escucha en ese puerto (null si no es nuestra).
    static string ServerInstance(int port)
    {
        try
        {
            var request = (HttpWebRequest)WebRequest.Create(
                "http://127.0.0.1:" + port + "/api/health");
            request.Timeout = 2000;
            request.ReadWriteTimeout = 2000;
            using (var response = (HttpWebResponse)request.GetResponse())
            using (var reader = new StreamReader(response.GetResponseStream()))
            {
                string body = reader.ReadToEnd();
                var match = Regex.Match(body, "\"instance\"\\s*:\\s*\"([^\"]+)\"");
                return match.Success ? match.Groups[1].Value : null;
            }
        }
        catch
        {
            return null;
        }
    }

    //: Identificador guardado en data/.instance de esta carpeta (lo crea si falta).
    static string LocalInstance(string target)
    {
        try
        {
            string path = Path.Combine(target, "data", ".instance");
            if (File.Exists(path))
            {
                string value = File.ReadAllText(path).Trim();
                if (value.Length > 0) return value;
            }
            string created = Guid.NewGuid().ToString("N");
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllText(path, created);
            return created;
        }
        catch
        {
            return null;
        }
    }

    static bool WaitForPort(int timeoutMs)
    {
        var deadline = Environment.TickCount + timeoutMs;
        while (Environment.TickCount < deadline)
        {
            if (PortOpen(Port)) return true;
            Thread.Sleep(250);
        }
        return false;
    }

    //: Mata el proceso que escucha en el puerto (por si el servidor se relanzo).
    public static void KillPortOwner(int port)
    {
        try
        {
            var psi = new ProcessStartInfo("netstat", "-ano")
            {
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
            };
            using (var p = Process.Start(psi))
            {
                string output = p.StandardOutput.ReadToEnd();
                p.WaitForExit(5000);
                foreach (var line in output.Split('\n'))
                {
                    if (!line.Contains(":" + port) || !line.Contains("LISTENING")) continue;
                    var parts = line.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                    int pid;
                    if (parts.Length == 0) continue;
                    if (!int.TryParse(parts[parts.Length - 1], out pid)) continue;
                    if (pid == Process.GetCurrentProcess().Id) continue;
                    try { Process.GetProcessById(pid).Kill(); } catch { }
                }
            }
        }
        catch { }
    }
}

class SplashForm : Form
{
    private readonly Label _label;
    private readonly ProgressBar _bar;

    public SplashForm()
    {
        Text = "Materia Vault";
        Icon = Program.AppIcon();
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        MinimizeBox = false;
        ClientSize = new Size(420, 130);
        BackColor = Color.FromArgb(20, 20, 24);
        ForeColor = Color.White;

        _label = new Label
        {
            Text = "Instalando Materia Vault...",
            ForeColor = Color.White,
            AutoSize = false,
            Bounds = new Rectangle(24, 24, 372, 24),
            Font = new Font("Segoe UI", 10f, FontStyle.Bold),
        };
        _bar = new ProgressBar
        {
            Bounds = new Rectangle(24, 60, 372, 22),
            Minimum = 0,
            Maximum = 100,
        };
        Controls.Add(_label);
        Controls.Add(_bar);
    }

    public void SetStatus(string text)
    {
        _label.Text = text;
    }

    public void SetProgress(int percent)
    {
        _bar.Value = Math.Max(0, Math.Min(100, percent));
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        Program.UseDarkTitleBar(Handle);
    }
}

class MainForm : Form
{
    const int TitleHeight = 38;
    const int ResizeEdge = 6;

    const int WM_NCHITTEST = 0x0084;
    const int WM_EXITSIZEMOVE = 0x0232;
    const int HTCLIENT = 1;
    const int HTLEFT = 10, HTRIGHT = 11, HTTOP = 12, HTTOPLEFT = 13,
              HTTOPRIGHT = 14, HTBOTTOM = 15, HTBOTTOMLEFT = 16, HTBOTTOMRIGHT = 17;

    //: Esquinas redondeadas (Windows 11). En Windows 10 se ignora.
    const int DWMWA_WINDOW_CORNER_PREFERENCE = 33;
    const int DWMWCP_ROUND = 2;

    [DllImport("dwmapi.dll", PreserveSig = true)]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int value, int size);

    private readonly WebView2 _web;
    private readonly Process _server;
    private readonly string _target;
    private readonly TitleBar _titleBar;

    public MainForm(Process server, string target)
    {
        _server = server;
        _target = target;

        Text = "Materia Vault";
        Icon = Program.AppIcon();
        FormBorderStyle = FormBorderStyle.None;
        // Sin autoescala: el tamano es el que pedimos (la nitidez la da el DPI).
        AutoScaleMode = AutoScaleMode.None;
        StartPosition = FormStartPosition.CenterScreen;
        // Ventana de escritorio (apaisada, no tablet): ~1640x1020 logicos,
        // sin pasarse del 94% de la pantalla.
        float dpiScale = 1f;
        try
        {
            using (Graphics screen = Graphics.FromHwnd(IntPtr.Zero))
            {
                dpiScale = screen.DpiX / 96f;
            }
        }
        catch { }
        Rectangle area = Screen.PrimaryScreen.WorkingArea;
        int winW = Math.Min((int)(1640 * dpiScale), (int)(area.Width * 0.94));
        int winH = Math.Min((int)(1020 * dpiScale), (int)(area.Height * 0.94));
        ClientSize = new Size(Math.Max(1100, winW), Math.Max(700, winH));
        // Margen del formulario: deja un borde "suyo" para poder redimensionar
        // (si los hijos llegan al borde, el clic nunca llega al formulario).
        Padding = new Padding(ResizeEdge);
        MinimumSize = new Size(900, 600);
        BackColor = Color.FromArgb(8, 8, 10);
        DoubleBuffered = true;

        _titleBar = new TitleBar();
        _titleBar.Title = "Materia Vault";
        _titleBar.Icon = LoadAppIcon();
        _titleBar.OnMinimize = delegate { WindowState = FormWindowState.Minimized; };
        _titleBar.OnMaximize = delegate { ToggleMaximize(); };
        _titleBar.OnClose = delegate { Close(); };

        _web = new WebView2();
        _web.Dock = DockStyle.Fill;
        // Mismo fondo que la app: evita el destello blanco al arrancar.
        _web.DefaultBackgroundColor = Color.FromArgb(8, 8, 10);

        // El ultimo en anadirse queda delante y se acopla primero: la barra
        // ocupa su franja y la web llena el resto.
        Controls.Add(_web);
        Controls.Add(_titleBar);

        Load += async (s, e) =>
        {
            try
            {
                string userData = Path.Combine(_target, "data", "webview");
                Directory.CreateDirectory(userData);
                var options = new CoreWebView2EnvironmentOptions();
                if (Environment.GetEnvironmentVariable("FFMTG_DEBUG") == "1")
                {
                    // Solo para depurar: permite inspeccionar la app en vivo.
                    options.AdditionalBrowserArguments = "--remote-debugging-port=9222";
                }
                var env = await CoreWebView2Environment.CreateAsync(null, userData, options);
                await _web.EnsureCoreWebView2Async(env);
                _web.CoreWebView2.Settings.AreDevToolsEnabled = false;
                _web.CoreWebView2.Settings.IsStatusBarEnabled = false;
                _web.Source = new Uri("http://127.0.0.1:" + Program.Port + "/");
            }
            catch (Exception ex)
            {
                MessageBox.Show(
                    "No se pudo abrir la ventana de la app.\n\n" + ex.Message +
                    "\n\nHace falta el runtime de WebView2 (viene con Edge).",
                    "Materia Vault", MessageBoxButtons.OK, MessageBoxIcon.Error);
                Close();
            }
        };

        FormClosing += (s, e) =>
        {
            if (_server == null) return;
            try { if (!_server.HasExited) _server.Kill(); } catch { }
            Program.KillPortOwner(Program.Port);
        };
    }

    static Image LoadAppIcon()
    {
        try
        {
            Icon icon = Program.AppIcon();
            return icon == null ? null : icon.ToBitmap();
        }
        catch { return null; }
    }

    void ToggleMaximize()
    {
        WindowState = WindowState == FormWindowState.Maximized
            ? FormWindowState.Normal
            : FormWindowState.Maximized;
        _titleBar.IsMaximized = WindowState == FormWindowState.Maximized;
        _titleBar.Invalidate();
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        // Sin borde nativo, maximizar debe respetar la barra de tareas.
        MaximizedBounds = Screen.FromControl(this).WorkingArea;
        // Esquinas redondeadas tipo Windows 11 (como Firefox).
        try
        {
            int round = DWMWCP_ROUND;
            DwmSetWindowAttribute(Handle, DWMWA_WINDOW_CORNER_PREFERENCE,
                                  ref round, sizeof(int));
        }
        catch { }
    }

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == WM_EXITSIZEMOVE)
        {
            // Al soltar el redimensionado, repintar la barra (los botones se
            // quedaban fuera hasta mover la ventana).
            base.WndProc(ref m);
            if (_titleBar != null) _titleBar.Invalidate();
            return;
        }
        if (m.Msg == WM_NCHITTEST)
        {
            base.WndProc(ref m);
            if ((int)m.Result == HTCLIENT)
            {
                int screenX = (short)(m.LParam.ToInt32() & 0xFFFF);
                int screenY = (short)((m.LParam.ToInt32() >> 16) & 0xFFFF);
                Point p = PointToClient(new Point(screenX, screenY));
                bool left = p.X <= ResizeEdge;
                bool right = p.X >= ClientSize.Width - ResizeEdge;
                bool top = p.Y <= ResizeEdge;
                bool bottom = p.Y >= ClientSize.Height - ResizeEdge;
                if (top && left) m.Result = (IntPtr)HTTOPLEFT;
                else if (top && right) m.Result = (IntPtr)HTTOPRIGHT;
                else if (bottom && left) m.Result = (IntPtr)HTBOTTOMLEFT;
                else if (bottom && right) m.Result = (IntPtr)HTBOTTOMRIGHT;
                else if (left) m.Result = (IntPtr)HTLEFT;
                else if (right) m.Result = (IntPtr)HTRIGHT;
                else if (top) m.Result = (IntPtr)HTTOP;
                else if (bottom) m.Result = (IntPtr)HTBOTTOM;
            }
            return;
        }
        base.WndProc(ref m);
    }
}

//: Barra de titulo propia: se pinta a mano (fondo oscuro, icono, titulo y
//: botones minimizar/maximizar/cerrar) y arrastra la ventana como la nativa.
class TitleBar : Panel
{
    public const int ButtonWidth = 46;

    const int WM_NCLBUTTONDOWN = 0x00A1;
    const int HTCAPTION = 2;

    [DllImport("user32.dll")]
    static extern bool ReleaseCapture();

    [DllImport("user32.dll")]
    static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);

    public string Title = "Materia Vault";
    public Image Icon;
    public bool IsMaximized;
    public Action OnMinimize;
    public Action OnMaximize;
    public Action OnClose;

    int _hover = -1;

    public TitleBar()
    {
        Dock = DockStyle.Top;
        Height = 38;
        BackColor = Color.FromArgb(14, 14, 18);
        DoubleBuffered = true;
        SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer
                 | ControlStyles.UserPaint, true);
        // Al cambiar de tamano hay que repintar: si no, los botones se quedan
        // en la posicion vieja (fuera de la ventana) hasta el siguiente repintado.
        Resize += delegate { Invalidate(); };
    }

    Rectangle ButtonRect(int index)
    {
        // index: 0 = minimizar, 1 = maximizar, 2 = cerrar
        return new Rectangle(Width - ButtonWidth * (3 - index), 0, ButtonWidth, Height);
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.Clear(BackColor);

        if (Icon != null)
        {
            g.InterpolationMode = System.Drawing.Drawing2D.InterpolationMode.HighQualityBicubic;
            g.DrawImage(Icon, new Rectangle(12, (Height - 18) / 2, 18, 18));
        }

        using (var font = new Font("Segoe UI", 9.75f, FontStyle.Regular))
        using (var brush = new SolidBrush(Color.FromArgb(226, 226, 234)))
        using (var format = new StringFormat())
        {
            format.LineAlignment = StringAlignment.Center;
            format.Trimming = StringTrimming.EllipsisCharacter;
            format.FormatFlags = StringFormatFlags.NoWrap;
            var rect = new Rectangle(40, 0, Math.Max(10, Width - 40 - ButtonWidth * 3 - 10), Height);
            g.DrawString(Title, font, brush, rect, format);
        }

        for (int i = 0; i < 3; i++)
        {
            Rectangle r = ButtonRect(i);
            if (_hover == i)
            {
                Color hover = i == 2 ? Color.FromArgb(196, 43, 28) : Color.FromArgb(34, 34, 42);
                using (var b = new SolidBrush(hover)) g.FillRectangle(b, r);
            }
            int cx = r.X + r.Width / 2;
            int cy = r.Y + r.Height / 2;
            using (var pen = new Pen(Color.FromArgb(214, 214, 224), 1.4f))
            {
                if (i == 0)
                {
                    g.DrawLine(pen, cx - 5, cy, cx + 5, cy);
                }
                else if (i == 1)
                {
                    if (IsMaximized)
                    {
                        g.DrawRectangle(pen, cx - 5, cy - 4, 8, 8);
                        g.DrawRectangle(pen, cx - 3, cy - 6, 8, 8);
                    }
                    else
                    {
                        g.DrawRectangle(pen, cx - 5, cy - 5, 10, 10);
                    }
                }
                else
                {
                    g.DrawLine(pen, cx - 5, cy - 5, cx + 5, cy + 5);
                    g.DrawLine(pen, cx + 5, cy - 5, cx - 5, cy + 5);
                }
            }
        }
    }

    int HitTest(Point p)
    {
        for (int i = 0; i < 3; i++)
        {
            if (ButtonRect(i).Contains(p)) return i;
        }
        return -1;
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        base.OnMouseMove(e);
        int hit = HitTest(e.Location);
        if (hit != _hover)
        {
            _hover = hit;
            Cursor = hit >= 0 ? Cursors.Hand : Cursors.Default;
            Invalidate();
        }
    }

    protected override void OnMouseLeave(EventArgs e)
    {
        base.OnMouseLeave(e);
        if (_hover != -1)
        {
            _hover = -1;
            Cursor = Cursors.Default;
            Invalidate();
        }
    }

    protected override void OnMouseDown(MouseEventArgs e)
    {
        base.OnMouseDown(e);
        if (e.Button != MouseButtons.Left) return;
        int hit = HitTest(e.Location);
        if (hit == 0) { if (OnMinimize != null) OnMinimize(); return; }
        if (hit == 1) { if (OnMaximize != null) OnMaximize(); return; }
        if (hit == 2) { if (OnClose != null) OnClose(); return; }

        Form form = FindForm();
        if (form == null) return;
        ReleaseCapture();
        SendMessage(form.Handle, WM_NCLBUTTONDOWN, (IntPtr)HTCAPTION, IntPtr.Zero);
    }

    protected override void OnMouseDoubleClick(MouseEventArgs e)
    {
        base.OnMouseDoubleClick(e);
        if (HitTest(e.Location) < 0 && OnMaximize != null) OnMaximize();
    }
}
