using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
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
        public string AppDataOverride;
        public bool AiArgProvided;
        public List<string> AiModelIds = new List<string>();
    }

    internal sealed class AiModelSpec
    {
        public readonly string Id;
        public readonly string Kind; // whisper | nllb
        public readonly string DisplayName;
        public readonly string RepoId;
        public readonly string SizeLabel;
        public readonly double SizeMB;
        public readonly string Sha256;
        public readonly string[] Files;
        public readonly bool DefaultChecked;

        public AiModelSpec(
            string id,
            string kind,
            string displayName,
            string repoId,
            string sizeLabel,
            double sizeMB,
            string sha256,
            string[] files,
            bool defaultChecked
        )
        {
            Id = id;
            Kind = kind;
            DisplayName = displayName;
            RepoId = repoId;
            SizeLabel = sizeLabel;
            SizeMB = sizeMB;
            Sha256 = sha256;
            Files = files;
            DefaultChecked = defaultChecked;
        }
    }

    internal sealed class AiInstallResult
    {
        public List<string> Installed = new List<string>();
        public List<string> Failed = new List<string>();
        public string AutoSelectedWhisper = string.Empty;
        public string ModelsDir = string.Empty;
        public bool ConfigUpdated;
    }

    internal static class Program
    {
        private const string AppName = "RVL";
        private const string AppVersion = "0.10.0";
        private const string AppPublisher = "RVL Contributors";
        private const string UninstallSubKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\RVL";
        private const string FullUninstallRegKey = @"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\RVL";
        private const string PayloadResourceName = "RVL.Payload.pak";
        private const string UninstallerResourceName = "RVL.Uninstaller.exe";
        private static readonly byte[] MagicBytes = Encoding.ASCII.GetBytes("RVLPAK1");

        // Exact verified catalog matching rvl/ai/model_manager.py
        internal static readonly AiModelSpec[] AiCatalog = new AiModelSpec[]
        {
            new AiModelSpec(
                "tiny", "whisper",
                "Whisper Tiny  (74.5 MB) — Fast live previews / low-RAM laptops",
                "Systran/faster-whisper-tiny", "74.5 MB", 74.5,
                "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1",
                new string[] { "config.json", "model.bin", "tokenizer.json", "vocabulary.txt" },
                false
            ),
            new AiModelSpec(
                "base", "whisper",
                "Whisper Base  (141 MB) — Balanced multilingual movies & anime",
                "Systran/faster-whisper-base", "141 MB", 141.0,
                "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9",
                new string[] { "config.json", "model.bin", "tokenizer.json", "vocabulary.txt" },
                false
            ),
            new AiModelSpec(
                "base.en", "whisper",
                "Whisper Base.en  (140.9 MB) — Fast English (Recommended starter)",
                "Systran/faster-whisper-base.en", "140.9 MB", 140.9,
                "2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef",
                new string[] { "config.json", "model.bin", "tokenizer.json", "vocabulary.txt" },
                true
            ),
            new AiModelSpec(
                "small", "whisper",
                "Whisper Small  (464 MB) — Clear multilingual punctuation & names",
                "Systran/faster-whisper-small", "464 MB", 464.0,
                "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
                new string[] { "config.json", "model.bin", "tokenizer.json", "vocabulary.txt" },
                false
            ),
            new AiModelSpec(
                "small.en", "whisper",
                "Whisper Small.en  (463.6 MB) — Best English CPU accuracy",
                "Systran/faster-whisper-small.en", "463.6 MB", 463.6,
                "62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a",
                new string[] { "config.json", "model.bin", "tokenizer.json", "vocabulary.txt" },
                false
            ),
            new AiModelSpec(
                "medium", "whisper",
                "Whisper Medium  (1.43 GB) — Heavy film scores & accents",
                "Systran/faster-whisper-medium", "1.43 GB", 1464.0,
                "9b45e1009dcc4ab601eff815b61d80e60ce3fd8c74c1a14f4a282258286b51ae",
                new string[] { "config.json", "model.bin", "tokenizer.json", "vocabulary.txt" },
                false
            ),
            new AiModelSpec(
                "large-v3-turbo", "whisper",
                "Whisper Large-v3 Turbo  (1.51 GB) — Highest accuracy/speed (99+ langs)",
                "mobiuslabsgmbh/faster-whisper-large-v3-turbo", "1.51 GB", 1546.0,
                "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da",
                new string[] { "config.json", "model.bin", "preprocessor_config.json", "tokenizer.json", "vocabulary.json" },
                false
            ),
            new AiModelSpec(
                "nllb-200-distilled-600M", "nllb",
                "NLLB-200 600M  (615 MB) — Offline dual-subtitle translation (14+ langs)",
                "JustFrederik/nllb-200-distilled-600M-ct2-int8", "615 MB", 615.0,
                "ed1beaf75134de7505315a5223162f56acff397eff6b50638a500d3936fe707b",
                new string[] { "config.json", "model.bin", "sentencepiece.bpe.model", "shared_vocabulary.txt", "tokenizer.json" },
                true
            )
        };

        private static readonly string[] WhisperPriority = new string[]
        {
            "large-v3-turbo", "medium", "small.en", "small", "base.en", "base", "tiny"
        };

        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        [STAThread]
        private static int Main(string[] args)
        {
            try { SetProcessDPIAware(); } catch { }
            try
            {
                // Ensure TLS 1.2+ for HuggingFace downloads on .NET 4.x
                ServicePointManager.SecurityProtocol |= (SecurityProtocolType)3072 | (SecurityProtocolType)768;
            }
            catch { }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            SetupOptions opts = ParseArgs(args);

            if (opts.Uninstall)
            {
                return RunUninstall(opts);
            }

            bool hasEmbeddedPayload = HasEmbeddedResource(PayloadResourceName);
            string exeDir = GetExecutableDirectory();
            string payloadDir = Path.Combine(exeDir, AppName);
            string payloadExe = Path.Combine(payloadDir, "RVL.exe");
            bool hasFolderPayload = Directory.Exists(payloadDir) && File.Exists(payloadExe);

            if (!hasEmbeddedPayload && !hasFolderPayload)
            {
                string msg =
                    "RVL installation files were not found inside RVL-Setup.exe or next to it (expected RVL\\RVL.exe).\r\n\r\n" +
                    "Please download the latest standalone RVL-Setup.exe from the RVL Releases page.";
                if (opts.Silent)
                {
                    Console.Error.WriteLine(msg);
                }
                else
                {
                    MessageBox.Show(
                        msg,
                        "RVL Setup - Missing Payload",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error
                    );
                }
                return 2;
            }

            string folderPayloadArg = hasEmbeddedPayload ? string.Empty : payloadDir;

            if (opts.Silent)
            {
                return RunSilentInstall(opts, folderPayloadArg);
            }

            using (WizardForm form = new WizardForm(opts, folderPayloadArg))
            {
                Application.Run(form);
                return form.ExitCode;
            }
        }

        internal static bool HasEmbeddedResource(string name)
        {
            string[] names = Assembly.GetExecutingAssembly().GetManifestResourceNames();
            for (int i = 0; i < names.Length; i++)
            {
                if (string.Equals(names[i], name, StringComparison.Ordinal))
                {
                    return true;
                }
            }
            return false;
        }

        internal static AiModelSpec FindAiModel(string id)
        {
            if (string.IsNullOrEmpty(id)) return null;
            for (int i = 0; i < AiCatalog.Length; i++)
            {
                if (string.Equals(AiCatalog[i].Id, id, StringComparison.OrdinalIgnoreCase))
                {
                    return AiCatalog[i];
                }
            }
            return null;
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

        internal static string ResolveDataDir(string installDir, string appDataOverride)
        {
            if (File.Exists(Path.Combine(installDir, "portable.txt")))
            {
                return Path.Combine(installDir, "data");
            }
            if (!string.IsNullOrEmpty(appDataOverride))
            {
                return Path.GetFullPath(appDataOverride);
            }
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), AppName);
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
                else if (upper.StartsWith("/APPDATA="))
                {
                    opts.AppDataOverride = CleanPathArg(raw.Substring(9));
                }
                else if (upper.StartsWith("/AI="))
                {
                    opts.AiArgProvided = true;
                    string listRaw = raw.Substring(4).Trim().Trim('"');
                    if (!string.IsNullOrEmpty(listRaw) &&
                        !string.Equals(listRaw, "none", StringComparison.OrdinalIgnoreCase) &&
                        !string.Equals(listRaw, "skip", StringComparison.OrdinalIgnoreCase))
                    {
                        string[] parts = listRaw.Split(new char[] { ',', ';' }, StringSplitOptions.RemoveEmptyEntries);
                        for (int j = 0; j < parts.Length; j++)
                        {
                            AiModelSpec spec = FindAiModel(parts[j].Trim());
                            if (spec != null && !opts.AiModelIds.Contains(spec.Id))
                            {
                                opts.AiModelIds.Add(spec.Id);
                            }
                        }
                    }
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

        private static void ExtractEmbeddedPayload(string installDir, Action<int, string> progressCallback, int startPct, int endPct)
        {
            string normRoot = NormalizeDirPrefix(installDir);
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
                    HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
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
                        string rel = ValidateAndNormalizeRelativePath(Encoding.UTF8.GetString(pathBytes));
                        if (!seen.Add(rel))
                        {
                            throw new InvalidDataException("Duplicate payload entry: " + rel);
                        }
                        long fileSize = br.ReadInt64();
                        if (fileSize < 0)
                        {
                            throw new InvalidDataException("Negative payload entry size for " + rel);
                        }

                        string dst = Path.GetFullPath(Path.Combine(installDir, rel));
                        if (!dst.StartsWith(normRoot, StringComparison.OrdinalIgnoreCase))
                        {
                            throw new InvalidDataException("Payload path escapes install folder: " + rel);
                        }
                        string dstParent = Path.GetDirectoryName(dst);
                        if (!string.IsNullOrEmpty(dstParent))
                        {
                            Directory.CreateDirectory(dstParent);
                        }
                        ClearReadOnly(dst);

                        long remaining = fileSize;
                        using (FileStream fsOut = new FileStream(dst, FileMode.Create, FileAccess.Write, FileShare.None))
                        {
                            while (remaining > 0)
                            {
                                int toRead = remaining > copyBuf.Length ? copyBuf.Length : (int)remaining;
                                int got = br.Read(copyBuf, 0, toRead);
                                if (got <= 0)
                                {
                                    throw new EndOfStreamException("Truncated payload data for " + rel);
                                }
                                fsOut.Write(copyBuf, 0, got);
                                remaining -= got;
                            }
                        }

                        if (progressCallback != null && (idx % 10 == 0 || idx == fileCount - 1))
                        {
                            int pct = startPct + (int)Math.Round(((idx + 1) * (double)(endPct - startPct)) / fileCount);
                            progressCallback(Math.Min(endPct, pct), "Extracting " + rel + "...");
                        }
                    }
                }
            }
        }

        private static void WriteUninstallerBinary(string uninstallerPath)
        {
            Assembly asm = Assembly.GetExecutingAssembly();
            using (Stream resStream = asm.GetManifestResourceStream(UninstallerResourceName))
            {
                if (resStream != null)
                {
                    ClearReadOnly(uninstallerPath);
                    using (FileStream fsOut = new FileStream(uninstallerPath, FileMode.Create, FileAccess.Write, FileShare.None))
                    {
                        byte[] buf = new byte[65536];
                        int got;
                        while ((got = resStream.Read(buf, 0, buf.Length)) > 0)
                        {
                            fsOut.Write(buf, 0, got);
                        }
                    }
                    return;
                }
            }
            CopyFileForce(Application.ExecutablePath, uninstallerPath);
        }

        private static string ComputeSha256Hex(string filePath)
        {
            using (FileStream fs = new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.Read))
            using (SHA256 sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(fs);
                StringBuilder sb = new StringBuilder(hash.Length * 2);
                for (int i = 0; i < hash.Length; i++)
                {
                    sb.Append(hash[i].ToString("x2", CultureInfo.InvariantCulture));
                }
                return sb.ToString();
            }
        }

        internal static AiInstallResult DownloadAndIntegrateAiModels(
            string installDir,
            string appDataOverride,
            List<string> modelIds,
            Action<int, string> progressCallback,
            int startPct,
            int endPct
        )
        {
            AiInstallResult result = new AiInstallResult();
            string dataDir = ResolveDataDir(installDir, appDataOverride);
            string modelsDir = Path.Combine(dataDir, "models");
            result.ModelsDir = modelsDir;
            Directory.CreateDirectory(modelsDir);

            List<AiModelSpec> specs = new List<AiModelSpec>();
            for (int i = 0; i < modelIds.Count; i++)
            {
                AiModelSpec s = FindAiModel(modelIds[i]);
                if (s != null) specs.Add(s);
            }
            if (specs.Count == 0)
            {
                return result;
            }

            double totalSpan = Math.Max(1, endPct - startPct);
            for (int mIdx = 0; mIdx < specs.Count; mIdx++)
            {
                AiModelSpec spec = specs[mIdx];
                double mBase = startPct + (mIdx * totalSpan) / specs.Count;
                double mSpan = totalSpan / specs.Count;
                string modelDir = Path.Combine(modelsDir, spec.Id);
                Directory.CreateDirectory(modelDir);

                bool modelOk = true;
                string failReason = string.Empty;

                for (int fIdx = 0; fIdx < spec.Files.Length; fIdx++)
                {
                    string fname = spec.Files[fIdx];
                    string dst = Path.Combine(modelDir, fname);
                    string tmp = dst + ".part";
                    string url = "https://huggingface.co/" + spec.RepoId + "/resolve/main/" + fname;

                    // Skip re-downloading already verified model.bin
                    if (string.Equals(fname, "model.bin", StringComparison.OrdinalIgnoreCase) && File.Exists(dst))
                    {
                        try
                        {
                            string existingHash = ComputeSha256Hex(dst);
                            if (string.Equals(existingHash, spec.Sha256, StringComparison.OrdinalIgnoreCase))
                            {
                                continue;
                            }
                        }
                        catch { }
                    }
                    else if (File.Exists(dst) && new FileInfo(dst).Length > 0 &&
                             !string.Equals(fname, "model.bin", StringComparison.OrdinalIgnoreCase))
                    {
                        continue;
                    }

                    try
                    {
                        if (progressCallback != null)
                        {
                            progressCallback(
                                (int)Math.Round(mBase + (fIdx * mSpan * 0.9) / spec.Files.Length),
                                "AI Pack [" + (mIdx + 1) + "/" + specs.Count + "] Downloading " + spec.Id + " / " + fname + "..."
                            );
                        }

                        HttpWebRequest req = (HttpWebRequest)WebRequest.Create(url);
                        req.UserAgent = "RVL-Setup/" + AppVersion;
                        req.AllowAutoRedirect = true;
                        req.Timeout = 45000;
                        req.ReadWriteTimeout = 60000;

                        using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                        using (Stream rStream = resp.GetResponseStream())
                        using (FileStream fsOut = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None))
                        {
                            long totalBytes = resp.ContentLength;
                            long done = 0;
                            byte[] buf = new byte[131072];
                            int lastReportedPct = -1;
                            int got;
                            while ((got = rStream.Read(buf, 0, buf.Length)) > 0)
                            {
                                fsOut.Write(buf, 0, got);
                                done += got;
                                if (progressCallback != null &&
                                    string.Equals(fname, "model.bin", StringComparison.OrdinalIgnoreCase) &&
                                    totalBytes > 0)
                                {
                                    double fileFrac = done / (double)totalBytes;
                                    int pct = (int)Math.Round(mBase + mSpan * (0.05 + 0.85 * fileFrac));
                                    if (pct != lastReportedPct)
                                    {
                                        lastReportedPct = pct;
                                        long doneMB = done / (1024 * 1024);
                                        long totalMB = Math.Max(1, totalBytes / (1024 * 1024));
                                        progressCallback(
                                            Math.Min(endPct, pct),
                                            "AI Pack [" + (mIdx + 1) + "/" + specs.Count + "] " + spec.Id + " (" + doneMB + " / " + totalMB + " MB)..."
                                        );
                                    }
                                }
                            }
                        }

                        if (File.Exists(dst))
                        {
                            ClearReadOnly(dst);
                            File.Delete(dst);
                        }
                        File.Move(tmp, dst);
                    }
                    catch (Exception ex)
                    {
                        try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
                        modelOk = false;
                        failReason = fname + ": " + ex.Message;
                        break;
                    }
                }

                if (modelOk)
                {
                    string modelBin = Path.Combine(modelDir, "model.bin");
                    if (progressCallback != null)
                    {
                        progressCallback(
                            (int)Math.Round(mBase + mSpan * 0.94),
                            "Verifying SHA-256 checksum for " + spec.Id + "..."
                        );
                    }
                    try
                    {
                        string actual = ComputeSha256Hex(modelBin);
                        if (!string.Equals(actual, spec.Sha256, StringComparison.OrdinalIgnoreCase))
                        {
                            try { File.Delete(modelBin); } catch { }
                            modelOk = false;
                            failReason = "SHA-256 verification failed";
                        }
                    }
                    catch (Exception ex)
                    {
                        modelOk = false;
                        failReason = "Checksum read error: " + ex.Message;
                    }
                }

                if (modelOk)
                {
                    result.Installed.Add(spec.Id);
                }
                else
                {
                    result.Failed.Add(spec.Id + " (" + failReason + ")");
                }
            }

            if (result.Installed.Count > 0)
            {
                string bestWhisper = string.Empty;
                for (int i = 0; i < WhisperPriority.Length; i++)
                {
                    if (result.Installed.Contains(WhisperPriority[i]))
                    {
                        bestWhisper = WhisperPriority[i];
                        break;
                    }
                }
                result.AutoSelectedWhisper = bestWhisper;
                try
                {
                    IntegrateAiIntoConfig(dataDir, bestWhisper, result.Installed.Contains("nllb-200-distilled-600M"));
                    result.ConfigUpdated = true;
                }
                catch { }
            }
            return result;
        }

        private static void IntegrateAiIntoConfig(string dataDir, string whisperModel, bool hasNllb)
        {
            Directory.CreateDirectory(dataDir);
            string cfgPath = Path.Combine(dataDir, "config.json");
            JavaScriptSerializer ser = new JavaScriptSerializer();
            ser.MaxJsonLength = int.MaxValue;

            Dictionary<string, object> root = null;
            if (File.Exists(cfgPath))
            {
                try
                {
                    string raw = File.ReadAllText(cfgPath, Encoding.UTF8);
                    root = ser.Deserialize<Dictionary<string, object>>(raw);
                }
                catch { }
            }
            if (root == null)
            {
                root = new Dictionary<string, object>();
            }

            Dictionary<string, object> ai = null;
            if (root.ContainsKey("ai") && root["ai"] is Dictionary<string, object>)
            {
                ai = (Dictionary<string, object>)root["ai"];
            }
            else
            {
                ai = new Dictionary<string, object>();
                root["ai"] = ai;
            }

            ai["enabled"] = true;
            if (!string.IsNullOrEmpty(whisperModel))
            {
                ai["whisper_model"] = whisperModel;
            }
            if (hasNllb)
            {
                ai["nllb_model"] = "nllb-200-distilled-600M";
            }

            string outJson = ser.Serialize(root);
            string tmpPath = cfgPath + ".tmp";
            File.WriteAllText(tmpPath, outJson, new UTF8Encoding(false));
            if (File.Exists(cfgPath))
            {
                ClearReadOnly(cfgPath);
                File.Delete(cfgPath);
            }
            File.Move(tmpPath, cfgPath);
        }

        private static int RunSilentInstall(SetupOptions opts, string folderPayloadDir)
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
                AiInstallResult aiRes;
                PerformInstall(
                    folderPayloadDir,
                    installDir,
                    startMenuDir,
                    desktopDir,
                    opts.AppDataOverride,
                    true,
                    true,
                    !opts.NoReg,
                    !opts.NoLaunch,
                    opts.AiModelIds,
                    null,
                    out aiRes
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
            string folderPayloadDir,
            string installDir,
            string startMenuRoot,
            string desktopRoot,
            string appDataOverride,
            bool createStartMenu,
            bool createDesktop,
            bool registerUninstall,
            bool launchAfter,
            List<string> aiModelIds,
            Action<int, string> progressCallback,
            out AiInstallResult aiResult
        )
        {
            aiResult = null;
            installDir = Path.GetFullPath(installDir);
            Directory.CreateDirectory(installDir);

            bool hasAi = aiModelIds != null && aiModelIds.Count > 0;
            int extractEnd = hasAi ? 50 : 85;

            if (string.IsNullOrEmpty(folderPayloadDir))
            {
                if (progressCallback != null) progressCallback(2, "Extracting embedded RVL payload...");
                ExtractEmbeddedPayload(installDir, progressCallback, 3, extractEnd);
            }
            else
            {
                string[] files = Directory.GetFiles(folderPayloadDir, "*", SearchOption.AllDirectories);
                string[] dirs = Directory.GetDirectories(folderPayloadDir, "*", SearchOption.AllDirectories);

                if (progressCallback != null) progressCallback(2, "Creating directories...");
                for (int i = 0; i < dirs.Length; i++)
                {
                    string rel = GetRelativePath(folderPayloadDir, dirs[i]);
                    Directory.CreateDirectory(Path.Combine(installDir, rel));
                }

                int total = Math.Max(1, files.Length);
                for (int i = 0; i < files.Length; i++)
                {
                    string src = files[i];
                    string rel = GetRelativePath(folderPayloadDir, src);
                    string dst = Path.Combine(installDir, rel);
                    string dstParent = Path.GetDirectoryName(dst);
                    if (!string.IsNullOrEmpty(dstParent))
                    {
                        Directory.CreateDirectory(dstParent);
                    }
                    CopyFileForce(src, dst);

                    if (progressCallback != null && (i % 10 == 0 || i == files.Length - 1))
                    {
                        int pct = 3 + (int)Math.Round(((i + 1) * (double)(extractEnd - 3)) / total);
                        progressCallback(Math.Min(extractEnd, pct), "Copying " + rel + "...");
                    }
                }
            }

            if (hasAi)
            {
                aiResult = DownloadAndIntegrateAiModels(
                    installDir,
                    appDataOverride,
                    aiModelIds,
                    progressCallback,
                    51,
                    87
                );
            }

            if (progressCallback != null) progressCallback(89, "Installing uninstaller...");
            string uninstallerPath = Path.Combine(installDir, "RVL-Uninstaller.exe");
            WriteUninstallerBinary(uninstallerPath);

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

        private static void ClearReadOnly(string path)
        {
            if (!File.Exists(path)) return;
            FileAttributes attrs = File.GetAttributes(path);
            if ((attrs & FileAttributes.ReadOnly) != 0)
            {
                File.SetAttributes(path, attrs & ~FileAttributes.ReadOnly);
            }
        }

        private static void CopyFileForce(string src, string dst)
        {
            ClearReadOnly(dst);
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
                    ClearReadOnly(files[i]);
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
                        ClearReadOnly(f);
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
        private readonly string _folderPayloadDir;
        private readonly TextBox _txtDir;
        private readonly Button _btnBrowse;
        private readonly CheckBox _chkStartMenu;
        private readonly CheckBox _chkDesktop;
        private readonly CheckBox _chkRegister;
        private readonly CheckBox _chkLaunch;
        private readonly RadioButton _rbAiSkip;
        private readonly RadioButton _rbAiDownload;
        private readonly CheckedListBox _chkAiModels;
        private readonly Label _lblAiTotal;
        private readonly ProgressBar _progressBar;
        private readonly Label _lblStatus;
        private readonly Button _btnInstall;
        private readonly Button _btnCancel;
        private bool _isInstalling;

        public int ExitCode { get; private set; }

        public WizardForm(SetupOptions opts, string folderPayloadDir)
        {
            _opts = opts;
            _folderPayloadDir = folderPayloadDir;
            ExitCode = 0;

            Text = "RVL Setup — v0.10.0";
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = true;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(560, 565);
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
            headerPanel.BackColor = Color.FromArgb(20, 24, 34);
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
            lblTitle.Font = new Font("Segoe UI", 13.5F, FontStyle.Bold);
            lblTitle.AutoSize = true;
            lblTitle.Location = new Point(78, 14);

            Label lblSub = new Label();
            lblSub.Text = "Version 0.10.0 (64-bit Windows • Standalone Installer)";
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
            lblDir.Location = new Point(20, 90);
            Controls.Add(lblDir);

            _txtDir = new TextBox();
            _txtDir.Location = new Point(20, 112);
            _txtDir.Size = new Size(428, 24);
            _txtDir.Text = string.IsNullOrEmpty(opts.DirOverride) ? Program.GetDefaultInstallDir() : opts.DirOverride;
            Controls.Add(_txtDir);

            _btnBrowse = new Button();
            _btnBrowse.Text = "Browse...";
            _btnBrowse.Location = new Point(456, 110);
            _btnBrowse.Size = new Size(84, 27);
            _btnBrowse.Click += OnBrowseClick;
            Controls.Add(_btnBrowse);

            _chkStartMenu = new CheckBox();
            _chkStartMenu.Text = "Create Start Menu shortcut";
            _chkStartMenu.Checked = true;
            _chkStartMenu.AutoSize = true;
            _chkStartMenu.Location = new Point(22, 148);
            Controls.Add(_chkStartMenu);

            _chkDesktop = new CheckBox();
            _chkDesktop.Text = "Create Desktop shortcut";
            _chkDesktop.Checked = true;
            _chkDesktop.AutoSize = true;
            _chkDesktop.Location = new Point(260, 148);
            Controls.Add(_chkDesktop);

            _chkRegister = new CheckBox();
            _chkRegister.Text = "Register Add/Remove Programs uninstaller";
            _chkRegister.Checked = !opts.NoReg;
            _chkRegister.AutoSize = true;
            _chkRegister.Location = new Point(22, 174);
            Controls.Add(_chkRegister);

            _chkLaunch = new CheckBox();
            _chkLaunch.Text = "Launch RVL after install";
            _chkLaunch.Checked = !opts.NoLaunch;
            _chkLaunch.AutoSize = true;
            _chkLaunch.Location = new Point(260, 174);
            Controls.Add(_chkLaunch);

            GroupBox grpAi = new GroupBox();
            grpAi.Text = "Optional Offline AI Subtitles & Translation Pack";
            grpAi.Location = new Point(20, 208);
            grpAi.Size = new Size(520, 248);

            _rbAiSkip = new RadioButton();
            _rbAiSkip.Text = "Skip / Ignore AI Pack (install RVL only — you can add models later)";
            _rbAiSkip.AutoSize = true;
            _rbAiSkip.Checked = true;
            _rbAiSkip.Location = new Point(14, 24);
            _rbAiSkip.CheckedChanged += OnAiModeChanged;
            grpAi.Controls.Add(_rbAiSkip);

            _rbAiDownload = new RadioButton();
            _rbAiDownload.Text = "Download selected AI pack(s) & auto-integrate into RVL (requires internet):";
            _rbAiDownload.AutoSize = true;
            _rbAiDownload.Checked = false;
            _rbAiDownload.Location = new Point(14, 48);
            _rbAiDownload.CheckedChanged += OnAiModeChanged;
            grpAi.Controls.Add(_rbAiDownload);

            _chkAiModels = new CheckedListBox();
            _chkAiModels.CheckOnClick = true;
            _chkAiModels.Location = new Point(18, 74);
            _chkAiModels.Size = new Size(484, 142);
            _chkAiModels.Font = new Font("Segoe UI", 8.8F, FontStyle.Regular);
            for (int i = 0; i < Program.AiCatalog.Length; i++)
            {
                AiModelSpec spec = Program.AiCatalog[i];
                int idx = _chkAiModels.Items.Add(spec.DisplayName);
                _chkAiModels.SetItemChecked(idx, spec.DefaultChecked);
            }
            _chkAiModels.ItemCheck += delegate(object s, ItemCheckEventArgs e)
            {
                BeginInvoke((MethodInvoker)UpdateAiTotalLabel);
            };
            _chkAiModels.Enabled = false;
            grpAi.Controls.Add(_chkAiModels);

            _lblAiTotal = new Label();
            _lblAiTotal.Location = new Point(18, 222);
            _lblAiTotal.Size = new Size(484, 18);
            _lblAiTotal.ForeColor = Color.FromArgb(70, 90, 120);
            _lblAiTotal.Font = new Font("Segoe UI", 8.5F, FontStyle.Regular);
            grpAi.Controls.Add(_lblAiTotal);

            Controls.Add(grpAi);
            UpdateAiTotalLabel();

            _lblStatus = new Label();
            _lblStatus.Text = "Ready to install.";
            _lblStatus.AutoSize = false;
            _lblStatus.Size = new Size(520, 20);
            _lblStatus.Location = new Point(20, 468);
            Controls.Add(_lblStatus);

            _progressBar = new ProgressBar();
            _progressBar.Location = new Point(20, 490);
            _progressBar.Size = new Size(520, 20);
            _progressBar.Minimum = 0;
            _progressBar.Maximum = 100;
            Controls.Add(_progressBar);

            _btnInstall = new Button();
            _btnInstall.Text = "Install";
            _btnInstall.Size = new Size(100, 32);
            _btnInstall.Location = new Point(336, 522);
            _btnInstall.Click += OnInstallClick;
            Controls.Add(_btnInstall);

            _btnCancel = new Button();
            _btnCancel.Text = "Cancel";
            _btnCancel.Size = new Size(96, 32);
            _btnCancel.Location = new Point(444, 522);
            _btnCancel.Click += OnCancelClick;
            Controls.Add(_btnCancel);

            AcceptButton = _btnInstall;
            CancelButton = _btnCancel;
        }

        private void OnAiModeChanged(object sender, EventArgs e)
        {
            _chkAiModels.Enabled = _rbAiDownload.Checked && !_isInstalling;
            UpdateAiTotalLabel();
        }

        private void UpdateAiTotalLabel()
        {
            if (!_rbAiDownload.Checked)
            {
                _lblAiTotal.Text = "AI runtime is already bundled. No model downloads will run during setup.";
                return;
            }
            double totalMB = 0.0;
            int count = 0;
            for (int i = 0; i < _chkAiModels.Items.Count && i < Program.AiCatalog.Length; i++)
            {
                if (_chkAiModels.GetItemChecked(i))
                {
                    totalMB += Program.AiCatalog[i].SizeMB;
                    count++;
                }
            }
            if (count == 0)
            {
                _lblAiTotal.Text = "No models selected — AI Pack will be skipped.";
            }
            else
            {
                string szText = totalMB >= 1024.0
                    ? string.Format(CultureInfo.InvariantCulture, "{0:0.00} GB", totalMB / 1024.0)
                    : string.Format(CultureInfo.InvariantCulture, "{0:0.0} MB", totalMB);
                _lblAiTotal.Text = string.Format(
                    CultureInfo.InvariantCulture,
                    "Selected: {0} model(s) (~{1}) — SHA-256 verified & auto-enabled in RVL.",
                    count, szText
                );
            }
        }

        private List<string> GetSelectedAiIds()
        {
            List<string> ids = new List<string>();
            if (!_rbAiDownload.Checked) return ids;
            for (int i = 0; i < _chkAiModels.Items.Count && i < Program.AiCatalog.Length; i++)
            {
                if (_chkAiModels.GetItemChecked(i))
                {
                    ids.Add(Program.AiCatalog[i].Id);
                }
            }
            return ids;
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
            List<string> selectedAi = GetSelectedAiIds();
            string startMenuDir = string.IsNullOrEmpty(_opts.StartMenuOverride) ? Program.GetDefaultStartMenuDir() : _opts.StartMenuOverride;
            string desktopDir = string.IsNullOrEmpty(_opts.DesktopOverride) ? Program.GetDefaultDesktopDir() : _opts.DesktopOverride;
            string appDataOverride = _opts.AppDataOverride;

            _isInstalling = true;
            SetControlsEnabled(false);

            Thread worker = new Thread(delegate()
            {
                Exception failure = null;
                AiInstallResult aiRes = null;
                try
                {
                    // Launch RVL only after showing any AI pack status dialog so the user reads warnings first
                    Program.PerformInstall(
                        _folderPayloadDir,
                        targetDir,
                        startMenuDir,
                        desktopDir,
                        appDataOverride,
                        createStartMenu,
                        createDesktop,
                        registerUninstall,
                        false,
                        selectedAi,
                        delegate(int pct, string msg)
                        {
                            BeginInvoke((MethodInvoker)delegate()
                            {
                                _progressBar.Value = Math.Max(0, Math.Min(100, pct));
                                _lblStatus.Text = msg;
                            });
                        },
                        out aiRes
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
                        SetControlsEnabled(true);
                    }
                    else
                    {
                        ExitCode = 0;
                        if (aiRes != null && (aiRes.Installed.Count > 0 || aiRes.Failed.Count > 0))
                        {
                            StringBuilder summary = new StringBuilder();
                            summary.AppendLine("RVL installed successfully to:");
                            summary.AppendLine(targetDir);
                            summary.AppendLine();
                            if (aiRes.Installed.Count > 0)
                            {
                                summary.AppendLine("AI Pack installed & auto-integrated (" + aiRes.ModelsDir + "):");
                                summary.AppendLine("  " + string.Join(", ", aiRes.Installed.ToArray()));
                                if (!string.IsNullOrEmpty(aiRes.AutoSelectedWhisper))
                                {
                                    summary.AppendLine("  Active Whisper model: " + aiRes.AutoSelectedWhisper);
                                }
                                summary.AppendLine();
                            }
                            if (aiRes.Failed.Count > 0)
                            {
                                summary.AppendLine("Some AI Pack downloads failed (you can retry in Preferences -> AI Pack):");
                                for (int i = 0; i < aiRes.Failed.Count; i++)
                                {
                                    summary.AppendLine("  - " + aiRes.Failed[i]);
                                }
                            }
                            MessageBox.Show(
                                this,
                                summary.ToString().TrimEnd(),
                                "RVL Setup Complete",
                                MessageBoxButtons.OK,
                                aiRes.Failed.Count > 0 ? MessageBoxIcon.Warning : MessageBoxIcon.Information
                            );
                        }
                        else if (!launchAfter)
                        {
                            MessageBox.Show(
                                this,
                                "RVL has been installed successfully to:\r\n" + targetDir,
                                "RVL Setup",
                                MessageBoxButtons.OK,
                                MessageBoxIcon.Information
                            );
                        }

                        if (launchAfter)
                        {
                            string installedExe = Path.Combine(targetDir, "RVL.exe");
                            if (File.Exists(installedExe))
                            {
                                try
                                {
                                    ProcessStartInfo psi = new ProcessStartInfo();
                                    psi.FileName = installedExe;
                                    psi.WorkingDirectory = targetDir;
                                    psi.UseShellExecute = true;
                                    Process.Start(psi);
                                }
                                catch { }
                            }
                        }
                        Close();
                    }
                });
            });
            worker.IsBackground = true;
            worker.SetApartmentState(ApartmentState.STA);
            worker.Start();
        }

        private void SetControlsEnabled(bool enabled)
        {
            _txtDir.Enabled = enabled;
            _btnBrowse.Enabled = enabled;
            _chkStartMenu.Enabled = enabled;
            _chkDesktop.Enabled = enabled;
            _chkRegister.Enabled = enabled;
            _chkLaunch.Enabled = enabled;
            _rbAiSkip.Enabled = enabled;
            _rbAiDownload.Enabled = enabled;
            _chkAiModels.Enabled = enabled && _rbAiDownload.Checked;
            _btnInstall.Enabled = enabled;
            _btnCancel.Enabled = enabled;
        }
    }
}
