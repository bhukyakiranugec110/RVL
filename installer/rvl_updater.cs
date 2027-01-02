using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

namespace RvlUpdater
{
    internal sealed class UpdaterOptions
    {
        public bool Silent;
        public bool KillRunning;
        public bool NoLaunch;
        public bool NoReg;
        public string DirOverride;
    }

    internal static class Program
    {
        internal const string AppName = "RVL";
        internal const string TargetVersion = "0.10.0";
        internal const string PayloadResourceName = "RVL.Payload.pak";
        private const string UninstallSubKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\RVL";
        private static readonly byte[] MagicBytes = Encoding.ASCII.GetBytes("RVLPAK1");

        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        [STAThread]
        private static int Main(string[] args)
        {
            try { SetProcessDPIAware(); } catch { }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            UpdaterOptions opts = ParseArgs(args);
            string targetDir = ResolveTargetDirectory(opts.DirOverride);

            if (opts.Silent)
            {
                return RunSilentUpdate(opts, targetDir);
            }

            using (UpdaterForm form = new UpdaterForm(opts, targetDir))
            {
                Application.Run(form);
                return form.ExitCode;
            }
        }

        internal static string GetDefaultInstallDir()
        {
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return Path.Combine(Path.Combine(localAppData, "Programs"), AppName);
        }

        internal static bool HasExistingInstall(string dirPath)
        {
            if (string.IsNullOrEmpty(dirPath) || !Directory.Exists(dirPath))
            {
                return false;
            }
            return File.Exists(Path.Combine(dirPath, "RVL.exe")) ||
                   File.Exists(Path.Combine(dirPath, "install-manifest.json"));
        }

        internal static string ResolveTargetDirectory(string dirOverride)
        {
            if (!string.IsNullOrEmpty(dirOverride))
            {
                return Path.GetFullPath(dirOverride);
            }

            try
            {
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(UninstallSubKey, false))
                {
                    if (key != null)
                    {
                        object val = key.GetValue("InstallLocation");
                        if (val != null)
                        {
                            string regDir = CleanPathArg(val.ToString());
                            if (!string.IsNullOrEmpty(regDir) && HasExistingInstall(regDir))
                            {
                                return regDir;
                            }
                        }
                    }
                }
            }
            catch
            {
                // Ignore registry read failure and fall back to default path
            }

            return Path.GetFullPath(GetDefaultInstallDir());
        }

        private static UpdaterOptions ParseArgs(string[] args)
        {
            UpdaterOptions opts = new UpdaterOptions();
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
                else if (upper == "/KILL_RUNNING")
                {
                    opts.KillRunning = true;
                }
                else if (upper == "/NO_LAUNCH")
                {
                    opts.NoLaunch = true;
                }
                else if (upper == "/NO_REG")
                {
                    opts.NoReg = true;
                }
                else if (upper.StartsWith("/DIR="))
                {
                    opts.DirOverride = CleanPathArg(raw.Substring(5));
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
            else if (!killRunning)
            {
                DialogResult res = MessageBox.Show(
                    owner,
                    "The following processes are currently running from the target folder:\r\n\r\n" +
                    sb.ToString() +
                    "\r\nClose them automatically and continue updating?",
                    "RVL Updater - Running Processes Detected",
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
                    if (p.HasExited)
                    {
                        continue;
                    }
                    string pname = p.ProcessName ?? string.Empty;
                    if (pname.Equals("RVL", StringComparison.OrdinalIgnoreCase))
                    {
                        try
                        {
                            if (p.CloseMainWindow())
                            {
                                p.WaitForExit(2000);
                            }
                        }
                        catch { }
                    }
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
                    MessageBox.Show(owner, err, "RVL Updater", MessageBoxButtons.OK, MessageBoxIcon.Error);
                }
                exitCode = 3;
                return false;
            }
            return true;
        }

        private static int RunSilentUpdate(UpdaterOptions opts, string targetDir)
        {
            if (!HasExistingInstall(targetDir))
            {
                Console.Error.WriteLine(
                    "Existing RVL installation was not found in '" + targetDir +
                    "' (expected RVL.exe or install-manifest.json)."
                );
                return 2;
            }

            int procExit;
            if (!EnsureNoRunningProcesses(targetDir, true, opts.KillRunning, null, out procExit))
            {
                return procExit;
            }

            try
            {
                PerformUpdate(targetDir, !opts.NoReg, !opts.NoLaunch, null);
                return 0;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("Update failed: " + ex.Message);
                return 1;
            }
        }

        private static string ValidateAndNormalizeRelativePath(string relPath)
        {
            if (string.IsNullOrWhiteSpace(relPath))
            {
                throw new InvalidDataException("Payload contains an empty relative path.");
            }
            string normalized = relPath.Replace('/', '\\').Trim();
            if (Path.IsPathRooted(normalized) || normalized.StartsWith("\\") || normalized.Contains(":"))
            {
                throw new InvalidDataException("Payload contains a rooted path: " + relPath);
            }

            char[] invalidChars = Path.GetInvalidPathChars();
            if (normalized.IndexOfAny(invalidChars) >= 0)
            {
                throw new InvalidDataException("Payload contains invalid path characters: " + relPath);
            }

            string[] parts = normalized.Split('\\');
            for (int i = 0; i < parts.Length; i++)
            {
                string part = parts[i];
                if (part.Length == 0 || part == "." || part == "..")
                {
                    throw new InvalidDataException("Payload contains unsafe path segment: " + relPath);
                }
            }
            return string.Join("\\", parts);
        }

        private static bool IsPreservedRelativePath(string relPath, string stagingFolderName)
        {
            if (string.IsNullOrEmpty(relPath))
            {
                return true;
            }
            if (relPath.Equals(stagingFolderName, StringComparison.OrdinalIgnoreCase) ||
                relPath.StartsWith(stagingFolderName + "\\", StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
            if (relPath.Equals("data", StringComparison.OrdinalIgnoreCase) ||
                relPath.StartsWith("data\\", StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
            if (relPath.Equals("portable.txt", StringComparison.OrdinalIgnoreCase) ||
                relPath.Equals("RVL-Uninstaller.exe", StringComparison.OrdinalIgnoreCase) ||
                relPath.Equals("install-manifest.json", StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
            return false;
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

        private static void ClearReadOnly(string path)
        {
            if (!File.Exists(path)) return;
            FileAttributes attrs = File.GetAttributes(path);
            if ((attrs & FileAttributes.ReadOnly) != 0)
            {
                File.SetAttributes(path, attrs & ~FileAttributes.ReadOnly);
            }
        }

        private static void ClearReadOnlyRecursive(string dir)
        {
            if (!Directory.Exists(dir)) return;
            try
            {
                string[] files = Directory.GetFiles(dir, "*", SearchOption.AllDirectories);
                for (int i = 0; i < files.Length; i++)
                {
                    try { ClearReadOnly(files[i]); } catch { }
                }
            }
            catch { }
        }

        private static void SafeDeleteDirectory(string dir)
        {
            if (string.IsNullOrEmpty(dir) || !Directory.Exists(dir)) return;
            ClearReadOnlyRecursive(dir);
            try { Directory.Delete(dir, true); } catch { }
        }

        private static void ReadExactly(Stream s, byte[] buffer, int count)
        {
            int offset = 0;
            while (offset < count)
            {
                int read = s.Read(buffer, offset, count - offset);
                if (read <= 0)
                {
                    throw new EndOfStreamException("Unexpected end of compressed payload stream.");
                }
                offset += read;
            }
        }

        internal static void PerformUpdate(
            string targetDir,
            bool updateRegistry,
            bool launchAfter,
            Action<int, string> progressCallback
        )
        {
            targetDir = Path.GetFullPath(targetDir);
            if (!HasExistingInstall(targetDir))
            {
                throw new InvalidOperationException("Target directory does not contain an existing RVL installation.");
            }

            string stagingFolderName = "._update_staging_" + Process.GetCurrentProcess().Id;
            string stagingDir = Path.Combine(targetDir, stagingFolderName);
            string stagingPrefix = NormalizeDirPrefix(stagingDir);

            SafeDeleteDirectory(stagingDir);
            Directory.CreateDirectory(stagingDir);

            List<string> stagedRelativeFiles = new List<string>();
            HashSet<string> stagedRelSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            try
            {
                if (progressCallback != null) progressCallback(5, "Reading embedded update payload...");

                Assembly asm = Assembly.GetExecutingAssembly();
                using (Stream resStream = asm.GetManifestResourceStream(PayloadResourceName))
                {
                    if (resStream == null)
                    {
                        throw new InvalidOperationException("Embedded payload resource '" + PayloadResourceName + "' is missing.");
                    }

                    using (GZipStream gz = new GZipStream(resStream, CompressionMode.Decompress))
                    using (BinaryReader br = new BinaryReader(gz, Encoding.UTF8, false))
                    {
                        byte[] magic = br.ReadBytes(MagicBytes.Length);
                        if (magic.Length != MagicBytes.Length)
                        {
                            throw new InvalidDataException("Invalid payload header.");
                        }
                        for (int i = 0; i < MagicBytes.Length; i++)
                        {
                            if (magic[i] != MagicBytes[i])
                            {
                                throw new InvalidDataException("Unrecognized payload magic header.");
                            }
                        }

                        uint fileCount = br.ReadUInt32();
                        if (fileCount == 0 || fileCount > 500000)
                        {
                            throw new InvalidDataException("Invalid payload file count: " + fileCount);
                        }

                        byte[] copyBuf = new byte[65536];
                        for (uint idx = 0; idx < fileCount; idx++)
                        {
                            int pathLen = br.ReadInt32();
                            if (pathLen <= 0 || pathLen > 4096)
                            {
                                throw new InvalidDataException("Invalid payload relative path length.");
                            }
                            byte[] pathBytes = br.ReadBytes(pathLen);
                            if (pathBytes.Length != pathLen)
                            {
                                throw new EndOfStreamException("Truncated payload relative path.");
                            }
                            string rawRel = Encoding.UTF8.GetString(pathBytes);
                            string rel = ValidateAndNormalizeRelativePath(rawRel);

                            if (!stagedRelSet.Add(rel))
                            {
                                throw new InvalidDataException("Duplicate payload entry: " + rel);
                            }

                            long fileSize = br.ReadInt64();
                            if (fileSize < 0)
                            {
                                throw new InvalidDataException("Negative payload entry size for " + rel);
                            }

                            string stagedFile = Path.GetFullPath(Path.Combine(stagingDir, rel));
                            if (!stagedFile.StartsWith(stagingPrefix, StringComparison.OrdinalIgnoreCase))
                            {
                                throw new InvalidDataException("Path traversal blocked for " + rel);
                            }

                            string parent = Path.GetDirectoryName(stagedFile);
                            if (!string.IsNullOrEmpty(parent))
                            {
                                Directory.CreateDirectory(parent);
                            }

                            long remaining = fileSize;
                            using (FileStream fs = new FileStream(stagedFile, FileMode.Create, FileAccess.Write, FileShare.None))
                            {
                                while (remaining > 0)
                                {
                                    int chunk = (int)Math.Min((long)copyBuf.Length, remaining);
                                    ReadExactly(gz, copyBuf, chunk);
                                    fs.Write(copyBuf, 0, chunk);
                                    remaining -= chunk;
                                }
                            }

                            FileInfo fi = new FileInfo(stagedFile);
                            if (!fi.Exists || fi.Length != fileSize)
                            {
                                throw new IOException("Staged file size verification failed for " + rel);
                            }

                            stagedRelativeFiles.Add(rel);
                            if (progressCallback != null && (idx % 12 == 0 || idx == fileCount - 1))
                            {
                                int pct = 8 + (int)Math.Round(((idx + 1) * 52.0) / fileCount);
                                progressCallback(Math.Min(60, pct), "Staging " + rel + "...");
                            }
                        }

                        if (gz.ReadByte() != -1)
                        {
                            throw new InvalidDataException("Unexpected trailing data in compressed payload.");
                        }
                        if (stagedRelativeFiles.Count != (int)fileCount)
                        {
                            throw new InvalidDataException("Verified staged file count mismatch.");
                        }
                    }
                }

                // Staging and verification succeeded completely; now clean stale payload safely.
                if (progressCallback != null) progressCallback(65, "Cleaning obsolete files...");
                string[] existingFiles = Directory.GetFiles(targetDir, "*", SearchOption.AllDirectories);
                for (int i = 0; i < existingFiles.Length; i++)
                {
                    string existingFull = existingFiles[i];
                    string rel = GetRelativePath(targetDir, existingFull);
                    if (IsPreservedRelativePath(rel, stagingFolderName))
                    {
                        continue;
                    }
                    if (!stagedRelSet.Contains(rel))
                    {
                        ClearReadOnly(existingFull);
                        File.Delete(existingFull);
                    }
                }

                string[] existingDirs = Directory.GetDirectories(targetDir, "*", SearchOption.AllDirectories);
                Array.Sort(existingDirs, delegate(string a, string b)
                {
                    return b.Length.CompareTo(a.Length);
                });
                for (int i = 0; i < existingDirs.Length; i++)
                {
                    string dirFull = existingDirs[i];
                    string rel = GetRelativePath(targetDir, dirFull);
                    if (IsPreservedRelativePath(rel, stagingFolderName))
                    {
                        continue;
                    }
                    try
                    {
                        if (Directory.Exists(dirFull) && Directory.GetFileSystemEntries(dirFull).Length == 0)
                        {
                            Directory.Delete(dirFull, false);
                        }
                    }
                    catch { }
                }

                // Commit verified staged files into targetDir
                int totalStaged = Math.Max(1, stagedRelativeFiles.Count);
                for (int i = 0; i < stagedRelativeFiles.Count; i++)
                {
                    string rel = stagedRelativeFiles[i];
                    string src = Path.Combine(stagingDir, rel);
                    string dst = Path.Combine(targetDir, rel);
                    string dstParent = Path.GetDirectoryName(dst);
                    if (!string.IsNullOrEmpty(dstParent))
                    {
                        Directory.CreateDirectory(dstParent);
                    }
                    if (File.Exists(dst))
                    {
                        ClearReadOnly(dst);
                        File.Delete(dst);
                    }
                    File.Move(src, dst);

                    if (progressCallback != null && (i % 12 == 0 || i == stagedRelativeFiles.Count - 1))
                    {
                        int pct = 68 + (int)Math.Round(((i + 1) * 26.0) / totalStaged);
                        progressCallback(Math.Min(94, pct), "Applying " + rel + "...");
                    }
                }

                if (progressCallback != null) progressCallback(96, "Updating installation metadata...");
                UpdateInstallManifest(targetDir);

                if (updateRegistry)
                {
                    UpdateUninstallRegistry(targetDir);
                }

                if (progressCallback != null) progressCallback(100, "Update to v" + TargetVersion + " complete.");
            }
            finally
            {
                SafeDeleteDirectory(stagingDir);
            }

            string installedExe = Path.Combine(targetDir, "RVL.exe");
            if (launchAfter && File.Exists(installedExe))
            {
                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = installedExe;
                psi.WorkingDirectory = targetDir;
                psi.UseShellExecute = true;
                Process.Start(psi);
            }
        }

        private static void UpdateInstallManifest(string targetDir)
        {
            string manifestPath = Path.Combine(targetDir, "install-manifest.json");
            JavaScriptSerializer ser = new JavaScriptSerializer();
            Dictionary<string, object> manifest = null;

            if (File.Exists(manifestPath))
            {
                try
                {
                    string raw = File.ReadAllText(manifestPath, Encoding.UTF8);
                    manifest = ser.Deserialize<Dictionary<string, object>>(raw);
                }
                catch
                {
                    manifest = null;
                }
            }

            if (manifest == null)
            {
                manifest = new Dictionary<string, object>();
            }
            if (!manifest.ContainsKey("app_name") || manifest["app_name"] == null)
            {
                manifest["app_name"] = AppName;
            }
            manifest["app_version"] = TargetVersion;
            if (!manifest.ContainsKey("install_dir") || manifest["install_dir"] == null)
            {
                manifest["install_dir"] = targetDir;
            }

            string updatedJson = ser.Serialize(manifest);
            File.WriteAllText(manifestPath, updatedJson, new UTF8Encoding(false));
        }

        private static void UpdateUninstallRegistry(string targetDir)
        {
            try
            {
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(UninstallSubKey, true))
                {
                    if (key != null)
                    {
                        key.SetValue("DisplayVersion", TargetVersion, RegistryValueKind.String);
                        object loc = key.GetValue("InstallLocation");
                        if (loc == null || string.IsNullOrWhiteSpace(loc.ToString()))
                        {
                            key.SetValue("InstallLocation", targetDir, RegistryValueKind.String);
                        }
                    }
                }
            }
            catch
            {
                // Non-fatal if registry is restricted
            }
        }
    }

    internal sealed class UpdaterForm : Form
    {
        private readonly UpdaterOptions _opts;
        private readonly TextBox _txtDir;
        private readonly Button _btnBrowse;
        private readonly CheckBox _chkLaunch;
        private readonly Label _lblRunningWarn;
        private readonly Label _lblStatus;
        private readonly ProgressBar _progressBar;
        private readonly Button _btnUpdate;
        private readonly Button _btnCancel;
        private bool _isUpdating;

        public int ExitCode { get; private set; }

        public UpdaterForm(UpdaterOptions opts, string initialTargetDir)
        {
            _opts = opts;
            ExitCode = 0;

            Text = "RVL Updater — v" + Program.TargetVersion;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = true;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(520, 310);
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
            lblTitle.Text = "Update RVL Media Player";
            lblTitle.ForeColor = Color.White;
            lblTitle.Font = new Font("Segoe UI", 13F, FontStyle.Bold);
            lblTitle.AutoSize = true;
            lblTitle.Location = new Point(78, 14);

            Label lblSub = new Label();
            lblSub.Text = "In-Place Update to Version " + Program.TargetVersion + " (64-bit Windows)";
            lblSub.ForeColor = Color.FromArgb(190, 200, 215);
            lblSub.Font = new Font("Segoe UI", 9F, FontStyle.Regular);
            lblSub.AutoSize = true;
            lblSub.Location = new Point(80, 42);

            headerPanel.Controls.Add(picIcon);
            headerPanel.Controls.Add(lblTitle);
            headerPanel.Controls.Add(lblSub);
            Controls.Add(headerPanel);

            Label lblDir = new Label();
            lblDir.Text = "Existing RVL Installation Folder:";
            lblDir.AutoSize = true;
            lblDir.Location = new Point(20, 92);
            Controls.Add(lblDir);

            _txtDir = new TextBox();
            _txtDir.Location = new Point(20, 114);
            _txtDir.Size = new Size(388, 24);
            _txtDir.Text = initialTargetDir;
            _txtDir.TextChanged += delegate { RefreshRunningWarning(); };
            Controls.Add(_txtDir);

            _btnBrowse = new Button();
            _btnBrowse.Text = "Browse...";
            _btnBrowse.Location = new Point(416, 112);
            _btnBrowse.Size = new Size(84, 27);
            _btnBrowse.Click += OnBrowseClick;
            Controls.Add(_btnBrowse);

            _lblRunningWarn = new Label();
            _lblRunningWarn.AutoSize = false;
            _lblRunningWarn.Size = new Size(480, 22);
            _lblRunningWarn.Location = new Point(20, 144);
            _lblRunningWarn.ForeColor = Color.FromArgb(180, 90, 0);
            Controls.Add(_lblRunningWarn);

            _chkLaunch = new CheckBox();
            _chkLaunch.Text = "Launch RVL after update completes";
            _chkLaunch.Checked = !opts.NoLaunch;
            _chkLaunch.AutoSize = true;
            _chkLaunch.Location = new Point(22, 172);
            Controls.Add(_chkLaunch);

            _lblStatus = new Label();
            _lblStatus.Text = "Ready to update RVL in-place (preserves your config, library, and data).";
            _lblStatus.AutoSize = false;
            _lblStatus.Size = new Size(480, 20);
            _lblStatus.Location = new Point(20, 208);
            Controls.Add(_lblStatus);

            _progressBar = new ProgressBar();
            _progressBar.Location = new Point(20, 232);
            _progressBar.Size = new Size(480, 18);
            _progressBar.Minimum = 0;
            _progressBar.Maximum = 100;
            Controls.Add(_progressBar);

            _btnUpdate = new Button();
            _btnUpdate.Text = "Update";
            _btnUpdate.Size = new Size(96, 30);
            _btnUpdate.Location = new Point(300, 264);
            _btnUpdate.Click += OnUpdateClick;
            Controls.Add(_btnUpdate);

            _btnCancel = new Button();
            _btnCancel.Text = "Cancel";
            _btnCancel.Size = new Size(96, 30);
            _btnCancel.Location = new Point(404, 264);
            _btnCancel.Click += OnCancelClick;
            Controls.Add(_btnCancel);

            AcceptButton = _btnUpdate;
            CancelButton = _btnCancel;

            RefreshRunningWarning();
        }

        private void RefreshRunningWarning()
        {
            string dir = (_txtDir.Text ?? string.Empty).Trim();
            if (!Program.HasExistingInstall(dir))
            {
                _lblRunningWarn.Text = "Note: Select a folder containing an existing RVL.exe installation.";
                _lblRunningWarn.ForeColor = Color.FromArgb(170, 40, 40);
                return;
            }

            List<Process> running = Program.FindRunningProcessesInDir(dir);
            int count = running.Count;
            Program.DisposeProcessList(running);
            if (count > 0)
            {
                _lblRunningWarn.Text = "Warning: " + count + " running RVL/FFmpeg process(es) detected and will be closed.";
                _lblRunningWarn.ForeColor = Color.FromArgb(180, 90, 0);
            }
            else
            {
                _lblRunningWarn.Text = "Existing RVL installation detected. Ready to update to v" + Program.TargetVersion + ".";
                _lblRunningWarn.ForeColor = Color.FromArgb(30, 110, 60);
            }
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (_isUpdating)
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
                dlg.Description = "Select existing RVL installation folder";
                dlg.SelectedPath = _txtDir.Text;
                if (dlg.ShowDialog(this) == DialogResult.OK && !string.IsNullOrEmpty(dlg.SelectedPath))
                {
                    _txtDir.Text = dlg.SelectedPath.Trim();
                }
            }
        }

        private void OnCancelClick(object sender, EventArgs e)
        {
            if (!_isUpdating)
            {
                ExitCode = 1;
                Close();
            }
        }

        private void OnUpdateClick(object sender, EventArgs e)
        {
            if (_isUpdating) return;

            string targetDir = (_txtDir.Text ?? string.Empty).Trim();
            if (targetDir.Length == 0)
            {
                MessageBox.Show(this, "Please select an existing RVL installation folder.", "RVL Updater", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }

            try
            {
                targetDir = Path.GetFullPath(targetDir);
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "Invalid folder path: " + ex.Message, "RVL Updater", MessageBoxButtons.OK, MessageBoxIcon.Error);
                ExitCode = 2;
                return;
            }

            if (!Program.HasExistingInstall(targetDir))
            {
                ExitCode = 2;
                MessageBox.Show(
                    this,
                    "No existing RVL installation was found at:\r\n" + targetDir +
                    "\r\n\r\nExpected RVL.exe or install-manifest.json.",
                    "RVL Updater - Installation Not Found",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return;
            }

            DialogResult confirm = MessageBox.Show(
                this,
                "Update RVL at:\r\n" + targetDir + "\r\nto Version " + Program.TargetVersion + "?",
                "Confirm RVL Update",
                MessageBoxButtons.YesNo,
                MessageBoxIcon.Question
            );
            if (confirm != DialogResult.Yes)
            {
                return;
            }

            int procExit;
            if (!Program.EnsureNoRunningProcesses(targetDir, false, _opts.KillRunning, this, out procExit))
            {
                ExitCode = procExit;
                RefreshRunningWarning();
                return;
            }

            bool launchAfter = _chkLaunch.Checked;
            bool updateRegistry = !_opts.NoReg;

            _isUpdating = true;
            _txtDir.Enabled = false;
            _btnBrowse.Enabled = false;
            _chkLaunch.Enabled = false;
            _btnUpdate.Enabled = false;
            _btnCancel.Enabled = false;

            Thread worker = new Thread(delegate()
            {
                Exception failure = null;
                try
                {
                    Program.PerformUpdate(
                        targetDir,
                        updateRegistry,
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
                    _isUpdating = false;
                    if (failure != null)
                    {
                        ExitCode = 1;
                        _lblStatus.Text = "Update failed.";
                        MessageBox.Show(
                            this,
                            "Update failed (no existing files were corrupted):\r\n" + failure.Message,
                            "RVL Updater",
                            MessageBoxButtons.OK,
                            MessageBoxIcon.Error
                        );
                        _txtDir.Enabled = true;
                        _btnBrowse.Enabled = true;
                        _chkLaunch.Enabled = true;
                        _btnUpdate.Enabled = true;
                        _btnCancel.Enabled = true;
                        RefreshRunningWarning();
                    }
                    else
                    {
                        ExitCode = 0;
                        if (!launchAfter)
                        {
                            MessageBox.Show(
                                this,
                                "RVL has been updated to v" + Program.TargetVersion + " at:\r\n" + targetDir,
                                "RVL Updater",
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
