// GPL-2.0-or-later. Copyright (C) 2026 Gramps developers.
// Uninstaller for a Gramps portable setup installation.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class GrampsUninstall {
    private const string Product = "Gramps";
    // Preserve installation identity so updates replace the existing registration.
    private const string RegistryProduct = "Trace My Family Tree";
    private const string LegacyAppExeName = "TraceMyFamilyTree.exe";
    private const string AppExeName = "Gramps.exe";
    private const string UninstallExeName = "Gramps-Uninstall.exe";
    private static readonly string[] ManagedDirectories = { "app", "runtime", "share", "docs" };
    private static readonly string[] ManagedFiles = {
        AppExeName, UninstallExeName, LegacyAppExeName, "TraceMyFamilyTree-Uninstall.exe", "launch.py", "launcher.cs", "build-info.json",
        "setup-info.json", "AUTHORS", "COPYING", "README.md", "NEWS",
        "runtime-licence.txt", "SETUP-README.txt"
    };

    private sealed class Options {
        public string Target = "";
        public bool Quiet;
        public bool Finish;
        public bool Cleanup;
        public bool RemoveProfile;
        public int WaitPid;
    }

    [STAThread]
    private static int Main(string[] args) {
        Options options = Parse(args);
        try {
            if (options.Cleanup) {
                CleanupAfterUninstall(ResolveTarget(options), options.WaitPid);
                return 0;
            }
            string target = ResolveTarget(options);
            string error;
            if (!IsPortableInstall(target, out error)) throw new InvalidOperationException(error);
            if (!options.Finish) {
                bool removeProfile = options.RemoveProfile;
                if (!options.Quiet) {
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    using (UninstallForm form = new UninstallForm(target)) {
                        if (form.ShowDialog() != DialogResult.OK) return 2;
                        removeProfile = form.RemoveProfile;
                    }
                }
                string tempExe = Path.Combine(Path.GetTempPath(),
                    "Gramps-Uninstall-" + Guid.NewGuid().ToString("N") + ".exe");
                File.Copy(Application.ExecutablePath, tempExe, true);
                string arguments = "--finish --quiet --wait-pid " +
                    Process.GetCurrentProcess().Id + " --target \"" + target + "\"";
                if (removeProfile) arguments += " --remove-profile";
                ProcessStartInfo start = new ProcessStartInfo(tempExe, arguments);
                start.UseShellExecute = true;
                start.WorkingDirectory = Path.GetTempPath();
                Process process = Process.Start(start);
                if (process == null) throw new InvalidOperationException("The uninstaller could not restart from a temporary folder.");
                if (options.Quiet) {
                    process.WaitForExit();
                    return process.ExitCode;
                }
                return 0;
            }
            Thread.Sleep(700);
            FinishUninstall(target, options.RemoveProfile, options.WaitPid);
            return 0;
        } catch (Exception error) {
            try {
                File.WriteAllText(Path.Combine(Path.GetTempPath(), "Gramps-Uninstall.log"), error.ToString());
            } catch { }
            if (!options.Quiet) {
                MessageBox.Show(error.Message, Product + " Uninstall", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
            return 1;
        }
    }

    private static Options Parse(string[] args) {
        Options options = new Options();
        for (int i = 0; i < args.Length; i++) {
            string arg = args[i].ToLowerInvariant();
            if (arg == "--quiet" || arg == "/s") options.Quiet = true;
            else if (arg == "--finish") options.Finish = true;
            else if (arg == "--cleanup") { options.Cleanup = true; options.Quiet = true; }
            else if (arg == "--wait-pid" && i + 1 < args.Length) options.WaitPid = int.Parse(args[++i]);
            else if (arg.StartsWith("--wait-pid=")) options.WaitPid = int.Parse(arg.Substring(11));
            else if (arg == "--remove-profile") options.RemoveProfile = true;
            else if (arg == "--target" && i + 1 < args.Length) options.Target = args[++i];
            else if (arg.StartsWith("--target=")) options.Target = args[i].Substring(9);
            else throw new ArgumentException("Unknown argument: " + args[i]);
        }
        return options;
    }

    private static string ResolveTarget(Options options) {
        string target = String.IsNullOrWhiteSpace(options.Target)
            ? AppDomain.CurrentDomain.BaseDirectory
            : Environment.ExpandEnvironmentVariables(options.Target.Trim());
        return Path.GetFullPath(target.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
    }

    private static bool IsPortableInstall(string target, out string error) {
        error = "";
        string infoPath = Path.Combine(target, "build-info.json");
        if (!File.Exists(infoPath) || (!File.Exists(Path.Combine(target, AppExeName)) &&
            !File.Exists(Path.Combine(target, LegacyAppExeName))) ||
            !File.Exists(Path.Combine(target, "app", "Gramps.py"))) {
            error = "That folder does not contain a Gramps portable installation.";
            return false;
        }
        string product = ReadJsonValue(File.ReadAllText(infoPath), "product");
        if (!String.Equals(product, Product, StringComparison.Ordinal) &&
            !String.Equals(product, RegistryProduct, StringComparison.Ordinal)) {
            error = "That folder was not created as a Gramps installation.";
            return false;
        }
        return true;
    }

    private static string ReadJsonValue(string json, string name) {
        Match match = Regex.Match(json, "\"" + Regex.Escape(name) + "\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\"");
        if (!match.Success) return "";
        return match.Groups[1].Value.Replace("\\\"", "\"").Replace("\\\\", "\\");
    }

    private static bool IsTargetRunning(string target) {
        foreach (string name in new string[] { AppExeName, LegacyAppExeName }) {
            string exe = Path.Combine(target, name);
            foreach (Process process in Process.GetProcessesByName(Path.GetFileNameWithoutExtension(name))) {
                using (process) {
                    try {
                        if (String.Equals(process.MainModule.FileName, exe, StringComparison.OrdinalIgnoreCase)) return true;
                    } catch { }
                }
            }
        }
        return false;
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

    private static void FinishUninstall(string target, bool removeProfile, int waitPid) {
        if (IsTargetRunning(target)) {
            throw new InvalidOperationException(Product + " is running from that folder. Close it first.");
        }
        string setupInfoPath = Path.Combine(target, "setup-info.json");
        string setupInfo = File.Exists(setupInfoPath) ? File.ReadAllText(setupInfoPath) : "";
        string displayName = ReadJsonValue(setupInfo, "display_name");
        if (String.IsNullOrWhiteSpace(displayName)) displayName = Product;
        string registryKey = ReadJsonValue(setupInfo, "registry_key");

        DeleteOwnedShortcut(Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), displayName + ".lnk"), target);
        string startFolder = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.Programs), displayName);
        DeleteOwnedShortcut(Path.Combine(startFolder, displayName + ".lnk"), target);
        DeleteOwnedShortcut(Path.Combine(startFolder, "Uninstall " + displayName + ".lnk"), target);
        DeleteDirectoryIfEmpty(startFolder);

        if (!String.IsNullOrWhiteSpace(registryKey)) {
            try { Registry.CurrentUser.DeleteSubKeyTree(registryKey, false); } catch { }
        }
        try {
            using (RegistryKey installations = Registry.CurrentUser.OpenSubKey(
                       "Software\\" + RegistryProduct + "\\Installations", true)) {
                if (installations != null) {
                    foreach (string valueName in installations.GetValueNames()) {
                        string value = Convert.ToString(installations.GetValue(valueName));
                        if (String.Equals(Path.GetFullPath(value), target, StringComparison.OrdinalIgnoreCase)) {
                            installations.DeleteValue(valueName, false);
                        }
                    }
                }
            }
            using (RegistryKey productKey = Registry.CurrentUser.OpenSubKey("Software\\" + RegistryProduct, true)) {
                if (productKey != null) {
                    string primary = Convert.ToString(productKey.GetValue("PrimaryInstallDir"));
                    if (!String.IsNullOrWhiteSpace(primary) &&
                        String.Equals(Path.GetFullPath(primary), target, StringComparison.OrdinalIgnoreCase)) {
                        productKey.DeleteValue("PrimaryInstallDir", false);
                    }
                }
            }
        } catch { }

        foreach (string name in ManagedDirectories) {
            string path = Path.Combine(target, name);
            if (Directory.Exists(path)) Directory.Delete(path, true);
        }
        foreach (string name in ManagedFiles) DeleteFileQuietly(Path.Combine(target, name));
        if (removeProfile) {
            string profile = Path.Combine(target, "profile");
            if (Directory.Exists(profile)) Directory.Delete(profile, true);
        }
        DeleteDirectoryIfEmpty(target);
        string uninstaller = Path.Combine(target, UninstallExeName);
        if (File.Exists(uninstaller)) StartCleanup(target, waitPid);
    }

    private static void StartCleanup(string target, int waitPid) {
        string arguments = "--cleanup --quiet --target \"" + target + "\"";
        if (waitPid > 0) arguments += " --wait-pid " + waitPid;
        ProcessStartInfo start = new ProcessStartInfo(Application.ExecutablePath, arguments);
        start.UseShellExecute = false;
        start.WorkingDirectory = Path.GetTempPath();
        Process.Start(start);
    }

    private static void CleanupAfterUninstall(string target, int waitPid) {
        if (waitPid > 0) {
            try {
                Process process = Process.GetProcessById(waitPid);
                process.WaitForExit(15000);
            } catch { }
        }
        string uninstaller = Path.Combine(target, UninstallExeName);
        for (int attempt = 0; attempt < 100 && File.Exists(uninstaller); attempt++) {
            try {
                File.Delete(uninstaller);
                break;
            } catch {
                Thread.Sleep(100);
            }
        }
        DeleteDirectoryIfEmpty(target);
    }

    private static void DeleteFileQuietly(string path) {
        try { if (File.Exists(path)) File.Delete(path); } catch { }
    }

    private static void DeleteDirectoryIfEmpty(string path) {
        try { if (Directory.Exists(path)) Directory.Delete(path, false); } catch { }
    }

    private sealed class UninstallForm : Form {
        private readonly CheckBox removeProfileBox;
        public bool RemoveProfile { get { return removeProfileBox.Checked; } }

        public UninstallForm(string target) {
            Text = "Uninstall " + Product;
            Width = 560;
            Height = 250;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;

            Label heading = new Label();
            heading.Text = "Remove this program installation?";
            heading.Font = new System.Drawing.Font("Segoe UI", 13F, System.Drawing.FontStyle.Bold);
            heading.SetBounds(24, 22, 500, 30);
            Controls.Add(heading);

            Label detail = new Label();
            detail.Text = "Location: " + target + "\r\n\r\nYour profile, family trees and settings are kept unless you choose to remove them below.";
            detail.SetBounds(24, 62, 500, 70);
            Controls.Add(detail);

            removeProfileBox = new CheckBox();
            removeProfileBox.Text = "Also remove my profile, family trees and settings";
            removeProfileBox.SetBounds(24, 135, 500, 24);
            Controls.Add(removeProfileBox);

            Button uninstall = new Button();
            uninstall.Text = "Uninstall";
            uninstall.DialogResult = DialogResult.OK;
            uninstall.SetBounds(322, 175, 110, 32);
            Controls.Add(uninstall);
            Button cancel = new Button();
            cancel.Text = "Cancel";
            cancel.DialogResult = DialogResult.Cancel;
            cancel.SetBounds(438, 175, 90, 32);
            Controls.Add(cancel);
            AcceptButton = uninstall;
            CancelButton = cancel;
        }
    }
}
