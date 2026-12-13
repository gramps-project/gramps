using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class GrampsUpdate {
    const string Title = "Gramps 7.0.0 - R28 Update Setup";
    const string Launcher = "662C4FB63B3F28D479337A1AEA76EFA369FF9BE11E6F98F2F87A87078318C601";
    const string Revision = "beef71c87ce693e50956dbc7ba8e44b51c6d26cf";

    static string Digest(byte[] bytes) {
        using (var hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(bytes)).Replace("-", "");
    }

    static bool Matches(byte[] actual, byte[] expected) {
        if (Digest(actual) == Digest(expected)) return true;
        if (Array.IndexOf(expected, (byte)0) >= 0) return false;
        var encoding = Encoding.GetEncoding(28591);
        return encoding.GetString(actual).Replace("\r\n", "\n") ==
               encoding.GetString(expected).Replace("\r\n", "\n");
    }

    static Dictionary<string, byte[]> ReadSource(string resource) {
        var result = new Dictionary<string, byte[]>(StringComparer.OrdinalIgnoreCase);
        using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(resource))
        using (var archive = new ZipArchive(stream, ZipArchiveMode.Read)) {
            foreach (var entry in archive.Entries) {
                if (entry.Name.Length == 0) continue;
                string name = entry.FullName;
                if (name == "scripts/portable_desktop.py") name = "launch.py";
                else if (name == "data/workspace.css") name = "share/gramps/workspace.css";
                else if (name == "Gramps.py" || name.StartsWith("gramps/", StringComparison.Ordinal)) name = "app/" + name;
                else throw new InvalidDataException(name);
                if (name.Contains("..") || name.Contains(":") || name.Contains("\\")) throw new InvalidDataException(name);
                using (var input = entry.Open())
                using (var output = new MemoryStream()) {
                    input.CopyTo(output);
                    result.Add(name.Replace('/', '\\'), output.ToArray());
                }
            }
        }
        return result;
    }

    static void CheckPath(string path) {
        for (string part = path; part != null; part = Path.GetDirectoryName(part)) {
            if ((File.GetAttributes(part) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Redirected path: " + part);
        }
    }

    static string Update(string root) {
        root = Path.GetFullPath(root);
        string exe = Path.Combine(root, "Gramps.exe");
        string info = Path.Combine(root, "build-info.json");
        CheckPath(exe);
        CheckPath(info);
        if (Digest(File.ReadAllBytes(exe)) != Launcher || new FileInfo(info).Length > 4194304)
            throw new IOException("Unrecognised Windows installation.");
        var json = new JavaScriptSerializer { MaxJsonLength = 4194304 };
        byte[] originalInfo = File.ReadAllBytes(info);
        var manifest = json.Deserialize<Dictionary<string, object>>(Encoding.UTF8.GetString(originalInfo));
        string revision = (string)manifest["git_commit"];
        if ((string)manifest["package_name"] != "Gramps-Desktop-20261212-r7" ||
            (revision != "76d64e510fb6" && revision != Revision))
            throw new IOException("This update requires the original Gramps 7.0.0 R7 Windows installation.");
        var hashes = (Dictionary<string, object>)manifest["files"];
        if (Process.GetProcessesByName("Gramps").Length != 0) throw new IOException("Close Gramps first.");
        using (var guard = File.Open(exe, FileMode.Open, FileAccess.Read, FileShare.None)) {
            var old = ReadSource("original");
            var next = ReadSource("updated");
            if (old.Count != 1596 || next.Count != 1605) throw new InvalidDataException("Incomplete update.");
            var changes = new List<string>();
            foreach (var item in next) {
                string path = Path.Combine(root, item.Key);
                CheckPath(Path.GetDirectoryName(path));
                if (File.Exists(path)) {
                    CheckPath(path);
                    byte[] current = File.ReadAllBytes(path);
                    if (Matches(current, item.Value)) {
                        hashes[item.Key.Replace('\\', '/')] = Digest(current).ToLowerInvariant();
                        continue;
                    }
                    if (!old.ContainsKey(item.Key) || !Matches(current, old[item.Key]))
                        throw new IOException("Locally changed file: " + item.Key);
                } else if (old.ContainsKey(item.Key)) throw new IOException("Missing file: " + item.Key);
                changes.Add(item.Key);
                hashes[item.Key.Replace('\\', '/')] = Digest(item.Value).ToLowerInvariant();
            }
            if (changes.Count == 0 && revision == Revision) return "Gramps R28 is already installed.";
            manifest["git_commit"] = Revision;
            manifest["source_state"] = "R28 application on original R7 Windows runtime";
            old.Add("build-info.json", originalInfo);
            next.Add("build-info.json", Encoding.UTF8.GetBytes(json.Serialize(manifest)));
            changes.Add("build-info.json");
            string backup = Path.Combine(root, "R7-backup-" + Guid.NewGuid().ToString("N").Substring(0, 12));
            Directory.CreateDirectory(backup);
            var applied = new Stack<string>();
            try {
                foreach (string name in changes) {
                    string path = Path.Combine(root, name);
                    string saved = Path.Combine(backup, name);
                    Directory.CreateDirectory(Path.GetDirectoryName(saved));
                    CheckPath(Path.GetDirectoryName(saved));
                    string temp = Path.Combine(backup, "pending");
                    using (var file = File.Open(temp, FileMode.CreateNew, FileAccess.Write))
                        file.Write(next[name], 0, next[name].Length);
                    CheckPath(Path.GetDirectoryName(path));
                    if (old.ContainsKey(name)) {
                        CheckPath(path);
                        if (!Matches(File.ReadAllBytes(path), old[name])) throw new IOException("Changed during update: " + name);
                        File.Replace(temp, path, saved);
                    } else File.Move(temp, path);
                    applied.Push(name);
                    if (Digest(File.ReadAllBytes(path)) != Digest(next[name])) throw new IOException("Verification failed: " + name);
                }
            } catch (Exception failure) {
                bool restored = true;
                foreach (string name in applied) {
                    try {
                        string path = Path.Combine(root, name);
                        CheckPath(path);
                        if (Digest(File.ReadAllBytes(path)) != Digest(next[name])) { restored = false; continue; }
                        if (old.ContainsKey(name)) File.Replace(Path.Combine(backup, name), path, null);
                        else File.Move(path, Path.Combine(backup, name));
                    } catch { restored = false; }
                }
                throw new IOException(failure.Message + (restored ? "\nChanges rolled back." : "\nRecovery required: " + backup));
            }
            return "Gramps updated to R28.\nPrevious application files: " + backup;
        }
    }

    [STAThread]
    static int Main(string[] args) {
        bool quiet = args.Length == 2 && args[0] == "--target";
        try {
            if (args.Length != 0 && !quiet) throw new ArgumentException("Expected --target <installation folder>.");
            string root = quiet ? args[1] : Convert.ToString(Registry.GetValue(
                @"HKEY_CURRENT_USER\Software\Trace My Family Tree", "PrimaryInstallDir", ""));
            if (String.IsNullOrWhiteSpace(root) || !Path.IsPathRooted(root) || root.StartsWith(@"\\"))
                throw new IOException("No local R7 installation found. This is not a standalone installer.");
            if (!quiet && MessageBox.Show("Update the existing Gramps R7 application to R28?\n\n" + root +
                "\n\nClose Gramps first. Your profile and Windows runtime will not be replaced. This does not fix the Expat security issues.",
                Title, MessageBoxButtons.OKCancel, MessageBoxIcon.Information) != DialogResult.OK) return 2;
            string result = Update(root);
            if (!quiet) MessageBox.Show(result, Title);
            return 0;
        } catch (Exception error) {
            if (!quiet) MessageBox.Show(error.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            else Console.Error.WriteLine(error.Message);
            return 1;
        }
    }
}
