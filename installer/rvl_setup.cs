using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

namespace RvlSetup
{
    internal sealed class SetupOptions
    {
        public bool Silent;
        public bool Uninstall;
        public bool NoReg;
        public bool NoLaunch;
        public bool KillRunning;
        public string DirOverride;
        public string StartMenuOverride;
        public string DesktopOverride;
    }

    internal static class Program
    {
        private const string AppName = "RVL";
        private const string AppVersion = "0.6.0";
        private const string AppPublisher = "RVL Contributors";
        private const string UninstallSubKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\RVL";
        private const string FullUninstallRegKey = @"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\RVL";

        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        [STAThread]
        private static int Main(string[] args)
        {
            try { SetProcessDPIAware(); } catch { }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            SetupOptions opts = ParseArgs(args);

            if (opts.Uninstall)
            {
                return RunUninstall(opts);
            }

            string exeDir = GetExecutableDirectory();
            string payloadDir = Path.Combine(exeDir, AppName);
            string payloadExe = Path.Combine(payloadDir, "RVL.exe");

            if (!Directory.Exists(payloadDir) || !File.Exists(payloadExe))
            {
                string msg =
                    "RVL installation files were not found next to RVL-Setup.exe (expected RVL\\RVL.exe).\r\n\r\n" +
                    "If you opened RVL-Setup.exe directly inside a .zip preview in Windows Explorer, " +
                    "please extract the entire zip archive to a folder first, then run RVL-Setup.exe.";
                if (opts.Silent)
                {
                    Console.Error.WriteLine(msg);
                }
                else
                {
                    MessageBox.Show(
                        msg,
                        "RVL Setup - Extract Archive First",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error
                    );
                }
                return 2;
            }

            if (opts.Silent)
            {
                return RunSilentInstall(opts, payloadDir);
            }

            using (WizardForm form = new WizardForm(opts, payloadDir))
            {
                Application.Run(form);
                return form.ExitCode;
            }
        }

        internal static string GetExecutableDirectory()
        {
            string dir = Path.GetDirectoryName(Application.ExecutablePath);
            return string.IsNullOrEmpty(dir) ? Environment.CurrentDirectory : dir;
        }

        internal static string GetDefaultInstallDir()
        {
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return Path.Combine(Path.Combine(localAppData, "Programs"), AppName);
        }

        internal static string GetDefaultStartMenuDir()
        {
            return Environment.GetFolderPath(Environment.SpecialFolder.Programs);
        }

        internal static string GetDefaultDesktopDir()
        {
            return Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
        }

        private static SetupOptions ParseArgs(string[] args)
        {
            SetupOptions opts = new SetupOptions();
            if (args == null)
            {
                return opts;
            }

            for (int i = 0; i < args.Length; i++)
            {
                string raw = (args[i] ?? string.Empty).Trim();
                if (raw.Length == 0)
                {
                    continue;
                }

                string upper = raw.ToUpperInvariant();
                if (upper == "/S" || upper == "/SILENT")
                {
                    opts.Silent = true;
                }
                else if (upper == "/UNINSTALL")
                {
                    opts.Uninstall = true;
                }
                else if (upper == "/NO_REG")
                {
                    opts.NoReg = true;
                }
                else if (upper == "/NO_LAUNCH")
                {
                    opts.NoLaunch = true;
                }
                else if (upper == "/KILL_RUNNING")
                {
                    opts.KillRunning = true;
                }
                else if (upper.StartsWith("/DIR="))
                {
                    opts.DirOverride = CleanPathArg(raw.Substring(5));
                }
                else if (upper.StartsWith("/STARTMENU="))
                {
                    opts.StartMenuOverride = CleanPathArg(raw.Substring(11));
                }
                else if (upper.StartsWith("/DESKTOP="))
                {
                    opts.DesktopOverride = CleanPathArg(raw.Substring(9));
                }
            }
            return opts;
        }

        private static string CleanPathArg(string val)
        {
            if (string.IsNullOrEmpty(val))
            {
                return string.Empty;
            }
            string trimmed = val.Trim().Trim('"');
            if (trimmed.Length == 0)
            {
                return string.Empty;
            }
            try
            {
                return Path.GetFullPath(trimmed);
            }
            catch
            {
                return trimmed;
            }
        }

        internal static string NormalizeDirPrefix(string dirPath)
        {
            string full = Path.GetFullPath(dirPath);
            return full.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar) + Path.DirectorySeparatorChar;
        }

        internal static List<Process> FindRunningProcessesInDir(string targetDir)
        {
            List<Process> matches = new List<Process>();
            if (string.IsNullOrEmpty(targetDir))
            {
                return matches;
            }

            string prefix;
            try
            {
                prefix = NormalizeDirPrefix(targetDir);
            }
            catch
            {
                return matches;
            }

            int currentPid = Process.GetCurrentProcess().Id;
            Process[] all = Process.GetProcesses();
            for (int i = 0; i < all.Length; i++)
            {
                Process p = all[i];
                bool keep = false;
                try
                {
                    if (p.Id == currentPid)
                    {
                        continue;
                    }
                    string pname = p.ProcessName ?? string.Empty;
                    if (!pname.Equals("RVL", StringComparison.OrdinalIgnoreCase) &&
                        !pname.Equals("ffmpeg", StringComparison.OrdinalIgnoreCase) &&
                        !pname.Equals("ffprobe", StringComparison.OrdinalIgnoreCase))
                    {
                        continue;
                    }

                    string modPath = Path.GetFullPath(p.MainModule.FileName);
                    if (modPath.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                    {
                        matches.Add(p);
                        keep = true;
                    }
                }
                catch
                {
                    // Access denied or process exited
                }
                finally
                {
                    if (!keep)
                    {
                        try { p.Dispose(); } catch { }
                    }
                }
            }
            return matches;
        }

        internal static void DisposeProcessList(List<Process> list)
        {
            if (list == null) return;
            for (int i = 0; i < list.Count; i++)
            {
                try { list[i].Dispose(); } catch { }
            }
            list.Clear();
        }

        internal static bool EnsureNoRunningProcesses(string targetDir, bool silent, bool killRunning, IWin32Window owner, out int exitCode)
        {
            exitCode = 0;
            List<Process> running = FindRunningProcessesInDir(targetDir);
            if (running.Count == 0)
            {
                return true;
            }

            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < running.Count; i++)
            {
                try
                {
                    sb.AppendLine(" - " + running[i].ProcessName + " (PID " + running[i].Id + ")");
                }
                catch { }
            }

            if (silent)
            {
                if (!killRunning)
                {
                    Console.Error.WriteLine(
                        "Cannot proceed because RVL processes are running in '" + targetDir + "':\r\n" +
                        sb.ToString() +
                        "Close them or pass /KILL_RUNNING."
                    );
                    DisposeProcessList(running);
                    exitCode = 3;
                    return false;
                }
            }
            else
            {
                DialogResult res = MessageBox.Show(
                    owner,
                    "The following processes are currently running from the target folder:\r\n\r\n" +
                    sb.ToString() +
                    "\r\nClose them automatically and continue?",
                    "RVL Setup - Running Processes Detected",
                    MessageBoxButtons.YesNo,
                    MessageBoxIcon.Warning
                );
                if (res != DialogResult.Yes)
                {
                    DisposeProcessList(running);
                    exitCode = 3;
                    return false;
                }
            }

            for (int i = 0; i < running.Count; i++)
            {
                Process p = running[i];
                try
                {
                    if (!p.HasExited)
                    {
                        p.Kill();
                        p.WaitForExit(3000);
                    }
                }
                catch { }
            }
            DisposeProcessList(running);

            List<Process> remaining = FindRunningProcessesInDir(targetDir);
            if (remaining.Count > 0)
            {
                DisposeProcessList(remaining);
                string err = "Failed to terminate running RVL processes in '" + targetDir + "'.";
                if (silent)
                {
                    Console.Error.WriteLine(err);
                }
                else
                {
                    MessageBox.Show(owner, err, "RVL Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
                }
                exitCode = 3;
                return false;
            }
            return true;
        }

        private static int RunSilentInstall(SetupOptions opts, string payloadDir)
        {
            string installDir = string.IsNullOrEmpty(opts.DirOverride) ? GetDefaultInstallDir() : opts.DirOverride;
            string startMenuDir = string.IsNullOrEmpty(opts.StartMenuOverride) ? GetDefaultStartMenuDir() : opts.StartMenuOverride;
            string desktopDir = string.IsNullOrEmpty(opts.DesktopOverride) ? GetDefaultDesktopDir() : opts.DesktopOverride;

            int procExit;
            if (!EnsureNoRunningProcesses(installDir, true, opts.KillRunning, null, out procExit))
            {
                return procExit;
            }

            try
            {
                PerformInstall(
                    payloadDir,
                    installDir,
                    startMenuDir,
                    desktopDir,
                    true,
                    true,
                    !opts.NoReg,
                    !opts.NoLaunch,
                    null
                );
                return 0;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("Installation failed: " + ex.Message);
                return 1;
            }
        }

        internal static void PerformInstall(
            string payloadDir,
            string installDir,
            string startMenuRoot,
            string desktopRoot,
            bool createStartMenu,
            bool createDesktop,
            bool registerUninstall,
            bool launchAfter,
            Action<int, string> progressCallback
        )
        {
            installDir = Path.GetFullPath(installDir);
            Directory.CreateDirectory(installDir);

            string[] files = Directory.GetFiles(payloadDir, "*", SearchOption.AllDirectories);
            string[] dirs = Directory.GetDirectories(payloadDir, "*", SearchOption.AllDirectories);

            if (progressCallback != null) progressCallback(2, "Creating directories...");
            for (int i = 0; i < dirs.Length; i++)
            {
                string rel = GetRelativePath(payloadDir, dirs[i]);
                Directory.CreateDirectory(Path.Combine(installDir, rel));
            }

            int total = Math.Max(1, files.Length);
            for (int i = 0; i < files.Length; i++)
            {
                string src = files[i];
                string rel = GetRelativePath(payloadDir, src);
                string dst = Path.Combine(installDir, rel);
                string dstParent = Path.GetDirectoryName(dst);
                if (!string.IsNullOrEmpty(dstParent))
                {
                    Directory.CreateDirectory(dstParent);
                }
                CopyFileForce(src, dst);

                if (progressCallback != null && (i % 10 == 0 || i == files.Length - 1))
                {
                    int pct = 5 + (int)Math.Round(((i + 1) * 80.0) / total);
                    progressCallback(Math.Min(85, pct), "Copying " + rel + "...");
                }
            }

            if (progressCallback != null) progressCallback(88, "Installing uninstaller...");
            string uninstallerPath = Path.Combine(installDir, "RVL-Uninstaller.exe");
            CopyFileForce(Application.ExecutablePath, uninstallerPath);

            string installedExe = Path.Combine(installDir, "RVL.exe");
            string startMenuShortcutPath = string.Empty;
            string desktopShortcutPath = string.Empty;

            if (createStartMenu)
            {
                if (progressCallback != null) progressCallback(92, "Creating Start Menu shortcut...");
                string smFolder = Path.Combine(startMenuRoot, AppName);
                Directory.CreateDirectory(smFolder);
                startMenuShortcutPath = Path.Combine(smFolder, AppName + ".lnk");
                CreateShortcut(startMenuShortcutPath, installedExe, installDir, installedExe + ",0", "RVL Media Player");
            }

            if (createDesktop)
            {
                if (progressCallback != null) progressCallback(95, "Creating Desktop shortcut...");
                Directory.CreateDirectory(desktopRoot);
                desktopShortcutPath = Path.Combine(desktopRoot, AppName + ".lnk");
                CreateShortcut(desktopShortcutPath, installedExe, installDir, installedExe + ",0", "RVL Media Player");
            }

            string recordedRegKey = string.Empty;
            if (registerUninstall)
            {
                if (progressCallback != null) progressCallback(97, "Registering Add/Remove Programs entry...");
                using (RegistryKey key = Registry.CurrentUser.CreateSubKey(UninstallSubKey))
                {
                    if (key != null)
                    {
                        key.SetValue("DisplayName", AppName, RegistryValueKind.String);
                        key.SetValue("DisplayVersion", AppVersion, RegistryValueKind.String);
                        key.SetValue("Publisher", AppPublisher, RegistryValueKind.String);
                        key.SetValue("InstallLocation", installDir, RegistryValueKind.String);
                        key.SetValue("DisplayIcon", installedExe + ",0", RegistryValueKind.String);
                        key.SetValue("UninstallString", "\"" + uninstallerPath + "\" /UNINSTALL", RegistryValueKind.String);
                        key.SetValue("NoModify", 1, RegistryValueKind.DWord);
                        key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
                        recordedRegKey = FullUninstallRegKey;
                    }
                }
            }

            if (progressCallback != null) progressCallback(99, "Writing install manifest...");
            Dictionary<string, object> manifest = new Dictionary<string, object>();
            manifest["app_name"] = AppName;
            manifest["app_version"] = AppVersion;
            manifest["install_dir"] = installDir;
            manifest["start_menu_shortcut"] = startMenuShortcutPath;
            manifest["desktop_shortcut"] = desktopShortcutPath;
            manifest["reg_key"] = recordedRegKey;

            JavaScriptSerializer ser = new JavaScriptSerializer();
            string json = ser.Serialize(manifest);
            string manifestPath = Path.Combine(installDir, "install-manifest.json");
            File.WriteAllText(manifestPath, json, new UTF8Encoding(false));

            if (progressCallback != null) progressCallback(100, "Installation complete.");

            if (launchAfter && File.Exists(installedExe))
            {
                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = installedExe;
                psi.WorkingDirectory = installDir;
                psi.UseShellExecute = true;
                Process.Start(psi);
            }
        }

        private static void CopyFileForce(string src, string dst)
        {
            if (File.Exists(dst))
            {
                FileAttributes attrs = File.GetAttributes(dst);
                if ((attrs & FileAttributes.ReadOnly) != 0)
                {
                    File.SetAttributes(dst, attrs & ~FileAttributes.ReadOnly);
                }
            }
            File.Copy(src, dst, true);
        }

        private static string GetRelativePath(string baseDir, string fullPath)
        {
            string normBase = NormalizeDirPrefix(baseDir);
            string normFull = Path.GetFullPath(fullPath);
            if (normFull.StartsWith(normBase, StringComparison.OrdinalIgnoreCase))
            {
                return normFull.Substring(normBase.Length);
            }
            return Path.GetFileName(normFull);
        }

        private static void CreateShortcut(string shortcutPath, string targetPath, string workingDir, string iconLocation, string description)
        {
            Type shellType = Type.GetTypeFromProgID("WScript.Shell");
            if (shellType == null)
            {
                throw new InvalidOperationException("WScript.Shell COM ProgID is unavailable.");
            }

            object shell = null;
            object shortcut = null;
            try
            {
                shell = Activator.CreateInstance(shellType);
                shortcut = shellType.InvokeMember(
                    "CreateShortcut",
                    BindingFlags.InvokeMethod,
                    null,
                    shell,
                    new object[] { shortcutPath }
                );
                Type scType = shortcut.GetType();
                scType.InvokeMember("TargetPath", BindingFlags.SetProperty, null, shortcut, new object[] { targetPath });
                scType.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, shortcut, new object[] { workingDir });
                scType.InvokeMember("IconLocation", BindingFlags.SetProperty, null, shortcut, new object[] { iconLocation });
                scType.InvokeMember("Description", BindingFlags.SetProperty, null, shortcut, new object[] { description });
                scType.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
            }
            finally
            {
                if (shortcut != null && Marshal.IsComObject(shortcut))
                {
                    try { Marshal.FinalReleaseComObject(shortcut); } catch { }
                }
                if (shell != null && Marshal.IsComObject(shell))
                {
                    try { Marshal.FinalReleaseComObject(shell); } catch { }
                }
            }
        }

        private static int RunUninstall(SetupOptions opts)
        {
            string exeDir = GetExecutableDirectory();
            string installDir;
            if (!string.IsNullOrEmpty(opts.DirOverride))
            {
                installDir = Path.GetFullPath(opts.DirOverride);
            }
            else if (File.Exists(Path.Combine(exeDir, "install-manifest.json")))
            {
                installDir = Path.GetFullPath(exeDir);
            }
            else
            {
                installDir = Path.GetFullPath(GetDefaultInstallDir());
            }

            if (!opts.Silent)
            {
                DialogResult confirm = MessageBox.Show(
                    "Uninstall RVL from:\r\n" + installDir + "?",
                    "Uninstall RVL",
                    MessageBoxButtons.YesNo,
                    MessageBoxIcon.Question
                );
                if (confirm != DialogResult.Yes)
                {
                    return 0;
                }
            }

            int procExit;
            if (!EnsureNoRunningProcesses(installDir, opts.Silent, opts.KillRunning, null, out procExit))
            {
                return procExit;
            }

            string manifestPath = Path.Combine(installDir, "install-manifest.json");
            Dictionary<string, object> manifest = null;
            if (File.Exists(manifestPath))
            {
                try
                {
                    string raw = File.ReadAllText(manifestPath, Encoding.UTF8);
                    JavaScriptSerializer ser = new JavaScriptSerializer();
                    manifest = ser.Deserialize<Dictionary<string, object>>(raw);
                }
                catch { }
            }

            try
            {
                List<string> shortcutTargets = new List<string>();
                string manifestStartMenu = GetManifestString(manifest, "start_menu_shortcut");
                string manifestDesktop = GetManifestString(manifest, "desktop_shortcut");
                string manifestRegKey = GetManifestString(manifest, "reg_key");

                if (!string.IsNullOrEmpty(manifestStartMenu))
                {
                    shortcutTargets.Add(manifestStartMenu);
                }
                if (!string.IsNullOrEmpty(opts.StartMenuOverride))
                {
                    shortcutTargets.Add(Path.Combine(Path.Combine(opts.StartMenuOverride, AppName), AppName + ".lnk"));
                }
                else if (manifest == null)
                {
                    shortcutTargets.Add(Path.Combine(Path.Combine(GetDefaultStartMenuDir(), AppName), AppName + ".lnk"));
                }

                if (!string.IsNullOrEmpty(manifestDesktop))
                {
                    shortcutTargets.Add(manifestDesktop);
                }
                if (!string.IsNullOrEmpty(opts.DesktopOverride))
                {
                    shortcutTargets.Add(Path.Combine(opts.DesktopOverride, AppName + ".lnk"));
                }
                else if (manifest == null)
                {
                    shortcutTargets.Add(Path.Combine(GetDefaultDesktopDir(), AppName + ".lnk"));
                }

                HashSet<string> candidateEmptyDirs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                for (int i = 0; i < shortcutTargets.Count; i++)
                {
                    string lnk = shortcutTargets[i];
                    if (string.IsNullOrEmpty(lnk)) continue;
                    try
                    {
                        if (File.Exists(lnk))
                        {
                            File.Delete(lnk);
                        }
                        string parent = Path.GetDirectoryName(lnk);
                        if (!string.IsNullOrEmpty(parent) &&
                            string.Equals(Path.GetFileName(parent), AppName, StringComparison.OrdinalIgnoreCase))
                        {
                            candidateEmptyDirs.Add(parent);
                        }
                    }
                    catch { }
                }

                foreach (string dir in candidateEmptyDirs)
                {
                    try
                    {
                        if (Directory.Exists(dir) && Directory.GetFileSystemEntries(dir).Length == 0)
                        {
                            Directory.Delete(dir, false);
                        }
                    }
                    catch { }
                }

                if (!opts.NoReg && (manifest == null || !string.IsNullOrEmpty(manifestRegKey)))
                {
                    try
                    {
                        Registry.CurrentUser.DeleteSubKeyTree(UninstallSubKey, false);
                    }
                    catch { }
                }

                string currentExe = Path.GetFullPath(Application.ExecutablePath);
                string installDirPrefix = NormalizeDirPrefix(installDir);
                bool runningFromInside = currentExe.StartsWith(installDirPrefix, StringComparison.OrdinalIgnoreCase);

                if (Directory.Exists(installDir))
                {
                    if (runningFromInside)
                    {
                        DeleteDirectoryContentsExcept(installDir, currentExe);
                    }
                    else
                    {
                        ClearReadOnlyRecursive(installDir);
                        Directory.Delete(installDir, true);
                    }
                }

                if (!opts.Silent)
                {
                    MessageBox.Show(
                        "RVL has been uninstalled.",
                        "Uninstall RVL",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Information
                    );
                }

                if (runningFromInside && Directory.Exists(installDir))
                {
                    string workDir = Path.GetTempPath();
                    if (!Directory.Exists(workDir))
                    {
                        workDir = Environment.SystemDirectory;
                    }
                    try
                    {
                        Environment.CurrentDirectory = workDir;
                    }
                    catch { }

                    string cleanInstallDir = installDir.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
                    string cmdArgs = "/c for /L %i in (1,1,15) do @(del /f /q \"" + currentExe + "\" >nul 2>&1 & if exist \"" + currentExe + "\" ping 127.0.0.1 -n 2 >nul) & if not exist \"" + currentExe + "\" rmdir \"" + cleanInstallDir + "\" >nul 2>&1";
                    ProcessStartInfo psi = new ProcessStartInfo("cmd.exe", cmdArgs);
                    psi.WorkingDirectory = workDir;
                    psi.CreateNoWindow = true;
                    psi.UseShellExecute = false;
                    psi.WindowStyle = ProcessWindowStyle.Hidden;
                    Process.Start(psi);
                }
                return 0;
            }
            catch (Exception ex)
            {
                if (opts.Silent)
                {
                    Console.Error.WriteLine("Uninstall failed: " + ex.Message);
                }
                else
                {
                    MessageBox.Show("Uninstall failed: " + ex.Message, "Uninstall RVL", MessageBoxButtons.OK, MessageBoxIcon.Error);
                }
                return 1;
            }
        }

        private static string GetManifestString(Dictionary<string, object> manifest, string key)
        {
            if (manifest == null || !manifest.ContainsKey(key) || manifest[key] == null)
            {
                return string.Empty;
            }
            return manifest[key].ToString();
        }

        private static void ClearReadOnlyRecursive(string dir)
        {
            try
            {
                string[] files = Directory.GetFiles(dir, "*", SearchOption.AllDirectories);
                for (int i = 0; i < files.Length; i++)
                {
                    try
                    {
                        FileAttributes attrs = File.GetAttributes(files[i]);
                        if ((attrs & FileAttributes.ReadOnly) != 0)
                        {
                            File.SetAttributes(files[i], attrs & ~FileAttributes.ReadOnly);
                        }
                    }
                    catch { }
                }
            }
            catch { }
        }

        private static void DeleteDirectoryContentsExcept(string dir, string keepFileFullPath)
        {
            string[] subdirs = Directory.GetDirectories(dir);
            for (int i = 0; i < subdirs.Length; i++)
            {
                string sub = subdirs[i];
                if (!keepFileFullPath.StartsWith(NormalizeDirPrefix(sub), StringComparison.OrdinalIgnoreCase))
                {
                    ClearReadOnlyRecursive(sub);
                    try { Directory.Delete(sub, true); } catch { }
                }
                else
                {
                    DeleteDirectoryContentsExcept(sub, keepFileFullPath);
                    try
                    {
                        if (Directory.GetFileSystemEntries(sub).Length == 0)
                        {
                            Directory.Delete(sub, false);
                        }
                    }
                    catch { }
                }
            }

            string[] files = Directory.GetFiles(dir);
            for (int i = 0; i < files.Length; i++)
            {
                string f = Path.GetFullPath(files[i]);
                if (!f.Equals(keepFileFullPath, StringComparison.OrdinalIgnoreCase))
                {
                    try
                    {
                        FileAttributes attrs = File.GetAttributes(f);
                        if ((attrs & FileAttributes.ReadOnly) != 0)
                        {
                            File.SetAttributes(f, attrs & ~FileAttributes.ReadOnly);
                        }
                        File.Delete(f);
                    }
                    catch { }
                }
            }
        }
    }

    internal sealed class WizardForm : Form
    {
        private readonly SetupOptions _opts;
        private readonly string _payloadDir;
        private readonly TextBox _txtDir;
        private readonly Button _btnBrowse;
        private readonly CheckBox _chkStartMenu;
        private readonly CheckBox _chkDesktop;
        private readonly CheckBox _chkRegister;
        private readonly CheckBox _chkLaunch;
        private readonly ProgressBar _progressBar;
        private readonly Label _lblStatus;
        private readonly Button _btnInstall;
        private readonly Button _btnCancel;
        private bool _isInstalling;

        public int ExitCode { get; private set; }

        public WizardForm(SetupOptions opts, string payloadDir)
        {
            _opts = opts;
            _payloadDir = payloadDir;
            ExitCode = 0;

            Text = "RVL Setup — v0.6.0";
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = true;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(520, 360);
            Font = new Font("Segoe UI", 9.5F, FontStyle.Regular);

            try
            {
                Icon appIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                if (appIcon != null)
                {
                    Icon = appIcon;
                }
            }
            catch { }

            Panel headerPanel = new Panel();
            headerPanel.BackColor = Color.FromArgb(24, 28, 36);
            headerPanel.Dock = DockStyle.Top;
            headerPanel.Height = 76;

            PictureBox picIcon = new PictureBox();
            picIcon.Size = new Size(48, 48);
            picIcon.Location = new Point(18, 14);
            picIcon.SizeMode = PictureBoxSizeMode.StretchImage;
            if (Icon != null)
            {
                picIcon.Image = Icon.ToBitmap();
            }

            Label lblTitle = new Label();
            lblTitle.Text = "Install RVL Media Player";
            lblTitle.ForeColor = Color.White;
            lblTitle.Font = new Font("Segoe UI", 13F, FontStyle.Bold);
            lblTitle.AutoSize = true;
            lblTitle.Location = new Point(78, 14);

            Label lblSub = new Label();
            lblSub.Text = "Version 0.6.0 (64-bit Windows)";
            lblSub.ForeColor = Color.FromArgb(190, 200, 215);
            lblSub.Font = new Font("Segoe UI", 9F, FontStyle.Regular);
            lblSub.AutoSize = true;
            lblSub.Location = new Point(80, 42);

            headerPanel.Controls.Add(picIcon);
            headerPanel.Controls.Add(lblTitle);
            headerPanel.Controls.Add(lblSub);
            Controls.Add(headerPanel);

            Label lblDir = new Label();
            lblDir.Text = "Destination Folder:";
            lblDir.AutoSize = true;
            lblDir.Location = new Point(20, 92);
            Controls.Add(lblDir);

            _txtDir = new TextBox();
            _txtDir.Location = new Point(20, 114);
            _txtDir.Size = new Size(388, 24);
            _txtDir.Text = string.IsNullOrEmpty(opts.DirOverride) ? Program.GetDefaultInstallDir() : opts.DirOverride;
            Controls.Add(_txtDir);

            _btnBrowse = new Button();
            _btnBrowse.Text = "Browse...";
            _btnBrowse.Location = new Point(416, 112);
            _btnBrowse.Size = new Size(84, 27);
            _btnBrowse.Click += OnBrowseClick;
            Controls.Add(_btnBrowse);

            _chkStartMenu = new CheckBox();
            _chkStartMenu.Text = "Create Start Menu shortcut";
            _chkStartMenu.Checked = true;
            _chkStartMenu.AutoSize = true;
            _chkStartMenu.Location = new Point(22, 152);
            Controls.Add(_chkStartMenu);

            _chkDesktop = new CheckBox();
            _chkDesktop.Text = "Create Desktop shortcut";
            _chkDesktop.Checked = true;
            _chkDesktop.AutoSize = true;
            _chkDesktop.Location = new Point(22, 178);
            Controls.Add(_chkDesktop);

            _chkRegister = new CheckBox();
            _chkRegister.Text = "Register Add/Remove Programs uninstaller";
            _chkRegister.Checked = !opts.NoReg;
            _chkRegister.AutoSize = true;
            _chkRegister.Location = new Point(22, 204);
            Controls.Add(_chkRegister);

            _chkLaunch = new CheckBox();
            _chkLaunch.Text = "Launch RVL after install";
            _chkLaunch.Checked = !opts.NoLaunch;
            _chkLaunch.AutoSize = true;
            _chkLaunch.Location = new Point(22, 230);
            Controls.Add(_chkLaunch);

            _lblStatus = new Label();
            _lblStatus.Text = "Ready to install.";
            _lblStatus.AutoSize = false;
            _lblStatus.Size = new Size(480, 20);
            _lblStatus.Location = new Point(20, 264);
            Controls.Add(_lblStatus);

            _progressBar = new ProgressBar();
            _progressBar.Location = new Point(20, 286);
            _progressBar.Size = new Size(480, 18);
            _progressBar.Minimum = 0;
            _progressBar.Maximum = 100;
            Controls.Add(_progressBar);

            _btnInstall = new Button();
            _btnInstall.Text = "Install";
            _btnInstall.Size = new Size(96, 30);
            _btnInstall.Location = new Point(300, 316);
            _btnInstall.Click += OnInstallClick;
            Controls.Add(_btnInstall);

            _btnCancel = new Button();
            _btnCancel.Text = "Cancel";
            _btnCancel.Size = new Size(96, 30);
            _btnCancel.Location = new Point(404, 316);
            _btnCancel.Click += OnCancelClick;
            Controls.Add(_btnCancel);

            AcceptButton = _btnInstall;
            CancelButton = _btnCancel;
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (_isInstalling)
            {
                e.Cancel = true;
                return;
            }
            base.OnFormClosing(e);
        }

        private void OnBrowseClick(object sender, EventArgs e)
        {
            using (FolderBrowserDialog dlg = new FolderBrowserDialog())
            {
                dlg.Description = "Select RVL installation folder";
                dlg.SelectedPath = _txtDir.Text;
                if (dlg.ShowDialog(this) == DialogResult.OK && !string.IsNullOrEmpty(dlg.SelectedPath))
                {
                    string selected = dlg.SelectedPath.Trim();
                    string leaf = Path.GetFileName(selected.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
                    if (!string.Equals(leaf, "RVL", StringComparison.OrdinalIgnoreCase))
                    {
                        selected = Path.Combine(selected, "RVL");
                    }
                    _txtDir.Text = selected;
                }
            }
        }

        private void OnCancelClick(object sender, EventArgs e)
        {
            if (!_isInstalling)
            {
                ExitCode = 1;
                Close();
            }
        }

        private void OnInstallClick(object sender, EventArgs e)
        {
            if (_isInstalling) return;

            string targetDir = (_txtDir.Text ?? string.Empty).Trim();
            if (targetDir.Length == 0)
            {
                MessageBox.Show(this, "Please choose a destination folder.", "RVL Setup", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }

            try
            {
                targetDir = Path.GetFullPath(targetDir);
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "Invalid destination folder: " + ex.Message, "RVL Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return;
            }

            int procExit;
            if (!Program.EnsureNoRunningProcesses(targetDir, false, _opts.KillRunning, this, out procExit))
            {
                ExitCode = procExit;
                return;
            }

            bool createStartMenu = _chkStartMenu.Checked;
            bool createDesktop = _chkDesktop.Checked;
            bool registerUninstall = _chkRegister.Checked;
            bool launchAfter = _chkLaunch.Checked;
            string startMenuDir = string.IsNullOrEmpty(_opts.StartMenuOverride) ? Program.GetDefaultStartMenuDir() : _opts.StartMenuOverride;
            string desktopDir = string.IsNullOrEmpty(_opts.DesktopOverride) ? Program.GetDefaultDesktopDir() : _opts.DesktopOverride;

            _isInstalling = true;
            _txtDir.Enabled = false;
            _btnBrowse.Enabled = false;
            _chkStartMenu.Enabled = false;
            _chkDesktop.Enabled = false;
            _chkRegister.Enabled = false;
            _chkLaunch.Enabled = false;
            _btnInstall.Enabled = false;
            _btnCancel.Enabled = false;

            Thread worker = new Thread(delegate()
            {
                Exception failure = null;
                try
                {
                    Program.PerformInstall(
                        _payloadDir,
                        targetDir,
                        startMenuDir,
                        desktopDir,
                        createStartMenu,
                        createDesktop,
                        registerUninstall,
                        launchAfter,
                        delegate(int pct, string msg)
                        {
                            BeginInvoke((MethodInvoker)delegate()
                            {
                                _progressBar.Value = Math.Max(0, Math.Min(100, pct));
                                _lblStatus.Text = msg;
                            });
                        }
                    );
                }
                catch (Exception ex)
                {
                    failure = ex;
                }

                BeginInvoke((MethodInvoker)delegate()
                {
                    _isInstalling = false;
                    if (failure != null)
                    {
                        ExitCode = 1;
                        _lblStatus.Text = "Installation failed.";
                        MessageBox.Show(
                            this,
                            "Installation failed:\r\n" + failure.Message,
                            "RVL Setup",
                            MessageBoxButtons.OK,
                            MessageBoxIcon.Error
                        );
                        _txtDir.Enabled = true;
                        _btnBrowse.Enabled = true;
                        _chkStartMenu.Enabled = true;
                        _chkDesktop.Enabled = true;
                        _chkRegister.Enabled = true;
                        _chkLaunch.Enabled = true;
                        _btnInstall.Enabled = true;
                        _btnCancel.Enabled = true;
                    }
                    else
                    {
                        ExitCode = 0;
                        if (!launchAfter)
                        {
                            MessageBox.Show(
                                this,
                                "RVL has been installed successfully to:\r\n" + targetDir,
                                "RVL Setup",
                                MessageBoxButtons.OK,
                                MessageBoxIcon.Information
                            );
                        }
                        Close();
                    }
                });
            });
            worker.IsBackground = true;
            worker.SetApartmentState(ApartmentState.STA);
            worker.Start();
        }
    }
}
