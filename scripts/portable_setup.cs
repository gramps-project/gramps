// GPL-2.0-or-later. Copyright (C) 2026 Gramps developers.
// Setup for the Gramps portable desktop package.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class GrampsSetup {
    private const string Product = "Gramps";
    // Preserve installation identity so updates replace the existing registration.
    private const string RegistryProduct = "Trace My Family Tree";
    private const string LegacyAppExeName = "TraceMyFamilyTree.exe";
    private const string AppExeName = "Gramps.exe";
    private const string UninstallExeName = "Gramps-Uninstall.exe";
    private const string PayloadResource = "Gramps.Payload.zip";
    private static readonly string[] ManagedDirectories = { "app", "runtime", "share", "docs" };
    private static readonly string[] ManagedFiles = {
        AppExeName, UninstallExeName, LegacyAppExeName, "TraceMyFamilyTree-Uninstall.exe", "launch.py", "launcher.cs", "build-info.json",
        "setup-info.json", "AUTHORS", "COPYING", "README.md", "NEWS",
        "runtime-licence.txt", "SETUP-README.txt"
    };
    private static string _tempRoot;
    private static string _payloadZip;
    private static string _logPath;

    private delegate void ProgressHandler(string message, int percent);

    private sealed class Options {
        public string Mode = "";
        public string Target = "";
        public bool Quiet;
        public bool Help;
        public bool DesktopShortcut = true;
        public bool StartMenuShortcut = true;
        public bool NoShortcuts;
        public bool NoRegistry;
        public bool LaunchAfter;
    }

    private sealed class PayloadInfo {
        public string ProductName = Product;
        public string Version = "";
        public string PackageName = "";
        public string CreatedAt = "";
    }

    [STAThread]
    private static int Main(string[] args) {
        Options options;
        try {
            options = Parse(args);
        } catch (Exception error) {
            ShowError(error.Message, false);
            return 2;
        }
        _logPath = Path.Combine(Path.GetTempPath(), "Gramps-Setup.log");
        try {
            if (options.Help) {
                MessageBox.Show(UsageText(), Product + " Setup", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return 0;
            }
            PayloadInfo info = ReadPayloadInfo();
            if (options.Quiet) {
                if (String.IsNullOrWhiteSpace(options.Mode) || String.IsNullOrWhiteSpace(options.Target)) {
                    throw new ArgumentException("Quiet setup requires --mode separate|update and --target <folder>.");
                }
                string result = Install(options, info, null);
                Log(result);
                return 0;
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using (SetupForm form = new SetupForm(options, info)) {
                Application.Run(form);
                return form.ExitCode;
            }
        } catch (Exception error) {
            Log(error.ToString());
            ShowError(error.Message, options.Quiet);
            return 1;
        } finally {
            CleanupTemp();
        }
    }

    private static string UsageText() {
        return "Gramps-Setup.exe [--quiet] --mode separate|update --target <folder>\r\n" +
               "Optional: --no-shortcuts --no-registry --launch\r\n\r\n" +
               "Separate installs into a new folder with a new empty profile. " +
               "Update replaces programme files in an existing folder and keeps its profile, trees and settings.";
    }

    private static Options Parse(string[] args) {
        Options options = new Options();
        for (int i = 0; i < args.Length; i++) {
            string arg = args[i];
            string lower = arg.ToLowerInvariant();
            if (lower == "--help" || lower == "/?" || lower == "-h") options.Help = true;
            else if (lower == "--quiet" || lower == "/s") options.Quiet = true;
            else if (lower == "--no-shortcuts") options.NoShortcuts = true;
            else if (lower == "--no-registry") options.NoRegistry = true;
            else if (lower == "--launch") options.LaunchAfter = true;
            else if (lower == "--no-launch") options.LaunchAfter = false;
            else if (lower == "--mode" && i + 1 < args.Length) options.Mode = args[++i].ToLowerInvariant();
            else if (lower.StartsWith("--mode=")) options.Mode = arg.Substring(7).ToLowerInvariant();
            else if (lower == "--target" && i + 1 < args.Length) options.Target = args[++i];
            else if (lower.StartsWith("--target=")) options.Target = arg.Substring(9);
            else throw new ArgumentException("Unknown argument: " + arg);
        }
        if (!String.IsNullOrWhiteSpace(options.Mode) && options.Mode != "separate" && options.Mode != "update") {
            throw new ArgumentException("--mode must be separate or update.");
        }
        return options;
    }

    private static void ShowError(string message, bool quiet) {
        if (!quiet) {
            MessageBox.Show(message, Product + " Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }

    private static void Log(string message) {
        try {
            string path = String.IsNullOrEmpty(_logPath)
                ? Path.Combine(Path.GetTempPath(), "Gramps-Setup.log") : _logPath;
            File.AppendAllText(path, DateTime.Now.ToString("s") + " " + message + Environment.NewLine);
        } catch { }
    }

    private static string TempRoot() {
        if (String.IsNullOrEmpty(_tempRoot)) {
            _tempRoot = Path.Combine(Path.GetTempPath(),
                "Gramps-Setup-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(_tempRoot);
        }
        return _tempRoot;
    }

    private static void CleanupTemp() {
        try {
            if (!String.IsNullOrEmpty(_tempRoot) && Directory.Exists(_tempRoot)) {
                Directory.Delete(_tempRoot, true);
            }
        } catch { }
    }

    private static string PayloadZipPath() {
        if (!String.IsNullOrEmpty(_payloadZip) && File.Exists(_payloadZip)) return _payloadZip;
        Assembly assembly = Assembly.GetExecutingAssembly();
        string resourceName = null;
        foreach (string name in assembly.GetManifestResourceNames()) {
            if (name.Equals(PayloadResource, StringComparison.OrdinalIgnoreCase) ||
                name.EndsWith(".Payload.zip", StringComparison.OrdinalIgnoreCase)) {
                resourceName = name;
                break;
            }
        }
        if (resourceName == null) throw new InvalidOperationException("The setup payload is missing from this setup file.");
        _payloadZip = Path.Combine(TempRoot(), "payload.zip");
        using (Stream input = assembly.GetManifestResourceStream(resourceName))
        using (FileStream output = File.Create(_payloadZip)) {
            if (input == null) throw new InvalidOperationException("The setup payload could not be opened.");
            input.CopyTo(output);
        }
        return _payloadZip;
    }

    private static PayloadInfo ReadPayloadInfo() {
        PayloadInfo info = new PayloadInfo();
        using (ZipArchive archive = ZipFile.OpenRead(PayloadZipPath())) {
            ZipArchiveEntry entry = archive.GetEntry("build-info.json");
            if (entry == null) throw new InvalidOperationException("The setup payload does not contain build-info.json.");
            string json;
            using (StreamReader reader = new StreamReader(entry.Open(), Encoding.UTF8)) json = reader.ReadToEnd();
            info.ProductName = ReadJsonValue(json, "product");
            info.Version = ReadJsonValue(json, "product_version");
            info.PackageName = ReadJsonValue(json, "package_name");
            info.CreatedAt = ReadJsonValue(json, "created_at");
        }
        if (!String.Equals(info.ProductName, Product, StringComparison.Ordinal)) {
            throw new InvalidOperationException("The setup payload is not a Gramps package.");
        }
        return info;
    }

    private static string ReadBuildInfo(string target, string name) {
        string path = Path.Combine(target, "build-info.json");
        if (!File.Exists(path)) return "";
        return ReadJsonValue(File.ReadAllText(path, Encoding.UTF8), name);
    }

    private static string ReadJsonValue(string json, string name) {
        Match match = Regex.Match(json ?? "", "\"" + Regex.Escape(name) + "\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\"");
        if (!match.Success) return "";
        return match.Groups[1].Value.Replace("\\\"", "\"").Replace("\\\\", "\\");
    }

    private static string JsonEscape(string value) {
        if (value == null) return "";
        return value.Replace("\\", "\\\\").Replace("\"", "\\\"")
                    .Replace("\r", "\\r").Replace("\n", "\\n").Replace("\t", "\\t");
    }

    private static string NormalizeTarget(string value) {
        string expanded = Environment.ExpandEnvironmentVariables((value ?? "").Trim());
        if (String.IsNullOrWhiteSpace(expanded)) throw new ArgumentException("Choose an installation folder.");
        string full = Path.GetFullPath(expanded);
        string root = Path.GetPathRoot(full);
        if (String.Equals(full.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar),
                           root.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar),
                           StringComparison.OrdinalIgnoreCase)) {
            throw new ArgumentException("Choose a folder for the programme, not a drive root.");
        }
        string own = Path.GetFullPath(AppDomain.CurrentDomain.BaseDirectory)
            .TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        if (String.Equals(full.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar),
                           own, StringComparison.OrdinalIgnoreCase)) {
            throw new ArgumentException("Choose a destination different from the folder containing Setup.");
        }
        return full.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
    }

    private static bool IsPortableInstall(string target, out string error) {
        error = "";
        string infoPath = Path.Combine(target, "build-info.json");
        if (!File.Exists(infoPath) || (!File.Exists(Path.Combine(target, AppExeName)) &&
             !File.Exists(Path.Combine(target, LegacyAppExeName))) ||
            !File.Exists(Path.Combine(target, "app", "Gramps.py")) ||
            !Directory.Exists(Path.Combine(target, "profile"))) {
            error = "That folder does not contain an existing Gramps portable installation.";
            return false;
        }
        if (!String.Equals(ReadBuildInfo(target, "product"), Product, StringComparison.Ordinal) &&
            !String.Equals(ReadBuildInfo(target, "product"), RegistryProduct, StringComparison.Ordinal)) {
            error = "That folder was not created as a Gramps installation.";
            return false;
        }
        return true;
    }

    private static bool IsRunning(string target) {
        foreach (string name in new string[] { AppExeName, LegacyAppExeName }) {
            string exe = Path.Combine(target, name);
            foreach (Process process in Process.GetProcessesByName(Path.GetFileNameWithoutExtension(name))) {
                using (process) {
                    string runningPath;
                    try { runningPath = process.MainModule.FileName; }
                    catch (InvalidOperationException) { continue; }
                    if (String.Equals(runningPath, exe, StringComparison.OrdinalIgnoreCase)) {
                        return true;
                    }
                }
            }
        }
        return false;
    }

    private static void RequireClosed(string target) {
        if (IsRunning(target)) {
            throw new InvalidOperationException("Save your work and close Gramps in this folder before trying again.");
        }
    }

    private static void RejectLinkedPaths(FileSystemInfo entry) {
        if ((entry.Attributes & FileAttributes.ReparsePoint) != 0) {
            throw new InvalidOperationException("Setup cannot replace a linked programme path: " + entry.FullName);
        }
        if (entry is DirectoryInfo) {
            foreach (FileSystemInfo child in ((DirectoryInfo)entry).EnumerateFileSystemInfos()) {
                RejectLinkedPaths(child);
            }
        }
    }

    private static void CheckUpdateLayout(string target) {
        var directories = new HashSet<string>(ManagedDirectories, StringComparer.OrdinalIgnoreCase);
        var files = new HashSet<string>(ManagedFiles, StringComparer.OrdinalIgnoreCase);
        foreach (FileSystemInfo entry in new DirectoryInfo(target).EnumerateFileSystemInfos()) {
            bool directory = directories.Contains(entry.Name);
            if (!directory && !files.Contains(entry.Name)) continue;
            if ((entry is DirectoryInfo) != directory) {
                throw new InvalidOperationException("An unexpected file or folder occupies a programme path: " + entry.FullName);
            }
            RejectLinkedPaths(entry);
        }
    }

    private static string Install(Options options, PayloadInfo info, ProgressHandler progress) {
        string target = NormalizeTarget(options.Target);
        bool created;
        using (Mutex guard = new Mutex(false, @"Local\Gramps.Setup." + TargetHash(target), out created)) {
            if (!created) throw new InvalidOperationException("Another Setup is working on this folder. Finish it first.");
            return InstallToFolder(target, options, info, progress);
        }
    }

    private static string InstallToFolder(string target, Options options, PayloadInfo info, ProgressHandler progress) {
        string mode = options.Mode.ToLowerInvariant();
        Log("Install mode=" + mode + " target=" + target);
        RequireClosed(target);
        string parent = Path.GetDirectoryName(target);
        if (String.IsNullOrEmpty(parent)) throw new ArgumentException("The installation folder is not valid.");
        Directory.CreateDirectory(parent);
        string leaf = Path.GetFileName(target.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
        string staging = Path.Combine(parent, "." + leaf + ".staging-" + Guid.NewGuid().ToString("N"));
        string previousVersion = "";
        string previousPackage = "";
        string oldDisplayName = "";
        try {
            Directory.CreateDirectory(staging);
            Report(progress, "Preparing programme files...", 5);
            ExtractPayload(staging, progress);
            string stagedError;
            if (!IsPortableInstall(staging, out stagedError)) {
                throw new InvalidOperationException("The prepared programme files are incomplete: " + stagedError);
            }
            if (Directory.Exists(target) && (File.GetAttributes(target) & FileAttributes.ReparsePoint) != 0) {
                throw new InvalidOperationException("Choose a programme folder that is not a link or junction.");
            }
            if (mode == "separate") {
                if (IsExistingInstall(target)) {
                    throw new InvalidOperationException(
                        "That folder already contains Gramps. Choose Upgrade/update for it, or choose a new folder for a separate program.");
                }
                if (Directory.Exists(target) && Directory.GetFileSystemEntries(target).Length > 0) {
                    throw new InvalidOperationException(
                        "The separate installation folder is not empty. Choose a new folder so existing files are not overwritten.");
                }
                Report(progress, "Installing as a separate program...", 82);
                if (Directory.Exists(target)) Directory.Delete(target, false);
                Directory.Move(staging, target);
            } else if (mode == "update") {
                string error;
                if (!IsPortableInstall(target, out error)) throw new InvalidOperationException(error);
                CheckUpdateLayout(target);
                previousVersion = ReadBuildInfo(target, "product_version");
                previousPackage = ReadBuildInfo(target, "package_name");
                string oldSetupInfo = Path.Combine(target, "setup-info.json");
                if (File.Exists(oldSetupInfo)) {
                    oldDisplayName = ReadJsonValue(File.ReadAllText(oldSetupInfo, Encoding.UTF8), "display_name");
                }
                Report(progress, "Updating programme files and keeping your profile...", 82);
                RequireClosed(target);
                UpdateInPlace(staging, target, leaf);
            } else {
                throw new ArgumentException("Choose Upgrade/update or Separate program.");
            }
            Report(progress, "Finishing installation...", 94);
            string displayName = DisplayNameFor(target, info, mode, oldDisplayName);
            WriteSetupInfo(target, info, mode, displayName, previousVersion, previousPackage);
            if (!options.NoShortcuts && (options.DesktopShortcut || options.StartMenuShortcut)) {
                CreateShortcuts(target, displayName, options, oldDisplayName);
            }
            if (!options.NoRegistry) RegisterInstall(target, info, mode, displayName, oldDisplayName);
            Report(progress, "Installation complete.", 100);
            string verb = mode == "update" ? "updated" : "installed";
            return info.PackageName + " was " + verb + " in:\r\n" + target +
                   (mode == "update"
                       ? "\r\n\r\nYour existing profile, family trees and settings were kept."
                       : "\r\n\r\nThis separate program has its own new empty profile.");
        } finally {
            DeleteDirectoryQuietly(staging);
        }
    }

    private static bool IsExistingInstall(string target) {
        string error;
        return IsPortableInstall(target, out error);
    }

    private static void Report(ProgressHandler progress, string message, int percent) {
        Log(message + " (" + percent + "%)");
        if (progress != null) progress(message, percent);
    }

    private static void ExtractPayload(string staging, ProgressHandler progress) {
        using (ZipArchive archive = ZipFile.OpenRead(PayloadZipPath())) {
            int total = Math.Max(1, archive.Entries.Count);
            int done = 0;
            foreach (ZipArchiveEntry entry in archive.Entries) {
                string relative = entry.FullName.Replace('/', Path.DirectorySeparatorChar);
                if (Path.IsPathRooted(relative) || relative.StartsWith(".." + Path.DirectorySeparatorChar)) {
                    throw new InvalidOperationException("The setup payload contains an unsafe path: " + entry.FullName);
                }
                string destination = Path.GetFullPath(Path.Combine(staging, relative));
                string stagingFull = Path.GetFullPath(staging).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
                if (!destination.StartsWith(stagingFull, StringComparison.OrdinalIgnoreCase)) {
                    throw new InvalidOperationException("The setup payload contains an unsafe path: " + entry.FullName);
                }
                if (String.IsNullOrEmpty(entry.Name)) {
                    Directory.CreateDirectory(destination);
                } else {
                    Directory.CreateDirectory(Path.GetDirectoryName(destination));
                    using (Stream input = entry.Open())
                    using (FileStream output = File.Create(destination)) {
                        input.CopyTo(output);
                    }
                    try { File.SetLastWriteTime(destination, entry.LastWriteTime.LocalDateTime); } catch { }
                }
                done++;
                if (done % 100 == 0 || done == total) {
                    Report(progress, "Preparing programme files...", 5 + (70 * done / total));
                }
            }
        }
        if (!Directory.Exists(Path.Combine(staging, "profile"))) {
            Directory.CreateDirectory(Path.Combine(staging, "profile"));
        }
    }

    private static void UpdateInPlace(string staging, string target, string leaf) {
        string parent = Path.GetDirectoryName(target);
        string backup = Path.Combine(parent,
            "." + leaf + ".backup-before-update-" + DateTime.Now.ToString("yyyyMMdd-HHmmss") +
            "-" + Guid.NewGuid().ToString("N").Substring(0, 8));
        Directory.CreateDirectory(backup);
        List<string> backedUp = new List<string>();
        List<string> installed = new List<string>();
        List<string> managed = new List<string>();
        managed.AddRange(ManagedFiles);
        managed.AddRange(ManagedDirectories);
        bool preserveBackup = false;
        try {
            foreach (string relative in managed) {
                string current = Path.Combine(target, relative);
                if (!File.Exists(current) && !Directory.Exists(current)) continue;
                string saved = Path.Combine(backup, relative);
                Directory.CreateDirectory(Path.GetDirectoryName(saved));
                MovePath(current, saved);
                backedUp.Add(relative);
            }
            managed.Reverse();
            foreach (string relative in managed) {
                string staged = Path.Combine(staging, relative);
                if (!File.Exists(staged) && !Directory.Exists(staged)) continue;
                string destination = Path.Combine(target, relative);
                Directory.CreateDirectory(Path.GetDirectoryName(destination));
                MovePath(staged, destination);
                installed.Add(relative);
            }
            string error;
            if (!IsPortableInstall(target, out error)) throw new InvalidOperationException(error);
        } catch {
            foreach (string relative in installed) DeletePathQuietly(Path.Combine(target, relative));
            backedUp.Reverse();
            foreach (string relative in backedUp) {
                string saved = Path.Combine(backup, relative);
                string destination = Path.Combine(target, relative);
                try {
                    Directory.CreateDirectory(Path.GetDirectoryName(destination));
                    MovePath(saved, destination);
                } catch (Exception restoreError) {
                    preserveBackup = true;
                    Log("Recovery files retained at " + backup + ": " + restoreError.Message);
                }
            }
            throw;
        } finally {
            if (!preserveBackup) DeleteDirectoryQuietly(backup);
        }
    }

    private static void MovePath(string source, string destination) {
        if (Directory.Exists(source)) Directory.Move(source, destination);
        else File.Move(source, destination);
    }

    private static void DeletePathQuietly(string path) {
        try {
            if (Directory.Exists(path)) Directory.Delete(path, true);
            else if (File.Exists(path)) File.Delete(path);
        } catch { }
    }

    private static void DeleteDirectoryQuietly(string path) {
        try { if (!String.IsNullOrEmpty(path) && Directory.Exists(path)) Directory.Delete(path, true); } catch { }
    }

    private static string TargetHash(string target) {
        using (SHA256 sha = SHA256.Create()) {
            byte[] bytes = sha.ComputeHash(Encoding.UTF8.GetBytes(
                target.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar).ToLowerInvariant()));
            StringBuilder builder = new StringBuilder();
            foreach (byte value in bytes) builder.Append(value.ToString("x2"));
            return builder.ToString().Substring(0, 16);
        }
    }

    private static string RegisteredPrimaryInstallDir() {
        try {
            using (RegistryKey productKey = Registry.CurrentUser.OpenSubKey("Software\\" + RegistryProduct)) {
                return productKey == null ? "" : Convert.ToString(productKey.GetValue("PrimaryInstallDir"));
            }
        } catch {
            return "";
        }
    }

    private static string DisplayNameFor(
        string target, PayloadInfo info, string mode, string oldDisplayName) {
        if (!String.IsNullOrWhiteSpace(oldDisplayName))
            return oldDisplayName.Replace(RegistryProduct, Product);
        string trimmed = target.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        string leaf = Path.GetFileName(trimmed);
        string localPrograms = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs");
        string primary = Path.Combine(localPrograms, Product);
        string registeredPrimary = RegisteredPrimaryInstallDir().TrimEnd(
            Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        string parent = Path.GetDirectoryName(trimmed);
        if (String.Equals(trimmed, primary, StringComparison.OrdinalIgnoreCase) ||
            String.Equals(leaf, Product, StringComparison.OrdinalIgnoreCase) ||
            (!String.IsNullOrWhiteSpace(registeredPrimary) &&
             String.Equals(trimmed, registeredPrimary, StringComparison.OrdinalIgnoreCase)) ||
            (mode == "update" &&
             String.Equals(parent, localPrograms, StringComparison.OrdinalIgnoreCase))) {
            return Product;
        }
        string label = leaf;
        if (label.StartsWith("Gramps-Desktop-", StringComparison.OrdinalIgnoreCase)) {
            label = label.Substring("Gramps-Desktop-".Length);
        } else if (label.StartsWith("Gramps-", StringComparison.OrdinalIgnoreCase)) {
            label = label.Substring("Gramps-".Length);
        }
        label = label.Replace('-', ' ').Trim();
        return String.IsNullOrWhiteSpace(label) ? Product : Product + " (" + label + ")";
    }

    private static string RegistryKeyFor(string target) {
        return "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\TraceMyFamilyTree-" + TargetHash(target);
    }

    private static void WriteSetupInfo(
        string target, PayloadInfo info, string mode, string displayName,
        string previousVersion, string previousPackage) {
        StringBuilder json = new StringBuilder();
        json.AppendLine("{");
        AppendJson(json, "product", Product, true);
        AppendJson(json, "display_name", displayName, true);
        AppendJson(json, "product_version", info.Version, true);
        AppendJson(json, "package_name", info.PackageName, true);
        AppendJson(json, "install_mode", mode, true);
        AppendJson(json, "installed_at", DateTime.UtcNow.ToString("o"), true);
        AppendJson(json, "previous_product_version", previousVersion, true);
        AppendJson(json, "previous_package_name", previousPackage, true);
        AppendJson(json, "registry_key", RegistryKeyFor(target), false);
        json.AppendLine("}");
        File.WriteAllText(Path.Combine(target, "setup-info.json"), json.ToString(), Encoding.UTF8);
    }

    private static void AppendJson(StringBuilder json, string name, string value, bool comma) {
        json.Append("  \"").Append(name).Append("\": \"").Append(JsonEscape(value)).Append("\"");
        if (comma) json.Append(",");
        json.AppendLine();
    }

    private static void CreateShortcuts(string target, string displayName, Options options, string oldDisplayName) {
        if (!String.IsNullOrWhiteSpace(oldDisplayName) &&
            !String.Equals(oldDisplayName, displayName, StringComparison.Ordinal)) {
            DeleteShortcuts(oldDisplayName, target);
        }
        string exe = Path.Combine(target, AppExeName);
        string startFolder = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.Programs), displayName);
        if (options.StartMenuShortcut) {
            Directory.CreateDirectory(startFolder);
            CreateShortcut(Path.Combine(startFolder, displayName + ".lnk"), exe, target, displayName);
            string uninstaller = Path.Combine(target, UninstallExeName);
            if (File.Exists(uninstaller)) {
                CreateShortcut(Path.Combine(startFolder, "Uninstall " + displayName + ".lnk"),
                    uninstaller, target, "Uninstall " + displayName);
            }
        }
        if (options.DesktopShortcut) {
            CreateShortcut(Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), displayName + ".lnk"),
                exe, target, displayName);
        }
    }

    private static void DeleteShortcuts(string displayName, string target) {
        string desktop = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), displayName + ".lnk");
        string programs = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
        string folder = Path.Combine(programs, displayName);
        // Only remove links owned by this installation, never an entire folder.
        DeleteOwnedShortcut(desktop, target);
        DeleteOwnedShortcut(Path.Combine(programs, displayName + ".lnk"), target);
        DeleteOwnedShortcut(Path.Combine(folder, displayName + ".lnk"), target);
        DeleteOwnedShortcut(Path.Combine(folder, "Uninstall " + displayName + ".lnk"), target);
        try {
            if (Directory.Exists(folder) && Directory.GetFileSystemEntries(folder).Length == 0)
                Directory.Delete(folder);
        } catch { }
    }

    private static void DeleteOwnedShortcut(string path, string target) {
        if (!File.Exists(path)) return;
        object shell = null;
        object shortcut = null;
        try {
            Type shellType = Type.GetTypeFromProgID("WScript.Shell");
            if (shellType == null) return;
            shell = Activator.CreateInstance(shellType);
            shortcut = shellType.InvokeMember("CreateShortcut",
                BindingFlags.InvokeMethod, null, shell, new object[] { path });
            string destination = Convert.ToString(shortcut.GetType().InvokeMember(
                "TargetPath", BindingFlags.GetProperty, null, shortcut, null));
            if (String.Equals(Path.GetDirectoryName(destination), target,
                              StringComparison.OrdinalIgnoreCase)) File.Delete(path);
        } catch { }
        finally {
            if (shortcut != null) Marshal.ReleaseComObject(shortcut);
            if (shell != null) Marshal.ReleaseComObject(shell);
        }
    }

    private static void CreateShortcut(string shortcutPath, string targetPath, string workingDirectory, string description) {
        Type shellType = Type.GetTypeFromProgID("WScript.Shell");
        if (shellType == null) return;
        object shell = Activator.CreateInstance(shellType);
        object shortcut = null;
        try {
            shortcut = shellType.InvokeMember("CreateShortcut",
                System.Reflection.BindingFlags.InvokeMethod, null, shell, new object[] { shortcutPath });
            Type shortcutType = shortcut.GetType();
            shortcutType.InvokeMember("TargetPath", System.Reflection.BindingFlags.SetProperty, null, shortcut, new object[] { targetPath });
            shortcutType.InvokeMember("WorkingDirectory", System.Reflection.BindingFlags.SetProperty, null, shortcut, new object[] { workingDirectory });
            shortcutType.InvokeMember("Description", System.Reflection.BindingFlags.SetProperty, null, shortcut, new object[] { description });
            string programIcon = Path.Combine(workingDirectory, "share", "gramps", "images", "gramps.ico");
            string icon = String.Equals(Path.GetFileName(targetPath), AppExeName, StringComparison.OrdinalIgnoreCase)
                && File.Exists(programIcon) ? programIcon : targetPath;
            shortcutType.InvokeMember("IconLocation", System.Reflection.BindingFlags.SetProperty, null, shortcut, new object[] { icon + ",0" });
            shortcutType.InvokeMember("Save", System.Reflection.BindingFlags.InvokeMethod, null, shortcut, null);
        } finally {
            if (shortcut != null) Marshal.ReleaseComObject(shortcut);
            Marshal.ReleaseComObject(shell);
        }
    }

    private static void RegisterInstall(
        string target, PayloadInfo info, string mode, string displayName, string oldDisplayName) {
        string hash = TargetHash(target);
        using (RegistryKey productKey = Registry.CurrentUser.CreateSubKey("Software\\" + RegistryProduct)) {
            string primary = Convert.ToString(productKey.GetValue("PrimaryInstallDir"));
            string primaryError = "";
            bool primaryIsTarget = !String.IsNullOrWhiteSpace(primary) &&
                String.Equals(
                    primary.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar),
                    target.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar),
                    StringComparison.OrdinalIgnoreCase);
            bool primaryIsUsable = !String.IsNullOrWhiteSpace(primary) &&
                Directory.Exists(primary) && IsPortableInstall(primary, out primaryError);
            if (primaryIsTarget || !primaryIsUsable) {
                productKey.SetValue("PrimaryInstallDir", target);
            }
            using (RegistryKey installations = productKey.CreateSubKey("Installations")) {
                installations.SetValue(hash, target);
            }
        }
        using (RegistryKey uninstall = Registry.CurrentUser.CreateSubKey(RegistryKeyFor(target))) {
            string uninstaller = Path.Combine(target, UninstallExeName);
            uninstall.SetValue("DisplayName", displayName);
            uninstall.SetValue("DisplayVersion", String.IsNullOrEmpty(info.Version) ? info.PackageName : info.Version);
            uninstall.SetValue("Publisher", Product);
            uninstall.SetValue("InstallLocation", target);
            uninstall.SetValue("DisplayIcon", Path.Combine(target, AppExeName));
            uninstall.SetValue("UninstallString", "\"" + uninstaller + "\"");
            uninstall.SetValue("QuietUninstallString", "\"" + uninstaller + "\" --quiet");
            uninstall.SetValue("NoModify", 1, RegistryValueKind.DWord);
            uninstall.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }
    }

    private static List<string> DetectedInstallations() {
        List<string> results = new List<string>();
        try {
            using (RegistryKey productKey = Registry.CurrentUser.OpenSubKey("Software\\" + RegistryProduct)) {
                if (productKey != null) {
                    AddDetected(results, Convert.ToString(productKey.GetValue("PrimaryInstallDir")));
                    using (RegistryKey installations = productKey.OpenSubKey("Installations")) {
                        if (installations != null) {
                            foreach (string name in installations.GetValueNames()) {
                                AddDetected(results, Convert.ToString(installations.GetValue(name)));
                            }
                        }
                    }
                }
            }
        } catch { }
        try {
            string programs = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs");
            AddDetected(results, Path.Combine(programs, Product));
            if (Directory.Exists(programs)) {
                List<string> candidates = new List<string>();
                foreach (string pattern in new string[] { "Gramps*", "Trace-My-Family-Tree*", "Trace My Family Tree*" }) {
                    candidates.AddRange(Directory.GetDirectories(programs, pattern));
                }
                candidates.Sort(StringComparer.OrdinalIgnoreCase);
                candidates.Reverse();
                foreach (string candidate in candidates) AddDetected(results, candidate);
            }
        } catch { }
        return results;
    }

    private static void AddDetected(List<string> results, string candidate) {
        if (String.IsNullOrWhiteSpace(candidate)) return;
        string error;
        string full;
        try { full = Path.GetFullPath(candidate); } catch { return; }
        if (!IsPortableInstall(full, out error)) return;
        foreach (string existing in results) {
            if (String.Equals(existing, full, StringComparison.OrdinalIgnoreCase)) return;
        }
        results.Add(full);
    }

    private sealed class SetupForm : Form {
        private readonly Options _options;
        private readonly PayloadInfo _info;
        private readonly RadioButton _updateRadio = new RadioButton();
        private readonly RadioButton _separateRadio = new RadioButton();
        private readonly TextBox _targetBox = new TextBox();
        private readonly Label _detectedLabel = new Label();
        private readonly Label _statusLabel = new Label();
        private readonly ProgressBar _progress = new ProgressBar();
        private readonly CheckBox _desktopBox = new CheckBox();
        private readonly CheckBox _startMenuBox = new CheckBox();
        private readonly CheckBox _launchBox = new CheckBox();
        private readonly Button _installButton = new Button();
        private readonly Button _cancelButton = new Button();
        private readonly Button _browseButton = new Button();
        private readonly Panel _viewport = new Panel { AutoScroll = true, Dock = DockStyle.Fill, TabIndex = 0 };
        private string _updateTarget;
        private string _separateTarget;
        private bool _installing;
        private bool _checking;
        public int ExitCode;

        public SetupForm(Options options, PayloadInfo info) {
            _options = options;
            _info = info;
            List<string> detected = options.NoRegistry && !String.IsNullOrWhiteSpace(options.Target)
                ? new List<string>() : DetectedInstallations();
            _updateTarget = detected.Count > 0 ? detected[0] : "";
            string programs = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs");
            _separateTarget = Path.Combine(programs,
                String.IsNullOrWhiteSpace(info.PackageName) ? Product : info.PackageName);
            bool update = options.Mode == "update" || (options.Mode != "separate" && detected.Count > 0);
            if (!String.IsNullOrWhiteSpace(options.Target)) {
                if (update) _updateTarget = options.Target;
                else _separateTarget = options.Target;
            }

            SuspendLayout();
            Text = Product + " Setup";
            Font = SystemFonts.MessageBoxFont;
            AutoScaleMode = AutoScaleMode.Font;
            StartPosition = FormStartPosition.CenterScreen;
            Size screen = Screen.FromPoint(Cursor.Position).WorkingArea.Size;
            MinimumSize = new Size(Math.Min(480, screen.Width), Math.Min(420, screen.Height));
            ClientSize = new Size(Math.Min(720, screen.Width - 40), Math.Min(640, screen.Height - 60));
            BackColor = SystemColors.Window;
            ForeColor = SystemColors.WindowText;
            bool contrast = SystemInformation.HighContrast;
            Color accent = contrast ? SystemColors.Highlight : Color.FromArgb(21, 83, 68);
            Color onAccent = contrast ? SystemColors.HighlightText : Color.White;
            var footer = new FlowLayoutPanel {
                Dock = DockStyle.Bottom, AutoSize = true, Padding = new Padding(12, 8, 12, 8),
                BackColor = SystemColors.Control, ForeColor = SystemColors.ControlText,
                FlowDirection = FlowDirection.RightToLeft, TabIndex = 1
            };
            var bottom = new TableLayoutPanel {
                ColumnCount = 1, AutoSize = true, Dock = DockStyle.Bottom, TabIndex = 1
            };
            bottom.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            Controls.Add(_viewport);
            Controls.Add(bottom);
            var body = new TableLayoutPanel {
                ColumnCount = 1, AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink,
                Dock = DockStyle.Top, Padding = new Padding(18, 16, 18, 12)
            };
            body.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            _viewport.Controls.Add(body);
            Label heading = new Label {
                Text = Product + "  " + info.Version, Font = new Font(Font.FontFamily, 18F, FontStyle.Bold),
                BackColor = accent, ForeColor = onAccent, Padding = new Padding(14, 10, 14, 10)
            };
            AddRow(body, heading);
            AddRow(body, new Label { Text = "New build: " + info.PackageName, UseMnemonic = false });
            _updateRadio.Text = "&Upgrade the existing program and keep my trees and settings";
            _separateRadio.Text = "Install a &separate program with a new, empty profile";
            _updateRadio.Checked = update;
            _separateRadio.Checked = !update;
            AddRow(body, _updateRadio);
            AddRow(body, _separateRadio);
            AddRow(body, new Label { Text = "Installation &folder" });
            var picker = new TableLayoutPanel { ColumnCount = 2, Margin = Padding.Empty };
            picker.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            picker.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            _targetBox.AccessibleName = "Installation folder";
            _targetBox.Anchor = AnchorStyles.Left | AnchorStyles.Right;
            _targetBox.Text = update ? _updateTarget : _separateTarget;
            _browseButton.Text = "&Browse…";
            _browseButton.AutoSize = true;
            _browseButton.Click += BrowseClick;
            picker.Controls.Add(_targetBox, 0, 0);
            picker.Controls.Add(_browseButton, 1, 0);
            AddRow(body, picker);
            _detectedLabel.UseMnemonic = false;
            AddRow(body, _detectedLabel);
            _desktopBox.Text = "Create a &desktop shortcut";
            _desktopBox.Checked = options.DesktopShortcut;
            AddRow(body, _desktopBox);
            _startMenuBox.Text = "Create Start &menu shortcuts";
            _startMenuBox.Checked = options.StartMenuShortcut;
            AddRow(body, _startMenuBox);
            _launchBox.Text = "&Launch " + Product + " when finished";
            AddRow(body, _launchBox);
            _statusLabel.AccessibleRole = AccessibleRole.StatusBar;
            _statusLabel.UseMnemonic = false;
            _statusLabel.Padding = new Padding(10);
            _statusLabel.BackColor = SystemColors.Control;
            _statusLabel.ForeColor = SystemColors.ControlText;
            AddRow(bottom, _statusLabel);
            _progress.AccessibleName = "Installation progress";
            _progress.Dock = DockStyle.Fill;
            _progress.Visible = false;
            bottom.Controls.Add(_progress);
            bottom.Controls.Add(footer);
            _cancelButton.Text = "Cancel";
            _cancelButton.Click += delegate { Close(); };
            _installButton.BackColor = accent;
            _installButton.ForeColor = onAccent;
            _installButton.FlatStyle = FlatStyle.Flat;
            _installButton.Click += InstallClick;
            _installButton.TabIndex = 0;
            _cancelButton.TabIndex = 1;
            foreach (Button button in new[] { _cancelButton, _installButton }) {
                button.AutoSize = true;
                button.MinimumSize = new Size(120, 44);
                footer.Controls.Add(button);
            }
            AcceptButton = _installButton;
            CancelButton = _cancelButton;
            FormClosing += FormClosingHandler;
            _targetBox.TextChanged += TargetChanged;
            _updateRadio.CheckedChanged += ModeChanged;
            _separateRadio.CheckedChanged += ModeChanged;
            Shown += delegate { ReviewTarget(); };
            ResumeLayout(true);
        }

        private static void AddRow(TableLayoutPanel panel, Control item) {
            item.AutoSize = true;
            item.Dock = DockStyle.Fill;
            item.Margin = new Padding(3, 4, 3, 4);
            if (item is ButtonBase) item.MinimumSize = new Size(0, 32);
            panel.Controls.Add(item);
        }

        private void ModeChanged(object sender, EventArgs e) {
            if (!((RadioButton)sender).Checked) return;
            _targetBox.Text = _updateRadio.Checked ? _updateTarget : _separateTarget;
            ReviewTarget();
        }

        private void TargetChanged(object sender, EventArgs e) {
            if (_updateRadio.Checked) _updateTarget = _targetBox.Text;
            else _separateTarget = _targetBox.Text;
            _checking = true;
            _installButton.Text = "&Check folder";
            _detectedLabel.Text = "";
            _statusLabel.Text = "Check the selected folder before installing.";
        }

        private bool ReviewTarget() {
            _checking = true;
            _installButton.Text = "&Check again";
            _detectedLabel.Text = "";
            try {
                string target = NormalizeTarget(_targetBox.Text);
                if (_updateRadio.Checked) {
                    string error;
                    if (!IsPortableInstall(target, out error)) throw new InvalidOperationException(error);
                    _detectedLabel.Text = "Installed build: " + ReadBuildInfo(target, "package_name");
                    if (IsRunning(target)) {
                        _statusLabel.Text = "Gramps is open. Save your work, close Gramps, then choose Check again here. Setup will not close it for you.";
                        return false;
                    }
                    _statusLabel.Text = "Ready to upgrade. Keep a separate backup of your family trees and media.";
                    _installButton.Text = "&Upgrade";
                } else {
                    if (File.Exists(target) || (Directory.Exists(target) && Directory.GetFileSystemEntries(target).Length > 0)) {
                        throw new InvalidOperationException("Choose a new or empty folder, or select Upgrade to keep an existing profile.");
                    }
                    _detectedLabel.Text = "New installation · separate profile";
                    _statusLabel.Text = "Ready to install. This copy will not open your existing trees automatically.";
                    _installButton.Text = "&Install";
                }
                _checking = false;
                return true;
            } catch (Exception error) {
                _statusLabel.Text = error.Message;
                return false;
            }
        }

        private void BrowseClick(object sender, EventArgs e) {
            using (FolderBrowserDialog dialog = new FolderBrowserDialog()) {
                dialog.Description = _updateRadio.Checked
                    ? "Choose the existing Gramps folder to update"
                    : "Choose where to install the separate programme";
                dialog.ShowNewFolderButton = true;
                if (Directory.Exists(_targetBox.Text)) dialog.SelectedPath = _targetBox.Text;
                if (dialog.ShowDialog(this) == DialogResult.OK) {
                    _targetBox.Text = dialog.SelectedPath;
                    ReviewTarget();
                }
            }
        }

        private void InstallClick(object sender, EventArgs e) {
            bool reviewOnly = _checking;
            if (_installing || !ReviewTarget() || reviewOnly) return;
            _options.Mode = _updateRadio.Checked ? "update" : "separate";
            _options.Target = _targetBox.Text;
            _options.DesktopShortcut = _desktopBox.Checked;
            _options.StartMenuShortcut = _startMenuBox.Checked;
            _options.NoShortcuts = !_desktopBox.Checked && !_startMenuBox.Checked;
            _options.LaunchAfter = _launchBox.Checked;
            SetInstallUi(false);
            Thread thread = new Thread(delegate() {
                try {
                    string result = Install(_options, _info, ReportProgress);
                    BeginInvoke((MethodInvoker)delegate {
                        ExitCode = 0;
                        SetInstallUi(true);
                        MessageBox.Show(this, result, Product + " Setup",
                            MessageBoxButtons.OK, MessageBoxIcon.Information);
                        if (_options.LaunchAfter) {
                            try {
                                string target = NormalizeTarget(_options.Target);
                                Process.Start(new ProcessStartInfo(Path.Combine(target, AppExeName)) {
                                    WorkingDirectory = target,
                                    UseShellExecute = true
                                });
                            } catch { }
                        }
                        Close();
                    });
                } catch (Exception error) {
                    Log(error.ToString());
                    BeginInvoke((MethodInvoker)delegate {
                        ExitCode = 1;
                        SetInstallUi(true);
                        _checking = true;
                        _installButton.Text = "&Check again";
                        _statusLabel.Text = error.Message;
                        MessageBox.Show(this, error.Message, Product + " Setup",
                            MessageBoxButtons.OK, MessageBoxIcon.Error);
                    });
                }
            });
            thread.IsBackground = true;
            thread.Start();
        }

        private void ReportProgress(string message, int percent) {
            if (IsDisposed) return;
            BeginInvoke((MethodInvoker)delegate {
                _statusLabel.Text = message;
                _progress.Value = Math.Max(0, Math.Min(100, percent));
            });
        }

        private void SetInstallUi(bool enabled) {
            _installing = !enabled;
            _progress.Value = 0;
            _progress.Visible = !enabled;
            _browseButton.Enabled = enabled;
            _installButton.Enabled = enabled;
            _cancelButton.Enabled = enabled;
            _updateRadio.Enabled = enabled;
            _separateRadio.Enabled = enabled;
            _targetBox.Enabled = enabled;
            _desktopBox.Enabled = enabled;
            _startMenuBox.Enabled = enabled;
            _launchBox.Enabled = enabled;
        }

        private void FormClosingHandler(object sender, FormClosingEventArgs e) {
            if (_installing) e.Cancel = true;
        }
    }
}
