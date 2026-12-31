// O Kraken no Windows: um arquivo só que instala, abre e desinstala.
//
// Fora da pasta de instalação, ele é o instalador. Dentro dela, abre o programa. Com /desinstalar, tira.
// Só para o usuário atual: não pede administrador, não baixa nada e não abre porta.
// Compilado por scripts/montar_pc.py com o csc.exe que já vem no Windows (C# 5).

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

static class Kraken
{
    const string Name = "Kraken Mesh";
    const string Exe = "Kraken.exe";
    const string Program = "kraken-pc.pyzw";
    const string License = "LICENSE.txt";
    const string UninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\KrakenMesh";
    const string PythonSite = "https://www.python.org/downloads/windows/";

    static readonly Color Ground = Color.FromArgb(8, 13, 11);
    static readonly Color Field = Color.FromArgb(12, 32, 28);
    static readonly Color Ice = Color.FromArgb(232, 240, 233);
    static readonly Color Quiet = Color.FromArgb(160, 178, 168);
    static readonly Color Acid = Color.FromArgb(156, 255, 69);
    static readonly Color Amber = Color.FromArgb(255, 180, 84);

    static string Me { get { return Assembly.GetExecutingAssembly().Location; } }
    static string Here { get { return Path.GetDirectoryName(Me); } }

    static string Home
    {
        get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".kraken-mesh"); }
    }

    static string Place
    {
        get
        {
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return Path.Combine(local, "Programs", "KrakenMesh");
        }
    }

    [STAThread]
    static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        List<string> asked = new List<string>(args);
        bool silent = asked.Contains("/silencioso");
        string folder = Place;
        string from = null;
        foreach (string arg in args)
        {
            if (arg.StartsWith("/pasta:")) folder = Path.GetFullPath(arg.Substring(7));
            if (arg.StartsWith("/tirar:")) from = Path.GetFullPath(arg.Substring(7));
        }
        // Pasta escolhida à mão é para teste: sem atalho e sem registro, para não mexer no Windows.
        bool known = string.Equals(folder.TrimEnd('\\'), Place, StringComparison.OrdinalIgnoreCase);
        try
        {
            if (from != null) return Remove(from, silent);
            if (asked.Contains("/desinstalar")) return LeaveFirst(silent);
            if (File.Exists(Path.Combine(Here, Program))) return Open(Here);
            if (silent)
            {
                Install(folder, known, known && !asked.Contains("/sem-icone"));
                return 0;
            }
            using (Setup window = new Setup())
            {
                if (asked.Contains("/conferir")) return window.Handle == IntPtr.Zero ? 1 : 0; // só monta a janela
                Application.Run(window);
            }
            return 0;
        }
        catch (Exception error)
        {
            if (silent || asked.Contains("/conferir")) return 1;
            MessageBox.Show(error.Message, Name, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return 1;
        }
    }

    // ---- achar o Python e o ssh ----------------------------------------------------------------

    /// O pythonw de um Python 3.11 ou mais novo, com janela; null se não há.
    static string FindPython()
    {
        foreach (string[] way in Pythons())
        {
            if (way[0] == null) continue;
            string said = Ask(way[0], way[1] + "-I -c \"import sys, tkinter; assert sys.version_info >= (3, 11); print(sys.executable)\"");
            if (said == null) continue;
            string quiet = Path.Combine(Path.GetDirectoryName(said) ?? "", "pythonw.exe");
            if (File.Exists(quiet)) return quiet;
        }
        return null;
    }

    static IEnumerable<string[]> Pythons()
    {
        yield return new string[] { Which("py.exe"), "-3 " };
        yield return new string[] { Which("python.exe"), "" };
        foreach (RegistryKey root in new RegistryKey[] { Registry.CurrentUser, Registry.LocalMachine })
        {
            using (RegistryKey core = root.OpenSubKey(@"Software\Python\PythonCore"))
            {
                if (core == null) continue;
                foreach (string version in core.GetSubKeyNames())
                {
                    using (RegistryKey spot = core.OpenSubKey(version + @"\InstallPath"))
                    {
                        string path = spot == null ? null : spot.GetValue("") as string;
                        if (!string.IsNullOrEmpty(path)) yield return new string[] { Path.Combine(path, "python.exe"), "" };
                    }
                }
            }
        }
    }

    /// Primeira linha que o programa escreveu; null se ele não existe, falhou ou demorou.
    static string Ask(string file, string args)
    {
        ProcessStartInfo how = new ProcessStartInfo(file, args);
        how.UseShellExecute = false;
        how.CreateNoWindow = true;
        how.RedirectStandardOutput = true;
        how.RedirectStandardError = true;
        how.WorkingDirectory = Environment.SystemDirectory;
        try
        {
            using (Process run = Process.Start(how))
            {
                run.ErrorDataReceived += delegate { };
                run.BeginErrorReadLine();
                string line = null;
                Thread read = new Thread(delegate() { line = run.StandardOutput.ReadLine(); });
                read.IsBackground = true;
                read.Start();
                if (!run.WaitForExit(15000))
                {
                    run.Kill();
                    return null;
                }
                read.Join(2000);
                return run.ExitCode == 0 && !string.IsNullOrEmpty(line) ? line.Trim() : null;
            }
        }
        catch (System.ComponentModel.Win32Exception)
        {
            return null;
        }
    }

    /// Procura só no PATH e no Windows. Sem isto o Windows olharia primeiro a pasta deste arquivo,
    /// que pode ser a de downloads, e abriria um "python.exe" que alguém deixou lá.
    static string Which(string name)
    {
        List<string> spots = new List<string>((Environment.GetEnvironmentVariable("PATH") ?? "").Split(';'));
        spots.Add(Environment.GetFolderPath(Environment.SpecialFolder.Windows));
        spots.Add(Path.Combine(Environment.SystemDirectory, "OpenSSH"));
        foreach (string raw in spots)
        {
            string spot = raw.Trim().Trim('"');
            try
            {
                if (spot.Length == 0 || !Path.IsPathRooted(spot)) continue;
                if (string.Equals(spot.TrimEnd('\\'), Here, StringComparison.OrdinalIgnoreCase)) continue;
                string full = Path.Combine(spot, name);
                if (File.Exists(full)) return full;
            }
            catch (ArgumentException)
            {
            }
        }
        return null;
    }

    // ---- abrir ----------------------------------------------------------------------------------

    static int Open(string folder)
    {
        string python = FindPython();
        if (python == null)
        {
            DialogResult go = MessageBox.Show(
                "O Kraken precisa do Python 3.11 ou mais novo, que é gratuito.\n\nAbrir o site do Python?",
                Name, MessageBoxButtons.YesNo, MessageBoxIcon.Information);
            if (go == DialogResult.Yes) Process.Start(PythonSite);
            return 1;
        }
        ProcessStartInfo how = new ProcessStartInfo(python, "-I \"" + Path.Combine(folder, Program) + "\"");
        how.UseShellExecute = false;
        how.WorkingDirectory = folder;
        Process.Start(how).Dispose();
        return 0;
    }

    // ---- instalar -------------------------------------------------------------------------------

    static byte[] Inside(string name)
    {
        using (Stream from = Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
        {
            if (from == null) throw new InvalidOperationException("este instalador está incompleto; baixe de novo");
            MemoryStream to = new MemoryStream();
            from.CopyTo(to);
            return to.ToArray();
        }
    }

    /// Escreve ao lado e troca de uma vez: se faltar luz ou espaço, o que já funcionava continua.
    static void Put(string path, byte[] body)
    {
        string fresh = path + ".novo";
        File.WriteAllBytes(fresh, body);
        if (File.Exists(path)) File.Delete(path);
        File.Move(fresh, path);
    }

    static void Install(string folder, bool register, bool desktop)
    {
        Directory.CreateDirectory(folder);
        Put(Path.Combine(folder, License), Inside("license"));
        Put(Path.Combine(folder, Program), Inside("program"));
        Put(Path.Combine(folder, Exe), File.ReadAllBytes(Me));
        if (!register) return;
        string exe = Path.Combine(folder, Exe);
        Shortcut(StartLink, exe);
        if (desktop) Shortcut(DesktopLink, exe);
        using (RegistryKey key = Registry.CurrentUser.CreateSubKey(UninstallKey))
        {
            key.SetValue("DisplayName", Name);
            key.SetValue("DisplayVersion", Application.ProductVersion);
            key.SetValue("DisplayIcon", exe);
            key.SetValue("InstallLocation", folder);
            key.SetValue("UninstallString", "\"" + exe + "\" /desinstalar");
            key.SetValue("QuietUninstallString", "\"" + exe + "\" /desinstalar /silencioso");
            key.SetValue("EstimatedSize", 1500, RegistryValueKind.DWord);
            key.SetValue("NoModify", 1, RegistryValueKind.DWord);
            key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }
    }

    static string StartLink
    {
        get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), Name + ".lnk"); }
    }

    static string DesktopLink
    {
        get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), Name + ".lnk"); }
    }

    static object Call(object on, string name, BindingFlags kind, params object[] args)
    {
        return on.GetType().InvokeMember(name, kind, null, on, args);
    }

    static void Shortcut(string link, string exe)
    {
        object shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        object item = Call(shell, "CreateShortcut", BindingFlags.InvokeMethod, link);
        Call(item, "TargetPath", BindingFlags.SetProperty, exe);
        Call(item, "WorkingDirectory", BindingFlags.SetProperty, Path.GetDirectoryName(exe));
        Call(item, "Description", BindingFlags.SetProperty, "Controla o servidor dos seus celulares");
        Call(item, "Save", BindingFlags.InvokeMethod);
    }

    // ---- desinstalar ----------------------------------------------------------------------------

    /// Um programa não apaga a si mesmo: uma cópia, na pasta temporária, faz o resto.
    static int LeaveFirst(bool silent)
    {
        if (!File.Exists(Path.Combine(Here, Program))) throw new InvalidOperationException("o Kraken não está instalado nesta pasta");
        if (!silent && MessageBox.Show("Tirar o Kraken deste computador?", Name, MessageBoxButtons.YesNo,
            MessageBoxIcon.Question) != DialogResult.Yes) return 0;
        string copy = Path.Combine(Path.GetTempPath(), "kraken-" + Guid.NewGuid().ToString("N") + ".exe");
        File.Copy(Me, copy);
        ProcessStartInfo how = new ProcessStartInfo(copy, "\"/tirar:" + Here + "\"" + (silent ? " /silencioso" : ""));
        how.UseShellExecute = false;
        how.WorkingDirectory = Path.GetTempPath();
        Process.Start(how).Dispose();
        return 0;
    }

    static int Remove(string folder, bool silent)
    {
        if (!File.Exists(Path.Combine(folder, Program))) throw new InvalidOperationException("não achei o Kraken em " + folder);
        // Só os arquivos que o instalador pôs. O que mais houver na pasta fica.
        foreach (string name in new string[] { Exe, Program, License }) Drop(Path.Combine(folder, name));
        if (Directory.GetFileSystemEntries(folder).Length == 0) Directory.Delete(folder);
        if (string.Equals(folder.TrimEnd('\\'), Place, StringComparison.OrdinalIgnoreCase))
        {
            Drop(StartLink);
            Drop(DesktopLink);
            Registry.CurrentUser.DeleteSubKeyTree(UninstallKey, false);
        }
        if (!silent)
        {
            string kept = Directory.Exists(Home) ? "\n\nA chave e a lista de celulares ficaram em " + Home
                + ". Para apagar tudo, tire este computador na tela Rede de cada celular e apague essa pasta." : "";
            MessageBox.Show("O Kraken foi tirado deste computador." + kept, Name, MessageBoxButtons.OK, MessageBoxIcon.Information);
        }
        return 0;
    }

    static void Drop(string path)
    {
        for (int turn = 0; ; turn++)
        {
            try
            {
                File.Delete(path);
                return;
            }
            catch (Exception error)
            {
                if (!(error is IOException || error is UnauthorizedAccessException) || turn == 30) throw;
                Thread.Sleep(200);
            }
        }
    }

    // ---- a janela -------------------------------------------------------------------------------

    sealed class Setup : Form
    {
        readonly Label python = Line(150), ssh = Line(178), said = Line(262);
        readonly CheckBox desktop = new CheckBox();
        readonly Button go = new Button(), site = new Button();
        bool ready, done;

        public Setup()
        {
            Text = "Instalar o " + Kraken.Name; // `Name` sozinho aqui é o da janela
            Icon = Icon.ExtractAssociatedIcon(Me);
            BackColor = Ground;
            ForeColor = Ice;
            Font = new Font("Segoe UI", 10F);
            AutoScaleDimensions = new SizeF(96F, 96F);
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(460, 380);
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;

            PictureBox mark = new PictureBox();
            mark.SetBounds(28, 26, 72, 72);
            mark.SizeMode = PictureBoxSizeMode.Zoom;
            mark.Image = Image.FromStream(new MemoryStream(Inside("mark")));
            Controls.Add(mark);

            Label title = Line(30);
            title.SetBounds(116, 30, 320, 34);
            title.Font = new Font("Segoe UI", 17F, FontStyle.Bold);
            title.ForeColor = Acid;
            title.Text = "Kraken no PC";
            Label about = Line(66);
            about.SetBounds(118, 66, 320, 46);
            about.ForeColor = Quiet;
            about.Text = "Controla daqui o servidor dos seus celulares. Não pede administrador.";

            desktop.SetBounds(28, 216, 404, 28);
            desktop.Text = "Pôr um ícone na área de trabalho";
            desktop.Checked = true;
            said.Height = 44;

            Style(go, 28, 318, 200, "Instalar", true);
            Style(site, 240, 318, 192, "Baixar o Python", false);
            go.Click += Act;
            site.Click += delegate { Process.Start(PythonSite); };
            site.Visible = false;
            Controls.AddRange(new Control[] { title, about, python, ssh, desktop, said, go, site });
            AcceptButton = go;
            Shown += delegate { Check(); };
        }

        static Label Line(int top)
        {
            Label line = new Label();
            line.SetBounds(28, top, 404, 26);
            return line;
        }

        static void Style(Button button, int left, int top, int width, string text, bool main)
        {
            button.SetBounds(left, top, width, 42);
            button.Text = text;
            button.FlatStyle = FlatStyle.Flat;
            button.FlatAppearance.BorderColor = Acid;
            button.BackColor = main ? Acid : Field;
            button.ForeColor = main ? Ground : Ice;
            button.Font = new Font("Segoe UI", 10F, FontStyle.Bold);
        }

        void Say(Label line, bool fine, string text)
        {
            line.ForeColor = fine ? Ice : Amber;
            line.Text = (fine ? "✓  " : "!  ") + text;
        }

        void Check()
        {
            go.Enabled = false;
            python.Text = "…  Conferindo o Python";
            ssh.Text = "";
            Thread look = new Thread(delegate()
            {
                bool found = FindPython() != null, tunnel = Which("ssh.exe") != null;
                if (IsHandleCreated) BeginInvoke((MethodInvoker)delegate { Checked(found, tunnel); });
            });
            look.IsBackground = true;
            look.Start();
        }

        void Checked(bool found, bool tunnel)
        {
            ready = found;
            Say(python, found, found ? "Python pronto" : "Falta o Python 3.11 ou mais novo, com a opção tcl/tk");
            Say(ssh, tunnel, tunnel ? "Conexão segura (ssh) pronta" : "Falta o Cliente OpenSSH: Configurações, Recursos opcionais");
            site.Visible = !found;
            go.Enabled = true;
            go.Text = found ? "Instalar" : "Conferir de novo";
            go.Focus();
        }

        void Act(object sender, EventArgs e)
        {
            if (done)
            {
                Open(Place);
                Close();
                return;
            }
            if (!ready)
            {
                Check();
                return;
            }
            try
            {
                Install(Place, true, desktop.Checked);
            }
            catch (Exception error)
            {
                Say(said, false, "Não instalou: " + error.Message);
                return;
            }
            done = true;
            desktop.Visible = false;
            Say(said, true, "Instalado. Ele também está no menu Iniciar, e sai por Aplicativos instalados.");
            go.Text = "Abrir o Kraken";
        }
    }
}
